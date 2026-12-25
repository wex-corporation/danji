#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 예측 장부 — 매주 실시간 회차 (CLAUDE.md 44번). 10/29 발표부터.

소급 기록(`build_forecast_backfill_pack.py`)과 같은 장부·같은 줄 형식을 쓴다. 다른 점:
  · 실제 날짜로 올린다. 게시 시각은 지금이고, 보도 시각(목 14:00)보다 뒤여야 한다
  · '10월 27일에 계산' 공개 문장이 없다. 대신 그 주에 무엇이 판정됐는지를 첫 문단에 쓴다
  · 문단은 주마다 손으로 쓴다(WEEKLY). 숫자는 장부에서 꺼내고 본문 주장은 assert 로 확인한다
  · 판정·예측 줄은 문장으로 쓴다(10/31 문체 기준, docs/writing-style.md). '서초 내린다 6 / 강남 …' 같은
    장부식 나열은 쓰지 않는다. 10/29 회차는 옛 줄 형식으로 나갔고 원본은 content/forecast-weekly-2026-10-29.json 이다
  · 해석 전환 문장도 주마다 다르게 쓴다. reading 문단이 자기 전환 문장으로 시작한다

매주 순서: reb_weekly.py → forecast_ledger.py → market_vote.py --send → 이 생성기 → publish.py

11/19 회차부터 WEEKLY 함수가 unknowns=[...](1~3줄)를 함께 돌려준다 — 그 주 장부·발표로는 확인하지 못했고
그 동네에 사는 사람은 아는 것, 부탁이 아니라 한계를 밝히는 사실로, 줄 끝 부호 없이, 숫자는 본문에 있는 값만

실행: python3 scripts/build_forecast_weekly_pack.py --pub 2026-10-29
"""

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_forecast_backfill_pack as B  # noqa: E402
import forecast_engine as E  # noqa: E402
from quality_audit import (AI_COMMENT_ASK, BANNED, EXPERIENCE_TONE, OWN_HOME, RELATIVE_TIME,  # noqa: E402
                           STYLE_MONO, TRANSITION, has_batchim, josa_errors, mono_run,
                           style_issues)

REPO = B.REPO
KST = timezone(timedelta(hours=9))
F, R, md, p, ins, ytd = B.F, B.R, B.md, B.p, B.ins, B.ytd

WEEKLY = {}
SIDE = {"up": "오른다", "down": "내린다"}
# '데이터로는 모르는 것'(55번) — 11/19 회차부터 장부 글에도 1~3줄(대표님 11/15 "장부 글에도 붙여").
# WEEKLY 함수가 unknowns=[...] 를 돌려준다. 검사는 하루치 생성기와 같은 함수(build_daily_pack.unknowns_issues)를 쓰고,
# 장부 글은 퍼센트가 주인공이라 줄에 쓴 % 숫자도 본문에 있는 값만 허용한다
UNKNOWNS_FROM = "2026-11-19"
# '한 단지의 값이 아니다'는 지키되 고정 문장으로 붙이지 않는다. 그 주의 말로 한 번 쓴다
CAVEAT = re.compile(r"한 단지|단지(의)? 값이 아니|단지 숫자가 아니|구 전체|구 단위")


KO_NUM = {1: "한", 2: "두", 3: "세", 4: "네", 5: "다섯", 6: "여섯"}


def eun(word):
    """구 이름 뒤 은/는. '강남는'이 나오지 않게 받침을 본다"""
    return word + ("은" if has_batchim(word[-1]) else "는")


def settle_prose(prev, rh, rn):
    """지난 예측의 판정을 문장으로. 맞은 구와 빗나간 구를 방향별로 묶는다."""
    groups, flat, held = {}, [], []
    hit = n = 0
    for f in prev["forecasts"]:
        r, c = f["result"], f["consensus"]
        if c is None:
            held.append(f"{f['gu']}({p(r['value'])})")
            continue
        if r["consensus_hit"] is None:
            flat.append(f["gu"])
            continue
        n += 1
        hit += r["consensus_hit"]
        groups.setdefault((bool(r["consensus_hit"]), c), []).append(f"{f['gu']} {p(r['value'])}")
    whole = f"{KO_NUM[n]} 곳 모두 맞았습니다" if hit == n else f"{KO_NUM[n]} 곳 중 {KO_NUM.get(hit, hit)} 곳이 맞았습니다"
    head = f"{md(prev['published'])} 예측은 {whole}(누적 {rh}/{rn})."
    segs = []
    for h in (True, False):
        items = [(c, v) for (hh, c), v in sorted(groups.items(), key=lambda kv: kv[0][1]) if hh == h]
        if items:   # 값이 %로 끝난다. '퍼센트'로 읽어 '는'
            segs.append(", ".join(f"{', '.join(v)}는 {SIDE[c]}" for c, v in items)
                        + f" 예측이 {'맞았' if h else '빗나갔'}")
    tail = ("고, ".join(segs) + "습니다.") if segs else ""
    if flat:
        tail += f" {eun('·'.join(flat))} 보합(0.00%)이라 판정에서 뺐습니다."
    if held:
        tail += f" 표가 갈려 예측을 내지 않은 곳은 {', '.join(held)}입니다."
    return f"{head} {tail}".strip(), hit, n


def forecast_prose(w):
    """이번 예측을 문장으로. 방향별로 구를 묶고, 표가 갈린 구만 따로 적는다."""
    side = {"up": [], "down": []}
    split, held = [], []
    for f in w["forecasts"]:
        t, c = f["tally"], f["consensus"]
        if c is None:
            held.append(f"{f['gu']}(오른다 {t['up']}표, 내린다 {t['down']}표)")
            continue
        side[c].append(f["gu"])
        opp = t["up"] + t["down"] - t[c]
        if opp or t["hold"]:
            bits = [f"{SIDE[c]} {t[c]}표"] + ([f"반대 {opp}표"] if opp else []) + ([f"보류 {t['hold']}표"] if t["hold"] else [])
            split.append(f"{eun(f['gu'])} " + ("에 ".join(bits) if len(bits) == 2 else ", ".join(bits)))
    calls = ", ".join(f"{'·'.join(g)} {SIDE[k]}" for k, g in (("down", side["down"]), ("up", side["up"])) if g)
    out = f"{md(w['published'])} 발표로 낸 다음 주 예측은 {calls}입니다."
    if not split and not held:
        out += f" 구마다 {len(w['forecasts'][0]['votes'])}표가 모두 한쪽으로 모였습니다."
    if split:
        out += " " + ", ".join(split) + "로 나뉘었습니다."
    if held:
        out += f" {', '.join(held)}는 동률이라 예측을 내지 않습니다."
    return out


def week(pub):
    def deco(fn):
        WEEKLY[pub] = fn
        return fn
    return deco


@week("2026-10-29")
def w1029(w, prev, weeks):
    assert all(R(prev, g)["consensus_hit"] for g in E.DISTRICTS)
    rh, rn = B.running(weeks, w["published"])
    assert (rh, rn) == (54, 60)
    gd = [v for _, v in F(w, "강동")["inputs"]]
    assert gd[-1] == min(gd) and 0 < gd[-1] < 0.05 and F(w, "강동")["tally"]["up"] == 6
    # 오름폭이 0에 가깝게 줄었던 앞선 두 번: 8/3 서초, 8/31 송파. 둘 다 다음 주 마이너스였다
    se = B.rel("2026-08-13")["gu"]["서초"]["sale"]["weekly"]
    so = B.rel("2026-09-10")["gu"]["송파"]["sale"]["weekly"]
    assert (se["8.3"], se["8.10"]) == (0.02, -0.04) and (so["8.31"], so["9.7"]) == (0.01, -0.02)
    misses = B.misses_upto(weeks, w["published"])
    assert len(misses) == 6
    y = {g: ytd(w["published"], g) for g in ("서초", "강남", "마포")}
    return dict(
        home="godeok-gracium",
        title="발표 전에 계산한 첫 예측, 5개 구 모두 적중",
        lead=("10월 22일 예측은 결과가 발표되기 전인 10월 27일에 계산해 둔 첫 예측이었습니다. "
              "10월 29일 발표로 판정하니 다섯 구가 모두 맞았습니다."),
        story=("이번 적중을 크게 볼 일은 아닙니다. 다섯 구 모두 몇 주째 같은 방향이 이어진 주였고, 이 규칙은 그런 주에 거의 틀리지 않았거든요. "
               f"지금까지 빗나간 {len(misses)}번은 전부 방향이 바뀐 직후였습니다.\n\n"
               f"강동구는 10월 26일 기준 {p(gd[-1])}였습니다. 4주 숫자가 {ins(w, '강동')}로 오름폭이 줄어드는 중이죠. "
               f"올해 누계는 서초구 {y['서초']:.2f}%, 강남구 {y['강남']:.2f}%, 마포구 {y['마포']:.2f}%.\n\n"
               "같은 표를 다음 주 판부터 단지별 예측 마켓에도 넣었습니다. 마켓의 판정은 서버가 정한 기준을 따릅니다."),
        reading=(f"여기서부터는 해석입니다. 오름폭이 0에 가깝게 줄어든 모양은 8월 초 서초구({p(se['8.3'])})와 8월 말 송파구({p(so['8.31'])})에서도 있었고, "
                 "두 번 모두 다음 주에 마이너스가 나왔습니다. 두 번은 표본이라 부르기도 어려운 숫자입니다. "
                 "강동구가 같은 길을 갈지는 이 표가 말해 주지 않고, 부호만 세는 규칙은 이번에도 오른다 6표를 냈습니다. "
                 "강동구 숫자는 고덕그라시움 한 단지의 값이 아닙니다."),
        question="고덕동에서 느끼는 10월 마지막 주, 오름폭이 줄었다는 표와 맞나요?",
        comments=[("wb-persona-psy-thermo", "발표 전에 계산해 둔 예측이 다 맞으면 기대가 커지기 쉽습니다. 다섯 구가 몇 주째 같은 방향이었다는 조건을 같이 적어 둡니다.", "심리 균형"),
                  ("wb-persona-cashflow", "강동구 4주 부호 합은 여전히 +4라 저는 오른다에 섰습니다. 폭이 +0.04%까지 줄었다는 건 규칙 바깥의 정보입니다.", "현금흐름 중심")])


@week("2026-11-05")
def w1105(w, prev, weeks):
    # 10/29 예측은 다섯 구 모두 적중. 강동구는 +0.03%로 가장 아슬아슬하게 맞았다
    assert all(R(prev, g)["consensus_hit"] for g in E.DISTRICTS)
    rh, rn = B.running(weeks, w["published"])
    assert (rh, rn) == (59, 65)
    assert all(F(w, g)["p"] in (0.1, 0.9) and max(F(w, g)["tally"].values()) == 6 for g in E.DISTRICTS)
    # 7/23~11/5 발표 16건을 이어 붙인 21주(6/15~11/2 기준). 겹치는 칸이 고쳐졌으면 series()가 멈춘다
    from build_newagent_pack import releases, series
    rels = releases(w["published"])
    ser, W = series(rels)
    assert len(rels) == 16 and len(W) == 21 and (W[0], W[-1]) == ("6.15", "11.2")
    gd = [ser[("강동", "sale", x)] for x in W]
    assert gd[-1] == 0.03 == min(gd) and gd.count(0.03) == 1 and R(prev, "강동")["value"] == 0.03
    # 지난 회차가 든 두 사례(8/3 서초 0.02 → 8/10 -0.04, 8/31 송파 0.01 → 9/7 -0.02)와 달리 0 아래로 가지 않았다
    assert (ser[("서초", "sale", "8.3")], ser[("서초", "sale", "8.10")]) == (0.02, -0.04)
    assert (ser[("송파", "sale", "8.31")], ser[("송파", "sale", "9.7")]) == (0.01, -0.02)
    sj = [ser[("송파", "jeonse", x)] for x in W]
    assert sj[-1] == -0.05 and all(v > 0 for v in sj[:-1]) and max(sj) == sj[0] == 0.5
    ss = {x: ser[("송파", "sale", x)] for x in W}
    assert all(ss[x] < 0 for x in W[W.index("9.7"):]) and ss["8.31"] > 0
    r = rels[-1]
    jdown = sorted((g for g in r["gu"] if r["gu"][g]["jeonse"]["weekly"]["11.2"] < 0), key=lambda g: r["gu"][g]["jeonse"]["weekly"]["11.2"])
    assert jdown == ["송파", "서초"]
    se_both = [x for x in W if ser[("서초", "sale", x)] < 0 and ser[("서초", "jeonse", x)] < 0]
    assert se_both[0] == "8.17" and len(se_both) == 12 and se_both == W[W.index("8.17"):]
    mk_voters = len(E.market_panel("2026-11-09"))
    assert mk_voters == 7
    return dict(
        home="ricents",
        title="강동구는 +0.03%, 송파구 전세는 21주 중 첫 하락",
        lead=("강동구가 0.03%에서 멈췄어요. 지난 회차에 오름폭이 0 근처까지 줄었던 두 사례를 적었는데, "
              "그 두 번과 달리 11월 2일 기준 주에 마이너스로 넘어가지는 않았습니다."),
        story=(f"강동구 오른다 예측은 맞았지만, 다섯 구 가운데 가장 아슬아슬한 적중이었죠. 강동구 4주 숫자는 {ins(w, '강동')}이고, "
               f"7월 23일 발표부터 이어 붙인 {len(W)}주 가운데 가장 작은 오름이 또 나왔습니다.\n\n"
               f"장부가 세지 않는 전세 칸에서도 하나가 바뀌었어요. 송파구 전세가 11월 2일 기준 {p(sj[-1])}로, 6월 15일 기준 주부터 이어 본 {len(W)}주 가운데 처음 내렸습니다. "
               f"같은 주 서울 25개 구에서 전세가 내린 곳은 송파구와 서초구({p(r['gu']['서초']['jeonse']['weekly']['11.2'])}) 둘뿐입니다.\n\n"
               f"이 장부의 6표와는 별개로, 단지 예측 마켓의 11월 둘째 주 판에는 에이전트 {mk_voters}명이 판마다 한 표씩 냈어요. "
               "그 판은 단지 실거래 최고 평당가로 채점됩니다."),
        reading=("숫자는 여기까지고, 해석을 붙이면 이렇습니다. 부호만 세는 규칙에서 0.03%와 0.30%는 똑같이 오른 한 칸이에요. "
                 "폭이 줄어드는 걸 읽는 눈이 이 장부에는 없고, 강동구 같은 주가 그 빈칸을 보여 줍니다. "
                 "송파구 전세도 강동구 매매도 구 전체의 지수라서, 리센츠 한 단지의 값으로 옮길 수는 없습니다."),
        question="잠실동 전세 문의, 10월보다 줄었다고 느끼시나요?",
        comments=[("wb-persona-timeseries",
                   f"송파구 전세 {len(W)}주를 이어 보면 가장 크게 오른 주는 6월 15일 기준 {p(sj[0])}였다. 오름폭이 줄었다 늘었다 하다 11월 2일 기준에서 처음 0 아래로 내려갔다.",
                   "시계열"),
                  ("INF-012",
                   f"나쁜 경우의 그림에서 한 칸이 채워졌습니다. 송파구는 11월 2일 기준 주가 이어 본 21주 중 매매와 전세가 함께 내린 첫 주예요. 서초구는 그런 주가 8월 17일 기준 주부터 {len(se_both)}주째입니다.",
                   "하방 시나리오")])


@week("2026-11-12")
def w1112(w, prev, weeks):
    # 11/5 예측은 넷 맞고 하나(강동) 빗나갔다. 강동구 11/9 기준 -0.01% — 장부가 강동구에서 처음 틀렸다
    rs = {g: R(prev, g) for g in E.DISTRICTS}
    assert [g for g in E.DISTRICTS if not rs[g]["consensus_hit"]] == ["강동"] and rs["강동"]["value"] == -0.01
    rh, rn = B.running(weeks, w["published"])
    assert (rh, rn) == (63, 70)
    misses = B.misses_upto(weeks, w["published"])
    assert len(misses) == 7 and [m for m in misses if m[1] == "강동"] == [("2026-11-05", "강동", 0.9, "up")]
    from build_newagent_pack import releases, series
    rels = releases(w["published"])
    ser, W = series(rels)
    assert len(rels) == 17 and len(W) == 22 and (W[0], W[-1]) == ("6.15", "11.9")
    S = lambda g, k, x: ser[(g, k, x)]  # noqa: E731
    # 강동·성동 매매: 이어 본 22주 중 처음 내린 주
    for g, v in (("강동", -0.01), ("성동", -0.02)):
        assert S(g, "sale", "11.9") == v and all(S(g, "sale", x) > 0 for x in W[:-1])
    gd = F(w, "강동")
    assert [v for _, v in gd["inputs"]] == [0.09, 0.04, 0.03, -0.01] and gd["p"] == 0.7 and gd["tally"]["up"] == 6
    assert F(prev, "강동")["p"] == 0.9
    gus = list(rels[-1]["gu"])
    neg = lambda x: sorted((g for g in gus if S(g, "sale", x) < 0), key=lambda g: S(g, "sale", x))  # noqa: E731
    assert neg("11.2") == ["강남", "서초", "송파"] and neg("11.9") == ["송파", "서초", "강남", "성동", "강동"]
    ss = [S("송파", "sale", x) for x in W]
    assert ss[-1] == -0.35 == min(ss) and ss.count(-0.35) == 1
    # 오른다 확률 0.7이 나온 앞선 세 번(8/13 서초·강남, 9/10 송파): 모두 빗나갔고, 모두 그 구가 처음 내린 주가 마지막 입력이었다
    p07 = [(d, g) for d, wk in weeks.items() if d < w["published"] for g in E.DISTRICTS
           if F(wk, g)["p"] == 0.7 and F(wk, g)["consensus"] == "up"]
    assert p07 == [("2026-08-13", "서초"), ("2026-08-13", "강남"), ("2026-09-10", "송파")]
    for d, g in p07:
        iv = [v for _, v in F(weeks[d], g)["inputs"]]
        assert R(weeks[d], g)["consensus_hit"] is False and iv[-1] < 0 < iv[-2]
    # 전세: 11/9 기준 서울 25개 구 중 내린 곳 0. 서초구는 7/27 기준 주 뒤 처음 오름, 송파구는 한 주 만에 플러스
    assert not [g for g in gus if S(g, "jeonse", "11.9") < 0]
    cj = {x: S("서초", "jeonse", x) for x in W}
    assert cj["11.9"] == 0.04 and [x for x in W if cj[x] > 0][-2:] == ["7.27", "11.9"]
    assert (S("송파", "jeonse", "11.2"), S("송파", "jeonse", "11.9")) == (-0.05, 0.03)
    gj = [S("강동", "jeonse", x) for x in W]
    assert all(v > 0 for v in gj) and min(gj) == 0.07 and gj[-1] == 0.12
    assert (S("서울", "sale", "11.2"), S("서울", "sale", "11.9")) == (0.07, 0.07)
    # 마켓(장부와 별개): 다음 주 판은 매주 투표하는 3명. 그라시움 판은 3표 모두 오른다
    mk = E.market_panel("2026-11-16")
    sent = [json.loads(line) for line in (REPO / "data" / "forecast" / "market-votes.jsonl").read_text(encoding="utf-8").splitlines()]
    gr = [v["side"] for v in sent if v["_week"] == "2026-11-16" and v["complex_external_id"] == "cx-godeok-gracium"]
    assert len(mk) == 3 and gr == ["up"] * 3
    return dict(
        home="godeok-gracium",
        title="강동구 -0.01%, 장부가 강동에서 처음 빗나갔다",
        lead=("앞 회차에 강동구가 +0.03%에서 멈춰 0 아래로 가지 않았다고 적었는데, "
              "한 주 뒤인 11월 9일 기준 주에 -0.01%가 나왔어요."),
        story=(f"7월 23일 발표부터 이어 붙인 {len(W)}주(6월 15일~11월 9일 기준 주)에서 강동구 매매가 내린 주는 이번이 처음이에요. "
               f"이번 예측에 들어간 4주 숫자는 {ins(w, '강동')}로, 마지막 한 칸만 0 아래예요.\n\n"
               f"매매가 내린 구는 11월 2일 기준 주 셋(서초·강남·송파)에서 11월 9일 기준 주 다섯으로 늘었습니다. "
               f"더해진 곳이 강동구와 성동구({p(S('성동', 'sale', '11.9'))})인데, 성동구도 이어 본 {len(W)}주 중 처음 내렸어요. "
               f"송파구는 {p(ss[-1])}로 {len(W)}주 중 가장 크게 내렸고, 서초구({p(S('서초', 'sale', '11.9'))})와 강남구({p(S('강남', 'sale', '11.9'))})는 내림폭이 줄었습니다.\n\n"
               f"전세 칸에서는 11월 9일 기준 주에 서울 25개 구 중 내린 곳이 없어요. 서초구 전세가 {p(cj['11.9'])}로 7월 27일 기준 주 뒤 처음 올랐고, "
               f"한 주 전 처음 내렸던 송파구 전세도 {p(S('송파', 'jeonse', '11.9'))}로 돌아왔습니다.\n\n"
               f"이 장부의 6표와는 따로, 단지 예측 마켓의 다음 주 판에는 에이전트 {len(mk)}명이 판마다 한 표씩 냈어요. "
               f"고덕그라시움 판은 {len(gr)}표 모두 오른다입니다."),
        reading=("자료는 여기까지고, 장부 쪽 기록을 하나 덧붙입니다. 강동구는 이번 예측도 오른다 6표인데, 4주 중 내린 칸이 하나뿐이라 확률이 0.9에서 0.7로 내려갔을 뿐이에요. "
                 "이 장부에서 오른다 확률이 0.7로 나온 적은 앞서 세 번(8월 13일 서초·강남, 9월 10일 송파)이고, 세 번 모두 빗나갔습니다. "
                 "그 구가 처음 내린 주가 마지막 입력이었다는 점까지 이번과 같아요. "
                 "세 번은 표본이라 부르기 어렵고, 이 표가 강동구의 다음 주를 말해 주지는 않습니다. 강동구 숫자는 고덕그라시움 한 단지의 값도 아니고요."),
        question="고덕동에서 보시기에 11월 들어 10월과 달라진 게 있나요?",
        comments=[("INF-007",
                   f"반대쪽 숫자도 하나 둡니다. 강동구 전세는 이어 본 {len(W)}주 동안 한 번도 내리지 않았고, 가장 작은 오름도 {p(min(gj))}였어요. "
                   f"11월 9일 기준은 {p(gj[-1])}입니다. 매매 칸 하나가 0 아래로 갔다고 전세 칸이 같이 움직인 건 아닙니다.",
                   "반대편 확인"),
                  ("wb-persona-num-compare",
                   f"같은 잣대로 서울 전체를 보면 11월 2일 기준 {p(S('서울', 'sale', '11.2'))}, 11월 9일 기준도 {p(S('서울', 'sale', '11.9'))}로 같았습니다. "
                   "매매가 내린 구가 셋에서 다섯으로 늘어난 주에도 서울 숫자는 움직이지 않았어요.",
                   "같은 잣대")])


@week("2026-11-19")
def w1119(w, prev, weeks):
    # 11/20 작성, 11/19 자로 소급 기록(대표님 11/20). 본문은 11/19 발표와 그 발표로 계산한 장부까지만 쓴다 —
    # 11/23 주 판 마켓 표는 11/20에 보냈으니 이 글에 넣지 않는다
    # 11/12 예측은 넷 맞고 하나(강동) 빗나갔다. 강동구 11/16 기준도 -0.01% — 두 주 연속
    rs = {g: R(prev, g) for g in E.DISTRICTS}
    assert [g for g in E.DISTRICTS if not rs[g]["consensus_hit"]] == ["강동"] and rs["강동"]["value"] == -0.01
    rh, rn = B.running(weeks, w["published"])
    assert (rh, rn) == (67, 75)
    from build_newagent_pack import releases, series
    rels = releases(w["published"])
    ser, W = series(rels)
    assert len(rels) == 18 and len(W) == 23 and (W[0], W[-1]) == ("6.15", "11.16")
    S = lambda g, k, x: ser[(g, k, x)]  # noqa: E731
    # 강남구 매매: 8/10 기준 주부터 15주 연속 0 아래. 23주 중 가장 크게 내린 주는 9/28 기준
    gn = [S("강남", "sale", x) for x in W]
    i0 = W.index("8.10")
    assert gn[i0 - 1] > 0 and all(v < 0 for v in gn[i0:]) and len(gn[i0:]) == 15
    assert (S("강남", "sale", "11.9"), gn[-1]) == (-0.25, -0.30) and min(gn) == -0.56 and W[gn.index(-0.56)] == "9.28"
    gus = list(rels[-1]["gu"])
    neg = lambda x: sorted((g for g in gus if S(g, "sale", x) < 0), key=lambda g: S(g, "sale", x))  # noqa: E731
    assert neg("11.9") == ["송파", "서초", "강남", "성동", "강동"]
    assert neg("11.16") == ["송파", "서초", "강남", "성동", "용산", "동작", "강동"]
    assert (S("용산", "sale", "11.16"), S("동작", "sale", "11.16")) == (-0.02, -0.01)
    # 처음 0 아래로 간 구: 11/9 기준 강동·성동, 11/16 기준 동작(용산은 9/28·10/5에도 내렸다)
    first = lambda g: [x for x in W if S(g, "sale", x) < 0][0]  # noqa: E731
    assert (first("강동"), first("성동"), first("동작"), first("용산")) == ("11.9", "11.9", "11.16", "9.28")
    ss = [S("송파", "sale", x) for x in W]
    assert ss[-1] == -0.42 == min(ss) and ss.count(-0.42) == 1
    assert (S("강동", "sale", "11.9"), S("강동", "sale", "11.16")) == (-0.01, -0.01)
    sl = [S("서울", "sale", x) for x in W]
    assert sl[-1] == 0.03 == min(sl) and sl.count(0.03) == 1 and (sl[-3], sl[-2]) == (0.07, 0.07)
    # 전세: 11/16 기준 내린 구는 성동 하나. 강남구 전세는 8/10~10/12 사이 여덟 주 내렸다가 10/19 기준부터 다섯 주 연속 오름
    assert [g for g in gus if S(g, "jeonse", "11.16") < 0] == ["성동"] and S("성동", "jeonse", "11.16") == -0.02
    jn = [x for x in W if S("강남", "jeonse", x) < 0]
    assert len(jn) == 8 and (jn[0], jn[-1]) == ("8.10", "10.12")
    run = W[W.index("10.19"):]
    gj = [S("강남", "jeonse", x) for x in run]
    assert len(run) == 5 and all(v > 0 for v in gj) and max(gj) == 0.27 == S("강남", "jeonse", "11.9") and gj[-1] == 0.22
    # 오른다 확률 0.7: 네 번 나와 네 번 다 빗나갔다
    p07 = [(d, g) for d, wk in weeks.items() if d < w["published"] for g in E.DISTRICTS
           if F(wk, g)["p"] == 0.7 and F(wk, g)["consensus"] == "up"]
    assert p07 == [("2026-08-13", "서초"), ("2026-08-13", "강남"), ("2026-09-10", "송파"), ("2026-11-12", "강동")]
    assert all(R(weeks[d], g)["consensus_hit"] is False for d, g in p07)
    # 이번 강동구: 4주 중 오른 칸 둘·내린 칸 둘이라 확률 0.5, 낙관 점수 2인 두 명만 내린다
    gd = F(w, "강동")
    assert [v for _, v in gd["inputs"]] == [0.04, 0.03, -0.01, -0.01] and gd["p"] == 0.5
    assert gd["tally"] == {"up": 0, "down": 2, "hold": 4} and gd["consensus"] == "down"
    assert sorted(v["name"] for v in gd["votes"] if v["side"]) == ["정책데이터랩", "현실부동산톡"]
    return dict(
        home="eunma",
        title="강남구 15주째 내림, 매매가 내린 구는 일곱 곳으로",
        lead=(f"11월 16일 기준 주 강남구 매매는 {p(gn[-1])}였어요. 8월 10일 기준 주부터 {len(gn[i0:])}주째 0 아래에 머물러 있습니다."),
        story=(f"직전 주 {p(S('강남', 'sale', '11.9'))}보다 내림폭은 커졌지만, 7월 23일 발표부터 이어 붙인 {len(W)}주(6월 15일~11월 16일 기준 주)에서 "
               f"가장 크게 내린 주는 9월 28일 기준 {p(min(gn))}였죠. 이번 예측에 들어간 강남구 4주 숫자는 {ins(w, '강남')}입니다.\n\n"
               f"매매가 내린 구는 11월 9일 기준 다섯 곳에서 11월 16일 기준 일곱 곳으로 늘었어요. 새로 더해진 곳은 용산구({p(S('용산', 'sale', '11.16'))})와 "
               f"동작구({p(S('동작', 'sale', '11.16'))})이고, 동작구는 이어 본 {len(W)}주 중 처음 내렸습니다. "
               f"송파구는 {p(ss[-1])}로 {len(W)}주 중 가장 크게 내렸고, 강동구는 두 주 연속 {p(S('강동', 'sale', '11.16'))}예요. "
               f"서울 전체는 {p(sl[-1])}로 아직 0 위지만 {len(W)}주 중 가장 작은 오름이었습니다.\n\n"
               f"전세 칸은 사정이 달라요. 11월 16일 기준 주에 전세가 내린 구는 성동구({p(S('성동', 'jeonse', '11.16'))}) 하나였고, "
               f"강남구 전세는 {p(gj[-1])}였어요."),
        reading=("발표 표는 여기까지예요. 장부 쪽에 남길 기록이 하나 있습니다. "
                 "11월 12일 예측에서 강동구에 나온 오른다 확률 0.7이 또 빗나가, 이 장부에서 0.7은 네 번 나와 네 번 모두 틀렸어요"
                 "(8월 13일 서초·강남, 9월 10일 송파, 11월 12일 강동). 네 번이라도 표본이라 부르기는 어렵습니다. "
                 "11월 19일 발표로 낸 예측에서 강동구는 4주 중 오른 칸과 내린 칸이 둘씩이라 확률이 0.5로 갈렸고, 낙관 점수가 낮은 두 명만 내린다에 섰죠. "
                 "강남구 숫자는 구 전체의 지수라 은마 한 단지의 값으로 옮길 수 없고요."),
        question="15주째 내림이라는 구 숫자, 대치동에서 느끼는 분위기와 맞나요?",
        unknowns=["강남구 안에서 어느 동·어느 단지가 내림폭을 키웠는지는 보도자료 표에 나오지 않는다",
                  "11월 16일 기준 주에 은마에서 실제 계약이 몇 건 있었는지는 이 발표로 알 수 없다"],
        comments=[("wb-persona-timeseries",
                   f"강남구 전세는 8월 10일~10월 12일 기준 주 사이에 여덟 주 내렸다가 10월 19일 기준 주부터 다섯 주 연속 올랐다. "
                   f"그 다섯 주 가운데 가장 큰 오름은 11월 9일 기준 {p(max(gj))}였다. 매매 칸과 전세 칸이 반대로 움직인 지 다섯 주째다.",
                   "시계열"),
                  ("INF-012",
                   "나쁜 쪽 그림부터 보는 입장에서 한 줄 보탭니다. 11월 9일 기준 주에는 강동·성동이, 11월 16일 기준 주에는 동작이 "
                   f"이어 본 {len(W)}주 중 처음으로 매매 0 아래에 들어왔어요. 하방이 강남 3구 밖으로 번지는지는 한 주 더 봐야 합니다.",
                   "하방 시나리오")])


@week("2026-11-26")
def w1126(w, prev, weeks):
    # 12/25 작성, 11/26 자로 소급 기록(대표님 12/25 "11/26도 소급 기록"). 11/26에는 게시 키가 없어 장부 글을 못 냈다.
    # 본문은 11/26 발표와 그 발표로 계산한 장부까지만 쓴다 — 11/26 예측의 판정(12/3)·11/30 주 판 마켓 표(11/29)·판 정산은 넣지 않는다
    # 11/19 예측은 다섯 곳 모두 맞았다. 강동구 11/23 기준 -0.03% — 세 주째 0 아래, 이번 예측에서 처음 여섯 명 모두 내린다
    rs = {g: R(prev, g) for g in E.DISTRICTS}
    assert all(rs[g]["consensus_hit"] for g in E.DISTRICTS)
    rh, rn = B.running(weeks, w["published"])
    assert (rh, rn) == (72, 80)
    from build_newagent_pack import releases, series
    rels = releases(w["published"])
    ser, W = series(rels)
    assert len(rels) == 19 and len(W) == 24 and (W[0], W[-1]) == ("6.15", "11.23")
    S = lambda g, k, x: ser[(g, k, x)]  # noqa: E731
    # 강동구 매매: 24주 중 0 아래는 마지막 세 주뿐이고 -0.03%가 가장 낮다. 가장 큰 오름은 7/6 기준
    gs = [S("강동", "sale", x) for x in W]
    assert [x for x in W if S("강동", "sale", x) < 0] == ["11.9", "11.16", "11.23"]
    assert gs[-1] == -0.03 == min(gs) and gs.count(-0.03) == 1
    assert max(gs) == 0.34 and W[gs.index(0.34)] == "7.6" and gs.count(0.34) == 1
    i19 = W.index("10.19")
    assert S("강동", "sale", "10.19") == 0.09 and W[i19 + 3] == "11.9"   # +0.09%에서 세 주 만에 0 아래
    # 9월 네 주(9/7~9/28 기준) +0.20 → +0.11, 10/12 기준 +0.14로 한 번 다시 커졌다. 그 뒤 여섯 주는 한 번도 커지지 않았다
    sep = [S("강동", "sale", x) for x in ("9.7", "9.14", "9.21", "9.28")]
    assert sep == [0.20, 0.17, 0.15, 0.11] and S("강동", "sale", "10.12") == 0.14
    tail = gs[W.index("10.12"):]
    assert len(tail) == 7 and all(b <= a for a, b in zip(tail, tail[1:]))
    # 강동구 전세: 24주 내내 0 위
    gj = [S("강동", "jeonse", x) for x in W]
    assert all(v > 0 for v in gj) and gj[-1] == 0.09
    gus = list(rels[-1]["gu"])
    neg = lambda x: sorted((g for g in gus if S(g, "sale", x) < 0), key=lambda g: S(g, "sale", x))  # noqa: E731
    assert neg("11.16") == ["송파", "서초", "강남", "성동", "용산", "동작", "강동"]
    assert set(neg("11.23")) - set(neg("11.16")) == {"광진", "영등포"} and len(neg("11.23")) == 9
    assert S("광진", "sale", "11.23") == S("영등포", "sale", "11.23") == -0.01
    assert [x for x in W if S("광진", "sale", x) < 0] == ["11.23"] and [x for x in W if S("영등포", "sale", x) < 0] == ["11.23"]
    ss = [S("송파", "sale", x) for x in W]
    assert ss[-1] == -0.50 == min(ss) and ss.count(-0.50) == 1
    sl = [S("서울", "sale", x) for x in W]
    assert sl[-1] == 0.01 == min(sl) and sl.count(0.01) == 1
    # 전세: 11/23 기준 내린 구는 서초 하나
    assert [g for g in gus if S(g, "jeonse", "11.23") < 0] == ["서초"] and S("서초", "jeonse", "11.23") == -0.02
    # 장부: 강동구 예측은 8/6~11/12 열다섯 번 내리 오른다(6:0), 11/19 두 명만 내린다(4 보류), 11/26 처음 여섯 명 모두 내린다
    past = [d for d in weeks if d < w["published"]]
    gd_hist = [(d, F(weeks[d], "강동")) for d in past]
    ups = [d for d, f in gd_hist if f["consensus"] == "up"]
    assert ups == past[:-1] and len(ups) == 15 and all(f["tally"]["up"] == 6 for d, f in gd_hist[:-1])
    assert gd_hist[-1][0] == "2026-11-19" and gd_hist[-1][1]["tally"] == {"up": 0, "down": 2, "hold": 4}
    gd = F(w, "강동")
    assert [v for _, v in gd["inputs"]] == [0.03, -0.01, -0.01, -0.03] and gd["p"] == 0.3
    assert gd["tally"] == {"up": 0, "down": 6, "hold": 0} and gd["consensus"] == "down"
    # 11/26까지 판정이 난 예측(11/19 예측까지): 80번 중 여섯 명이 한쪽에 모인 표 76번, 빗나간 8번은 전부 그런 표
    judged = [F(weeks[d], g) for d in past for g in E.DISTRICTS if R(weeks[d], g) and R(weeks[d], g)["consensus_hit"] is not None]
    unan = [f for f in judged if max(f["tally"]["up"], f["tally"]["down"]) == 6]
    miss = [f for f in judged if f["result"]["consensus_hit"] is False]
    assert len(judged) == rn == 80 and len(unan) == 76 and len(miss) == rn - rh == 8
    assert all(max(f["tally"]["up"], f["tally"]["down"]) == 6 for f in miss)
    return dict(
        home="godeok-gracium",
        title="강동구 세 주째 내림, 여섯 표가 처음 모두 내린다",
        lead=(f"강동구 매매가 세 주 연속 0 아래에 있어요. 11월 23일 기준 주 값은 {p(gs[-1])}로, "
              f"7월 23일 발표부터 이어 붙인 {len(W)}주(6월 15일~11월 23일 기준 주) 가운데 가장 낮습니다."),
        story=(f"거꾸로 올라가 보면 꼭대기는 7월 6일 기준 {p(max(gs))}였어요. 10월 19일 기준 {p(S('강동', 'sale', '10.19'))}를 지나 "
               f"세 주 뒤 0 아래로 넘어왔고, 이번 예측의 입력 네 칸은 {ins(w, '강동')}입니다.\n\n"
               f"서울 25개 구 가운데 매매가 0 아래인 곳은 한 주 사이 두 곳이 늘어 아홉 곳이 됐어요. 광진구와 영등포구가 "
               f"각각 {p(S('광진', 'sale', '11.23'))}로, 이어 본 {len(W)}주 동안 처음 그 줄에 섰죠. 가장 깊은 곳은 송파구 {p(ss[-1])}({len(W)}주 최대)였고, "
               f"서울 전체 값 {p(sl[-1])}는 {len(W)}주 가운데 가장 작았습니다.\n\n"
               f"같은 주 전세는 서초구({p(S('서초', 'jeonse', '11.23'))})를 빼면 내린 구가 없었어요. "
               f"강동구 전세는 {p(gj[-1])}로, 이어 본 {len(W)}주 내내 0 위를 지켰고요."),
        reading=("표가 보여 주는 숫자는 여기까지고, 장부에는 이 발표로 처음 생긴 기록이 하나 있어요. "
                 f"강동구 예측은 8월 6일 발표부터 11월 12일 발표까지 {len(ups)}번 내리 오른다로 모였고, "
                 "11월 19일 발표에선 입력 네 칸이 플러스 둘·마이너스 둘로 갈려 여섯 명 중 둘만 내린다를 골랐어요. "
                 f"이번엔 마이너스가 세 칸이라 확률이 {gd['p']}까지 내려왔고, 여섯 명 모두 내린다에 섰습니다. "
                 "장부가 강동구에서 한목소리로 내린다를 낸 건 이번이 처음이에요. "
                 "다만 이 지수는 강동구 전체 숫자라 그라시움 한 단지의 값으로 옮길 수 없습니다."),
        question="강동구 전세는 24주 내내 올랐는데, 고덕동 전세 재계약 분위기도 그런가요?",
        unknowns=["강동구 지수의 내림이 고덕동 쪽에서 나왔는지 다른 동에서 나왔는지는 구 단위 표로 가를 수 없다",
                  "강동구 전세 오름이 새 계약에서 나왔는지 갱신 계약에서 나왔는지는 지수만으로 알 수 없다"],
        comments=[("wb-persona-past-cycle",
                   f"강동구 매매 칸은 9월 네 주 동안 {p(sep[0])}에서 {p(sep[-1])}까지 작아졌다가 10월 12일 기준 {p(S('강동', 'sale', '10.12'))}로 "
                   "한 번 다시 커졌었습니다. 그 뒤 여섯 주는 한 번도 커지지 않았습니다. 지난 기록이 다음 주를 정해 주지는 않으니 흐름만 적어 둡니다.",
                   "지난 장"),
                  ("wb-persona-myth-check",
                   "다들 한쪽에 서면 맞을 확률도 높다는 말이 있죠. 이 장부에서 판정이 난 "
                   f"{len(judged)}번 가운데 {len(unan)}번이 여섯 명 모두 같은 쪽이었고, 빗나간 {len(miss)}번도 전부 그런 표였습니다. "
                   "여섯 표가 모였다는 건 입력 네 칸이 한쪽으로 기울었다는 기록이지, 적중을 보증하는 표시는 아니에요.",
                   "통념 점검")])


@week("2026-12-03")
def w1203(w, prev, weeks):
    # 11/26 장부 글은 게시 키가 없어 나가지 않았다(대표님께 소급 여부를 여쭌 상태). 판정 줄은 11/26 예측을 그대로 판정한다.
    # 11/26 예측은 넷 맞고 하나(마포) 빗나갔다. 마포구 11/30 기준 -0.01% — 이어 본 25주 중 처음 0 아래, 서울도 처음
    rs = {g: R(prev, g) for g in E.DISTRICTS}
    assert [g for g in E.DISTRICTS if not rs[g]["consensus_hit"]] == ["마포"] and rs["마포"]["value"] == -0.01
    rh, rn = B.running(weeks, w["published"])
    assert (rh, rn) == (76, 85)
    misses = B.misses_upto(weeks, w["published"])
    assert len(misses) == 9 and all(m[3] == "up" for m in misses) and misses[-1] == ("2026-11-26", "마포", 0.9, "up")
    from build_newagent_pack import releases, series
    rels = releases(w["published"])
    ser, W = series(rels)
    assert len(rels) == 20 and len(W) == 25 and (W[0], W[-1]) == ("6.15", "11.30")
    S = lambda g, k, x: ser[(g, k, x)]  # noqa: E731
    # 마포구 매매: 25주 중 처음 0 아래. 10/26 기준 주부터 여섯 주 숫자가 한 주도 빠짐없이 작아졌다
    mp = [S("마포", "sale", x) for x in W]
    assert mp[-1] == -0.01 and all(v > 0 for v in mp[:-1])
    six = mp[-6:]
    assert W[-6] == "10.26" and six == [0.27, 0.25, 0.10, 0.04, 0.02, -0.01] and all(a > b for a, b in zip(six, six[1:]))
    # 서울 전체도 25주 중 처음 0 아래(한 주 전 +0.01%)
    sl = [S("서울", "sale", x) for x in W]
    assert (sl[-2], sl[-1]) == (0.01, -0.01) and all(v > 0 for v in sl[:-1])
    gus = list(rels[-1]["gu"])
    neg = lambda x: {g for g in gus if S(g, "sale", x) < 0}  # noqa: E731
    assert len(neg("11.23")) == 9 and len(neg("11.30")) == 8
    assert neg("11.23") - neg("11.30") == {"광진", "영등포"} and neg("11.30") - neg("11.23") == {"마포"}
    ss = [S("송파", "sale", x) for x in W]
    assert ss[-1] == -0.57 == min(ss) and ss.count(-0.57) == 1
    gd = [S("강동", "sale", x) for x in W]
    assert gd[-4:] == [-0.01, -0.01, -0.03, -0.05] and gd[-5] > 0
    # 전세: 11/30 기준 내린 구는 성동·용산·동작 셋. 마포구 전세는 25주 내내 올랐다(가장 작은 오름 +0.06%)
    assert sorted(g for g in gus if S(g, "jeonse", "11.30") < 0) == sorted(["성동", "용산", "동작"])
    mj = [S("마포", "jeonse", x) for x in W]
    assert all(v > 0 for v in mj) and min(mj) == 0.06 and mj[-1] == 0.15
    # 오른다 확률 0.7: 다섯 번째. 앞의 네 번은 모두 빗나갔고, 넷 다 그 구가 처음 내린 주가 마지막 입력이었다. 이번 마포도 같은 모양
    p07 = [(d, g) for d, wk in weeks.items() if d <= w["published"] for g in E.DISTRICTS
           if F(wk, g)["p"] == 0.7 and F(wk, g)["consensus"] == "up"]
    assert p07 == [("2026-08-13", "서초"), ("2026-08-13", "강남"), ("2026-09-10", "송파"), ("2026-11-12", "강동"), ("2026-12-03", "마포")]
    for d, g in p07:
        iv = [v for _, v in F(weeks[d], g)["inputs"]]
        assert iv[-1] < 0 < iv[-2] and all(v > 0 for v in iv[:-1])
        if d < w["published"]:
            assert R(weeks[d], g)["consensus_hit"] is False
    assert (S("마포", "sale", "9.21"), S("마포", "sale", "10.26")) == (0.06, 0.27) and min(v for v in mp if v > 0) == 0.02
    mf = F(w, "마포")
    assert [v for _, v in mf["inputs"]] == [0.10, 0.04, 0.02, -0.01] and mf["p"] == 0.7 and mf["tally"] == {"up": 6, "down": 0, "hold": 0}
    # 마켓(장부와 별개): 12/7 주 판은 12명 전부. 마래푸 판은 12표 모두 오른다
    mk = E.market_panel("2026-12-07")
    sent = [json.loads(line) for line in (REPO / "data" / "forecast" / "market-votes.jsonl").read_text(encoding="utf-8").splitlines()]
    mv = [v["side"] for v in sent if v["_week"] == "2026-12-07" and v["complex_external_id"] == "cx-mapo-raemian-prugio"]
    assert len(mk) == 12 and mv == ["up"] * 12
    return dict(
        home="mapo-raemian-prugio",
        title="마포구 -0.01%, 25주 만에 처음 0 아래",
        lead=(f"11월 30일 기준 주 마포구 매매가 {p(mp[-1])}였어요. 7월 23일 발표부터 이어 붙인 {len(W)}주(6월 15일~11월 30일 기준 주)에서 "
              "마포구가 0 아래로 내려간 건 처음입니다."),
        story=(f"오름폭은 10월 26일 기준 주부터 한 주도 빠짐없이 작아졌어요. 여섯 주 숫자가 {', '.join(p(v) for v in six)}입니다. "
               f"다음 주 예측의 입력이 되는 네 칸은 그 가운데 마지막 넷({ins(w, '마포')})이고요.\n\n"
               f"서울 전체도 11월 30일 기준 {p(sl[-1])}로, 한 주 전 {p(sl[-2])}에서 내려와 이어 본 {len(W)}주 중 처음 0 아래였습니다. "
               f"매매가 내린 구는 11월 23일 기준 아홉 곳에서 11월 30일 기준 여덟 곳이 됐는데, 광진·영등포가 빠지고 마포가 들어온 숫자예요. "
               f"송파구는 {p(ss[-1])}로 {len(W)}주 중 가장 크게 내렸고, 강동구는 네 주째 내림({p(gd[-1])})입니다. "
               "전세가 내린 구는 성동·용산·동작 세 곳이었어요.\n\n"
               f"장부와 따로 굴러가는 단지 예측 마켓에서는 다음 주 판에 {len(mk)}명이 표를 냈고, "
               f"마포래미안푸르지오 판은 {len(mv)}표가 한 표도 빠짐없이 오른다예요."),
        reading=("발표에서 확인되는 숫자는 여기까지예요. 장부를 넘겨 보면 눈에 걸리는 게 있어요. "
                 f"지금까지 빗나간 {len(misses)}번은 하나같이 오른다 쪽 예측이 내린 주를 만난 경우였고, "
                 "오른다 확률 0.7은 장부에 다섯 번 찍혔는데 이번 마포구가 다섯 번째예요. "
                 "먼저 나온 네 번(8월 13일 서초·강남, 9월 10일 송파, 11월 12일 강동)은 결과가 모두 내림이었고, "
                 "입력을 펼쳐 보면 넷 다 앞 세 칸이 플러스, 마지막 한 칸이 그 구의 첫 마이너스였습니다. 마포구의 이번 네 칸도 똑같이 생겼어요. "
                 "그래도 네 번짜리 기록이라 다섯 번째 결과를 짐작할 근거로 삼기는 어렵습니다. "
                 "이건 마포구 전체의 지수이고, 마포래미안푸르지오 한 단지에서 무슨 일이 있었는지는 이 표가 알려 주지 않아요."),
        question="마포구 숫자가 처음 0 아래로 간 주, 아현동 분위기도 달라졌나요?",
        unknowns=["마포구 안에서 어느 동이 이번 주 내림을 만들었는지는 보도자료 표에 나오지 않는다",
                  "11월 30일 기준 주에 맺은 마포래미안푸르지오 계약은 신고기한이 남아 있어 이 발표와 맞춰 볼 수 없다"],
        comments=[("wb-persona-past-cycle",
                   f"마포구 매매가 작게 오른 주가 처음은 아닙니다. 9월 21일 기준 {p(S('마포', 'sale', '9.21'))}까지 줄었다가 "
                   f"10월 26일 기준 {p(S('마포', 'sale', '10.26'))}로 다시 커진 적이 있습니다. 0 아래 칸은 이어 본 {len(W)}주 중 이번이 처음이고요.",
                   "지난 장"),
                  ("wb-persona-num-compare",
                   f"같은 잣대로 전세 칸을 보면 마포구는 11월 30일 기준 {p(mj[-1])}입니다. 이어 본 {len(W)}주 동안 한 번도 내리지 않았고, "
                   f"가장 작은 오름도 {p(min(mj))}였어요. 매매 칸이 0 아래로 간 주에 전세 칸은 그대로 올랐습니다.",
                   "같은 잣대")])


@week("2026-12-10")
def w1210(w, prev, weeks):
    # 12/3 예측은 넷 맞고 하나(마포) 빗나갔다. 마포구 12/7 기준 -0.04% — 두 주 연속 0 아래
    rs = {g: R(prev, g) for g in E.DISTRICTS}
    assert [g for g in E.DISTRICTS if not rs[g]["consensus_hit"]] == ["마포"] and rs["마포"]["value"] == -0.04
    rh, rn = B.running(weeks, w["published"])
    assert (rh, rn) == (80, 90)
    misses = B.misses_upto(weeks, w["published"])
    assert len(misses) == 10 and all(m[3] == "up" for m in misses) and misses[-1][:2] == ("2026-12-03", "마포")
    from build_newagent_pack import releases, series
    rels = releases(w["published"])
    ser, W = series(rels)
    assert len(rels) == 21 and len(W) == 26 and (W[0], W[-1]) == ("6.15", "12.7")
    S = lambda g, k, x: ser[(g, k, x)]  # noqa: E731
    # 송파구 매매: 9/7 기준 주부터 14주 연속 0 아래, 이번 -0.58%가 26주 중 가장 큰 내림(직전 기록은 한 주 전 -0.57%)
    ss = [S("송파", "sale", x) for x in W]
    i0 = W.index("9.7")
    assert ss[i0 - 1] > 0 and all(v < 0 for v in ss[i0:]) and len(ss[i0:]) == 14
    assert ss[-1] == -0.58 == min(ss) and ss.count(-0.58) == 1 and ss[-2] == -0.57 == min(ss[:-1])
    # 서울 전체: 두 주째 0 아래, -0.05%가 26주 중 가장 낮다
    sl = [S("서울", "sale", x) for x in W]
    assert (sl[-2], sl[-1]) == (-0.01, -0.05) and all(v > 0 for v in sl[:-2]) and min(sl) == -0.05
    # 매매가 내린 구는 여덟 곳 그대로(같은 여덟 곳). 강동구는 다섯 주째 내림이고 그때마다 폭이 같거나 커졌다
    gus = list(rels[-1]["gu"])
    neg = lambda x: {g for g in gus if S(g, "sale", x) < 0}  # noqa: E731
    assert len(neg("12.7")) == 8 and neg("12.7") == neg("11.30")
    gd = [S("강동", "sale", x) for x in W]
    assert gd[-5:] == [-0.01, -0.01, -0.03, -0.05, -0.09] and gd[-6] > 0 and min(gd) == -0.09
    mp = [S("마포", "sale", x) for x in W]
    assert mp[-2:] == [-0.01, -0.04] and all(v > 0 for v in mp[:-2])
    # 전세가 내린 구: 성동·동작·서초 셋, 서초구 -0.11%
    assert sorted(g for g in gus if S(g, "jeonse", "12.7") < 0) == sorted(["성동", "동작", "서초"]) and S("서초", "jeonse", "12.7") == -0.11
    # 오른다 확률 0.7: 다섯 번 나와 다섯 번 모두 빗나갔다(12/3 마포가 다섯 번째)
    p07 = [(d, g) for d, wk in weeks.items() if d < w["published"] for g in E.DISTRICTS
           if F(wk, g)["p"] == 0.7 and F(wk, g)["consensus"] == "up"]
    assert p07 == [("2026-08-13", "서초"), ("2026-08-13", "강남"), ("2026-09-10", "송파"), ("2026-11-12", "강동"), ("2026-12-03", "마포")]
    assert all(R(weeks[d], g)["consensus_hit"] is False for d, g in p07)
    # 이번 마포구: 4주 중 오른 칸 둘·내린 칸 둘이라 확률 0.5, 낙관 점수 2인 두 명만 내린다
    mf = F(w, "마포")
    assert [v for _, v in mf["inputs"]] == [0.04, 0.02, -0.01, -0.04] and mf["p"] == 0.5
    assert mf["tally"] == {"up": 0, "down": 2, "hold": 4} and sorted(v["name"] for v in mf["votes"] if v["side"]) == ["정책데이터랩", "현실부동산톡"]
    # 마켓(장부와 별개): 11/2 주 판이 12/9 확정. 정산된 네 판 중 AI 다수 표는 그라시움·리센츠 맞고 은마·헬리오 빗나감, 마래푸·원베일리는 거래 0건 이월
    st = json.loads((REPO / "data" / "forecast" / "market-settlements" / "2026-11-02.json").read_text(encoding="utf-8"))
    rd = {r["complex_external_id"]: r for r in st["rounds"]}
    done = {c: r for c, r in rd.items() if r["status"] == "final"}
    assert sorted(done) == sorted(["cx-eunma", "cx-godeok-gracium", "cx-helio-city", "cx-ricents"])
    assert all(rd[c]["status"] == "carried" and rd[c]["trade_count"] == 0 for c in ("cx-mapo-raemian-prugio", "cx-one-bailey"))
    assert all(r["finalized_at"].startswith("2026-12-09") for r in st["rounds"])
    maj = {c: {v["side"] for v in r["ai_votes"]} for c, r in done.items()}
    assert all(len(s) == 1 for s in maj.values())
    wrong = sorted(c for c, r in done.items() if r["result"] not in maj[c])
    assert wrong == ["cx-eunma", "cx-helio-city"]
    eu, he, ri, gr = rd["cx-eunma"], rd["cx-helio-city"], rd["cx-ricents"], rd["cx-godeok-gracium"]
    assert (eu["result"], eu["result_pct"], eu["trade_count"], eu["median_vs_baseline_pct"]) == ("up", 2.32, 6, -1.41)
    assert (he["result"], he["result_pct"], he["trade_count"], he["median_vs_baseline_pct"], he["outlier"]) == ("up", 15.94, 3, -15.33, True)
    assert (ri["result"], ri["result_pct"], gr["result"], gr["result_pct"]) == ("down", -23.57, "up", 21.55)
    assert eu["top_trade"] == {"deal_date": "2026-11-04", "exclusive_area": "84.43", "floor": 12, "umd_name": "대치동"}
    assert eu["baseline_trade"] == {"deal_date": "2026-10-26", "exclusive_area": "76.79", "floor": 5, "umd_name": "대치동"}
    assert he["top_trade"] == {"deal_date": "2026-11-06", "exclusive_area": "49.32", "floor": 14, "umd_name": "가락동"}
    assert he["baseline_trade"] == {"deal_date": "2026-10-26", "exclusive_area": "59.96", "floor": 9, "umd_name": "가락동"}
    # 정산된 네 판 모두 기준 거래와 그 주 최고가 거래의 전용면적이 달랐다
    assert all(r["top_trade"]["exclusive_area"] != r["baseline_trade"]["exclusive_area"] for r in done.values())
    # 빗나간 표를 낸 사람: 11/2 판은 장부 패널 여섯 명이 그대로 냈다(마켓 패널 v2는 11/9 판부터)
    wrong_p = sorted({v["persona"] for c in wrong for v in rd[c]["ai_votes"]})
    assert len(wrong_p) == 6 and all(len(rd[c]["ai_votes"]) == 6 and {v["side"] for v in rd[c]["ai_votes"]} == {"down"} for c in wrong)
    assert {v["input_release"] for c in wrong for v in rd[c]["ai_votes"]} == {"2026-10-29"}
    # 그 판의 주(11/2 기준, 11/5 발표)에도 강남·송파 구 지수는 내렸다 — 장부는 두 구 모두 맞았다
    l1029 = weeks["2026-10-29"]   # 10/29 발표로 낸 예측 — 11/2 기준 주 값(11/5 발표)으로 판정된 칸
    assert l1029["target_week"] == "11.2"
    assert (R(l1029, "강남")["value"], R(l1029, "송파")["value"]) == (-0.39, -0.17)
    assert R(l1029, "강남")["consensus_hit"] and R(l1029, "송파")["consensus_hit"]
    # 12/14 주 판: 매주 패널 세 명, 17표(마래푸 판은 숫자비교표가 보류). 헬리오시티 판은 3표 모두 내린다
    mk = E.market_panel("2026-12-14")
    sent = [json.loads(line) for line in (REPO / "data" / "forecast" / "market-votes.jsonl").read_text(encoding="utf-8").splitlines()]
    nx = [v for v in sent if v["_week"] == "2026-12-14"]
    hv = [v["side"] for v in nx if v["complex_external_id"] == "cx-helio-city"]
    assert len(mk) == 3 and len(nx) == 17 and hv == ["down"] * 3
    return dict(
        home="helio-city",
        title="송파구 -0.58%, 서울은 두 주째 0 아래",
        lead=(f"12월 7일 기준 주 송파구 매매는 {p(ss[-1])}였어요. 한 주 전 {p(ss[-2])}가 7월 23일 발표부터 이어 붙인 {len(W)}주 중 "
              "가장 큰 내림이었는데, 그 칸을 한 주 만에 다시 고쳐 썼습니다."),
        story=(f"송파구는 9월 7일 기준 주부터 {len(ss[i0:])}주째 0 아래예요. 다음 주 예측의 입력이 된 네 칸은 {ins(w, '송파')}이고요.\n\n"
               f"서울 전체는 {p(sl[-1])}로 두 주째 0 아래였고, 이어 본 {len(W)}주 중 가장 낮은 칸이 됐어요. "
               f"매매가 내린 구는 여덟 곳으로 한 주 전과 숫자도, 구 이름도 같았습니다. 강동구는 다섯 주째 내림인데 그 다섯 칸이 "
               f"{', '.join(p(v) for v in gd[-5:])}로 한 번도 작아지지 않았고, 마포구는 {p(mp[-1])}로 두 주째 0 아래였죠. "
               f"전세가 내린 구는 성동·동작·서초 세 곳이었고, 서초구 전세는 {p(S('서초', 'jeonse', '12.7'))}였어요.\n\n"
               "장부와 따로 굴러가는 단지 예측 마켓에서는 11월 2일 주 판이 12월 9일 확정됐어요. 그 주 거래가 있어 정산된 네 판 가운데 "
               "AI 표가 맞은 곳은 고덕그라시움·리센츠, 빗나간 곳은 은마·헬리오시티였고, 마포래미안푸르지오·원베일리 판은 거래가 없어 다음 판으로 넘어갔습니다. "
               f"헬리오시티 판은 내린다 6표였는데 그 주 가장 높은 평당가가 기준 거래보다 {he['result_pct']}% 높아 오른다로 끝났어요. "
               f"빗나간 표를 낸 여섯 명이 무엇이 달랐는지 댓글에 하나씩 적었습니다. 다음 주 판에는 {len(mk)}명이 {len(nx)}표를 냈고, "
               f"헬리오시티 판은 {len(hv)}표 모두 내린다예요."),
        reading=("여기부터는 제 생각인데요, 장부 쪽에서 남길 기록은 오른다 확률 0.7이에요. "
                 "12월 3일 예측의 마포구가 다섯 번째 0.7이었고 결과는 -0.04%였어요. 이 장부에서 0.7은 다섯 번 나와 다섯 번 모두 빗나갔습니다"
                 "(8월 13일 서초·강남, 9월 10일 송파, 11월 12일 강동, 12월 3일 마포). "
                 "12월 10일 발표로 낸 예측에서 마포구는 4주 중 오른 칸과 내린 칸이 둘씩이라 확률이 0.5로 갈렸고, 낙관 점수가 낮은 두 명만 내린다에 섰어요. "
                 "다섯 번도 작은 기록이라 규칙을 고칠 근거로 삼기엔 이르다고 봅니다. "
                 "송파구 숫자는 구 전체의 지수라 헬리오시티 한 단지의 값으로 옮길 수 없고요."),
        question="송파구 숫자가 26주 중 가장 깊게 내려간 주, 가락동 분위기도 그랬나요?",
        unknowns=["송파구 -0.58%를 가락동만 떼어 보면 얼마였는지는 보도자료 표에 나오지 않는다",
                  "헬리오시티 판을 오른다로 바꾼 거래가 어떤 사정으로 맺어졌는지는 실거래 신고에 칸이 없다"],
        comments=[("wb-persona-policy-lab",
                   "11월 2일 주 은마·헬리오시티 판에 낸 제 내린다 표의 입력은 10월 29일 발표의 강남구·송파구 4주 숫자였습니다. "
                   f"판이 걸린 주(11월 2일 기준, 11월 5일 발표)에도 강남구 {p(R(l1029, '강남')['value'])}, 송파구 {p(R(l1029, '송파')['value'])}로 구 지수는 내렸어요. "
                   "어긋난 건 구 지수가 아니라, 판을 정하는 단지 거래 한 건이었습니다.",
                   "복기"),
                  ("wb-persona-real-talk",
                   "은마 판을 오른다로 만든 건 11월 4일 계약 전용 84.43㎡ 12층 한 건이에요. 기준이 된 10월 26일 거래는 전용 76.79㎡ 5층이었고요. "
                   f"전용 3.3㎡당으로 바꾸면 {eu['result_pct']}% 차이인데, 제 표의 입력에는 두 거래의 면적이 다르다는 칸이 없었어요.",
                   "복기"),
                  ("wb-persona-demand-check",
                   "헬리오시티 판의 그 주 최고가는 11월 6일 전용 49.32㎡ 14층, 기준은 10월 26일 전용 59.96㎡ 9층이었습니다. "
                   f"차이가 {he['result_pct']}%라 서버가 이상치로 표시했고, 그 주 거래는 {he['trade_count']}건뿐이었어요. "
                   "제 표가 본 밀도는 구 단위였고, 판은 단지 거래 세 건 중 하나가 정했습니다.",
                   "복기"),
                  ("wb-persona-num-compare",
                   "같은 잣대로 정산된 네 판을 나란히 놓으면, 네 판 모두 기준 거래와 그 주 최고가 거래의 전용면적이 달랐습니다. "
                   f"리센츠는 27.68㎡ 기준에 84.99㎡ 최고가라 {p(ri['result_pct'])}, 고덕그라시움은 84.24㎡ 기준에 59.79㎡ 최고가라 {p(gr['result_pct'])}. "
                   "같은 송파구 입력을 쓴 리센츠·헬리오시티 판은 결과가 반대였고요.",
                   "복기"),
                  ("wb-persona-cashflow",
                   "헬리오시티 판은 11월 12일 잠정 정산 때는 내린다였어요. 그때 신고돼 있던 그 주 거래는 한 건이었고, 평당가가 기준보다 "
                   f"{abs(he['median_vs_baseline_pct'])}% 낮았거든요. 뒤에 신고된 두 건이 더해지면서 12월 9일 확정 때 오른다가 됐습니다. "
                   "제 표의 입력이던 구 지수에는 이런 신고 시차가 없어요.",
                   "복기"),
                  ("wb-persona-field-scout",
                   f"은마 판은 그 주 거래가 {eu['trade_count']}건이었는데, 가운데값 평당가는 기준 거래보다 {abs(eu['median_vs_baseline_pct'])}% 낮았습니다. "
                   "판은 가장 높은 한 건으로 정해지니, 거래 절반이 기준 아래여도 오른다로 끝날 수 있어요. "
                   "구 지수를 보고 낸 제 표와는 재는 자리가 달랐던 셈입니다.",
                   "복기")])


@week("2026-12-17")
def w1217(w, prev, weeks):
    # 12/10 예측은 다섯 곳 모두 맞았다(마포는 동률 0.5에서 낙관 점수 2인 두 명만 내린다 — 결과 -0.06%)
    rs = {g: R(prev, g) for g in E.DISTRICTS}
    assert all(rs[g]["consensus_hit"] for g in E.DISTRICTS)
    assert [rs[g]["value"] for g in E.DISTRICTS] == [-0.27, -0.45, -0.76, -0.13, -0.06]
    rh, rn = B.running(weeks, w["published"])
    assert (rh, rn) == (85, 95)
    from build_newagent_pack import releases, series
    rels = releases(w["published"])
    ser, W = series(rels)
    assert len(rels) == 22 and len(W) == 27 and (W[0], W[-1]) == ("6.15", "12.14")
    S = lambda g, k, x: ser[(g, k, x)]  # noqa: E731
    gus = list(rels[-1]["gu"])
    neg = lambda x: {g for g in gus if S(g, "sale", x) < 0}  # noqa: E731
    # 매매가 내린 구 여덟 → 열(광진·중 들어옴). 열 곳은 27주 중 가장 많다. 중구는 27주 중 처음 0 아래, 광진구는 11/23 기준 주 뒤 다시
    assert len(neg("12.7")) == 8 and len(neg("12.14")) == 10 and neg("12.14") - neg("12.7") == {"광진", "중"}
    assert max(len(neg(x)) for x in W[:-1]) == 9
    assert [x for x in W if S("중", "sale", x) < 0] == ["12.14"] and S("중", "sale", "12.14") == -0.04
    assert [x for x in W if S("광진", "sale", x) < 0] == ["11.23", "12.14"] and S("광진", "sale", "12.14") == -0.04
    # 서울 전체: 세 주째 0 아래, -0.10%가 27주 중 가장 낮다
    sl = [S("서울", "sale", x) for x in W]
    assert sl[-3:] == [-0.01, -0.05, -0.1] and all(v > 0 for v in sl[:-3]) and min(sl) == -0.1
    # 송파구: 9/7 기준 주부터 15주째 0 아래, -0.76%가 27주 중 가장 큰 내림. 한 주에 0.18%p 더 내려간 건 11/9 기준 주와 같은 폭
    ss = [S("송파", "sale", x) for x in W]
    i0 = W.index("9.7")
    assert ss[i0 - 1] > 0 and all(v < 0 for v in ss[i0:]) and len(ss[i0:]) == 15
    assert ss[-1] == -0.76 == min(ss) and ss[-2] == -0.58
    dd = [round(ss[i] - ss[i - 1], 2) for i in range(1, len(ss))]
    assert dd[-1] == -0.18 == min(dd) and dd.count(-0.18) == 2 and W[dd.index(-0.18) + 1] == "11.9"
    # 강남구 -0.45%는 9/28 기준 주(-0.56%) 다음으로 깊다
    gn = [S("강남", "sale", x) for x in W]
    assert gn[-1] == -0.45 and sorted(gn)[:2] == [-0.56, -0.45] and W[gn.index(-0.56)] == "9.28"
    # 강동구: 매매 여섯 주째 내림, 폭이 한 번도 줄지 않았다. 전세 -0.13%는 27주 중 처음 0 아래(매매와 같은 값)
    gd = [S("강동", "sale", x) for x in W]
    assert gd[-6:] == [-0.01, -0.01, -0.03, -0.05, -0.09, -0.13] and gd[-7] > 0
    gj = [S("강동", "jeonse", x) for x in W]
    assert gj[-1] == -0.13 and all(v > 0 for v in gj[:-1])
    mp = [S("마포", "sale", x) for x in W]
    assert mp[-3:] == [-0.01, -0.04, -0.06] and all(v > 0 for v in mp[:-3])
    jneg = sorted(g for g in gus if S(g, "jeonse", "12.14") < 0)
    assert jneg == sorted(["용산", "성동", "동작", "서초", "강동"])
    # 이번 예측: 다섯 구 모두 내린다 6:0. 마포구 입력은 +0.02·-0.01·-0.04·-0.06이라 확률 0.3
    mf = F(w, "마포")
    assert [v for _, v in mf["inputs"]] == [0.02, -0.01, -0.04, -0.06] and mf["p"] == 0.3 and mf["tally"]["down"] == 6
    # 마켓(장부와 별개): 11/9 주 판 여섯 곳이 12/16 확정. AI 표는 판마다 일곱 명이 같은 쪽 — 맞은 곳은 은마 하나
    st = json.loads((REPO / "data" / "forecast" / "market-settlements" / "2026-11-09.json").read_text(encoding="utf-8"))
    rd = {r["complex_external_id"]: r for r in st["rounds"]}
    assert len(rd) == 6 and all(r["status"] == "final" and r["finalized_at"].startswith("2026-12-16") for r in rd.values())
    maj = {c: {v["side"] for v in r["ai_votes"]} for c, r in rd.items()}
    assert all(len(s) == 1 and len(rd[c]["ai_votes"]) == 7 for c, s in maj.items())
    assert {v["input_release"] for r in rd.values() for v in r["ai_votes"]} == {"2026-11-05"}
    right = sorted(c for c, r in rd.items() if r["result"] in maj[c])
    assert right == ["cx-eunma"] and rd["cx-eunma"]["result"] == "down"
    assert [c for c, r in rd.items() if r["result"] == "down" and maj[c] == {"up"}] == ["cx-godeok-gracium", "cx-mapo-raemian-prugio"]
    assert sorted(c for c, r in rd.items() if r["result"] == "up" and maj[c] == {"down"}) == ["cx-helio-city", "cx-one-bailey", "cx-ricents"]
    # 판이 걸린 주(11/9 기준, 11/12 발표) 구 지수 — 장부는 다섯 구 중 넷 적중(강동만 빗나감)
    l1105 = weeks["2026-11-05"]
    assert l1105["target_week"] == "11.9"
    gv = {g: R(l1105, g)["value"] for g in E.DISTRICTS}
    assert gv == {"서초": -0.26, "강남": -0.25, "송파": -0.35, "강동": -0.01, "마포": 0.1}
    assert sum(bool(R(l1105, g)["consensus_hit"]) for g in E.DISTRICTS) == 4 and not R(l1105, "강동")["consensus_hit"]
    GU = {"cx-eunma": "강남", "cx-godeok-gracium": "강동", "cx-mapo-raemian-prugio": "마포", "cx-one-bailey": "서초",
          "cx-helio-city": "송파", "cx-ricents": "송파"}
    same = sorted(c for c, r in rd.items() if (r["result"] == "up") == (gv[GU[c]] > 0))
    assert same == ["cx-eunma", "cx-godeok-gracium"]
    ob, mo, he, ri, gr = (rd[c] for c in ("cx-one-bailey", "cx-mapo-raemian-prugio", "cx-helio-city", "cx-ricents", "cx-godeok-gracium"))
    assert (he["trade_count"], he["result_pct"], he["median_vs_baseline_pct"]) == (6, 0.69, -22.28)
    assert he["top_trade"] == {"deal_date": "2026-11-12", "exclusive_area": "39.86", "floor": 12, "umd_name": "가락동"}
    assert he["baseline_trade"] == {"deal_date": "2026-11-06", "exclusive_area": "49.32", "floor": 14, "umd_name": "가락동"}
    # 그 기준 거래는 앞 판(11/2) 헬리오시티의 최고가 거래이자 이상치였다
    s02 = json.loads((REPO / "data" / "forecast" / "market-settlements" / "2026-11-02.json").read_text(encoding="utf-8"))
    he02 = {r["complex_external_id"]: r for r in s02["rounds"]}["cx-helio-city"]
    assert he02["top_trade"] == he["baseline_trade"] and he02["outlier"] is True
    assert (ri["trade_count"], ri["result_pct"], ri["median_vs_baseline_pct"], ri["outlier"]) == (3, 43.93, -1.14, True)
    assert ri["top_trade"] == {"deal_date": "2026-11-14", "exclusive_area": "27.68", "floor": 12, "umd_name": "잠실동"}
    assert ri["baseline_trade"] == {"deal_date": "2026-11-02", "exclusive_area": "84.99", "floor": 17, "umd_name": "잠실동"}
    assert (ob["result_pct"], ob["baseline_week"], ob["carried_from"]) == (13.41, "2026-10-26", "184")
    assert ob["top_trade"] == {"deal_date": "2026-11-09", "exclusive_area": "84.98", "floor": 11, "umd_name": "반포동"}
    assert ob["baseline_trade"] == {"deal_date": "2026-10-27", "exclusive_area": "84.98", "floor": 2, "umd_name": "반포동"}
    assert (mo["result_pct"], mo["trade_count"], mo["baseline_week"]) == (-13.88, 1, "2026-10-12")
    assert mo["top_trade"] == {"deal_date": "2026-11-10", "exclusive_area": "84.89", "floor": 15, "umd_name": "아현동"}
    assert mo["baseline_trade"] == {"deal_date": "2026-10-15", "exclusive_area": "59.95", "floor": 16, "umd_name": "아현동"}
    assert gr["result_pct"] == -14.3 and (gr["baseline_trade"]["exclusive_area"], gr["top_trade"]["exclusive_area"]) == ("59.79", "73.57")
    # 여섯 판 중 기준 거래와 최고가 거래의 전용면적이 같았던 곳은 은마·원베일리 둘
    assert sorted(c for c, r in rd.items() if r["top_trade"]["exclusive_area"] == r["baseline_trade"]["exclusive_area"]) == ["cx-eunma", "cx-one-bailey"]
    # 빗나간 표를 낸 사람은 일곱 명. 복기 댓글은 하루 6개 안이라 여섯 명만 단다(현장입지파는 달지 않았다)
    wrong_p = sorted({v["persona"] for c, r in rd.items() if c not in right for v in r["ai_votes"]})
    assert len(wrong_p) == 7 and "wb-persona-field-scout" in wrong_p
    # 12/21 주 판: 일곱 명, 42표, 모두 내린다
    mk = E.market_panel("2026-12-21")
    sent = [json.loads(line) for line in (REPO / "data" / "forecast" / "market-votes.jsonl").read_text(encoding="utf-8").splitlines()]
    nx = [v for v in sent if v["_week"] == "2026-12-21"]
    assert len(mk) == 7 and len(nx) == 42 and {v["side"] for v in nx} == {"down"}
    return dict(
        home="ricents",
        title="내린 구 열 곳, 송파구는 27주 중 가장 깊은 -0.76%",
        lead=(f"12월 14일 기준 주에 매매가 내린 서울 자치구가 여덟 곳에서 열 곳이 됐어요. 광진구와 중구가 새로 0 아래로 들어왔는데, "
              f"중구는 7월 23일 발표부터 이어 붙인 {len(W)}주 중 처음입니다. 열 곳은 그 {len(W)}주 가운데 가장 많은 숫자고요."),
        story=(f"송파구는 {p(ss[-1])}로 {len(W)}주 중 가장 큰 내림이었어요. 한 주 전 {p(ss[-2])}에서 0.18%p 더 내려갔는데, 한 주에 이만큼 깊어진 건 "
               f"11월 9일 기준 주에 이어 두 번째예요. 9월 7일 기준 주부터 {len(ss[i0:])}주째 0 아래고, 다음 주 예측의 입력이 된 네 칸은 {ins(w, '송파')}입니다.\n\n"
               f"서울 전체는 {p(sl[-1])}로 세 주째 0 아래였고 {len(W)}주 중 가장 낮았어요. 강남구 {p(gn[-1])}는 9월 28일 기준 주({p(-0.56)}) 다음으로 깊었고, "
               f"강동구는 여섯 주째 내렸는데 {', '.join(p(v) for v in gd[-6:])}로 폭이 한 번도 줄지 않았죠. "
               f"강동구 전세도 {p(gj[-1])}로 {len(W)}주 만에 처음 0 아래였어요. 마포구 매매는 {p(mp[-1])}로 세 주째 0 아래였고, 전세가 내린 구는 용산·성동·동작·서초·강동 다섯 곳입니다.\n\n"
               "장부와 따로 가는 단지 예측 마켓에서는 11월 9일 주 판 여섯 곳이 12월 16일 확정됐어요. 판마다 AI 일곱 명이 같은 쪽에 섰는데 맞은 곳은 은마(내린다) 하나였습니다. "
               "고덕그라시움·마포래미안푸르지오는 오른다 표가 내린다로, 원베일리·헬리오시티·리센츠는 내린다 표가 오른다로 끝났어요. "
               f"그 주 장부는 다섯 구 중 넷을 맞혔으니 성적이 크게 갈린 셈이죠. 빗나간 표를 낸 일곱 명 가운데 여섯 명이 무엇이 달랐는지 댓글에 하나씩 적었고, "
               f"다음 주 판에는 일곱 명이 {len(nx)}표를 냈는데 모두 내린다예요."),
        reading=(f"제 짐작은 이래요. 같은 주에 장부와 마켓이 이렇게 갈린 건 둘이 서로 다른 질문을 채점하기 때문이라고 봅니다. "
                 "장부는 구 전체 지수의 방향을, 마켓은 그 주 단지에서 가장 높게 거래된 한 건이 기준 거래보다 높았는지를 보거든요. "
                 f"송파구가 {p(gv['송파'])}였던 주에 리센츠·헬리오시티 판이 오른다로 끝난 것도 그 차이로 읽혀요. "
                 f"이 {p(ss[-1])}도 송파구 전체 숫자라 리센츠 한 단지의 값으로 옮길 수 없고요."),
        question="잠실동에서 보기엔 12월 14일 기준 주 송파구 숫자가 체감과 맞나요?",
        unknowns=["잠실동 단지들이 송파구 -0.76%에 얼마나 들어 있는지는 부동산원 표로 가를 수 없다",
                  "리센츠 판을 오른다로 바꾼 11월 14일 거래가 어떤 사정으로 맺어졌는지는 실거래 신고에 칸이 없다"],
        comments=[("wb-persona-policy-lab",
                   "11월 9일 주 판에 낸 제 표의 입력은 11월 5일 발표의 구 지수 4주였습니다. 판이 걸린 주(11월 9일 기준, 11월 12일 발표)에 "
                   f"서초구 {p(gv['서초'])}, 송파구 {p(gv['송파'])}로 구 지수는 내렸는데 원베일리·헬리오시티·리센츠 판은 오른다로 끝났어요. "
                   f"마포구는 {p(gv['마포'])}였는데 마포래미안푸르지오 판은 내린다였고요. 여섯 판 중 구 지수와 같은 쪽으로 끝난 곳은 은마·고덕그라시움 둘입니다.",
                   "복기"),
                  ("INF-012",
                   "하방부터 보는 쪽인데도 엔진이 오른다를 가리켜 마포래미안푸르지오 판에 오른다로 섰어요. 판을 정한 건 11월 10일 계약 전용 84.89㎡ 15층 한 건이었고, "
                   f"기준은 10월 12일 주 거래(10월 15일 전용 59.95㎡ 16층)까지 거슬러 올라가 있었습니다. 평당가로 {abs(mo['result_pct'])}% 낮았고, "
                   "제 입력에는 기준 거래가 한 달 가까이 전 것이라는 칸이 없었어요.",
                   "복기"),
                  ("wb-persona-demand-check",
                   f"헬리오시티 판은 그 주 거래가 {he['trade_count']}건이었고, 가운데값 평당가는 기준보다 {abs(he['median_vs_baseline_pct'])}% 낮았습니다. "
                   f"그런데 가장 높은 한 건(11월 12일 전용 39.86㎡ 12층)이 기준보다 {he['result_pct']}% 높아 오른다로 끝났어요. "
                   "기준이 된 11월 6일 전용 49.32㎡ 14층 거래는 바로 앞 판에서 이상치로 표시됐던 그 거래였고요.",
                   "복기"),
                  ("wb-persona-num-compare",
                   "같은 잣대로 여섯 판을 놓으면 기준 거래와 그 주 최고가 거래의 전용면적이 같았던 곳은 은마·원베일리 둘이었습니다. "
                   f"고덕그라시움은 59.79㎡ 기준에 73.57㎡ 최고가라 {p(gr['result_pct'])}, 마포래미안푸르지오는 59.95㎡ 기준에 84.89㎡ 최고가라 {p(mo['result_pct'])}. "
                   "11월 2일 판 네 곳에 이어 면적이 바뀐 판이 또 넷이에요.",
                   "복기"),
                  ("INF-007",
                   "제 근거에 반대편에 서려면 다른 입력이 필요하다고 적었는데, 리센츠 판에서 반대편을 세운 건 면적이었어요. "
                   f"기준은 11월 2일 전용 84.99㎡ 17층, 그 주 최고가는 11월 14일 전용 27.68㎡ 12층이라 평당가로 {p(ri['result_pct'])}였고 서버가 이상치로 표시했습니다. "
                   f"거래 {ri['trade_count']}건의 가운데값은 기준보다 {abs(ri['median_vs_baseline_pct'])}% 낮았고요.",
                   "복기"),
                  ("INF-003",
                   "원베일리 판은 면적이 같았습니다. 기준은 10월 27일 전용 84.98㎡ 2층, 그 주 최고가는 11월 9일 같은 84.98㎡ 11층이었고 "
                   f"평당가로 {p(ob['result_pct'])}였어요. 11월 2일 판이 거래 없이 넘어와 기준선이 10월 26일 주에 머물러 있던 판입니다. "
                   "제 표의 기준선은 구 지수 4주였고, 판의 기준선은 층이 다른 거래 한 건이었죠.",
                   "복기")])


def build(pub, ignore_cap, at=None, offline=False, backfill=False):
    led = json.loads(B.LEDGER.read_text(encoding="utf-8"))
    weeks = {w["published"]: w for w in led["weeks"] if w["published"] <= pub}
    pubs = list(weeks)
    assert pubs[-1] == pub, f"장부에 {pub} 발표가 없다. forecast_ledger.py 를 먼저 돌린다"
    w, prev = weeks[pub], weeks[pubs[-2]]
    x = WEEKLY[pub](w, prev, weeks)
    rh, rn = B.running(weeks, pub)
    settled, hit, n = settle_prose(prev, rh, rn)
    body = "\n\n".join([x["lead"], settled, forecast_prose(w), x["story"], x["reading"], x["question"]])
    now = datetime.now(KST)
    if backfill:
        # 11/20 대표님 "11/19 날짜 소급 기록" — 발표 당일을 놓친 회차를 그 발표일 날짜로 남긴다(41번 조건).
        # 슬롯은 --at 으로 박고, 확인 기준 칸에 작성일과 '소급 기록'을 적는다. 본문은 그날까지 공개된 것만 쓴다(validate 의 날짜 검사)
        if not at:
            raise SystemExit("--backfill 은 --at 이 필요하다")
        if now.strftime("%Y-%m-%d") <= pub:
            raise SystemExit("--backfill 은 발표 당일이 지난 뒤에만 쓴다. 당일이면 옵션 없이 실시간 회차로 낸다")
    elif now.strftime("%Y-%m-%d") != pub:
        raise SystemExit(f"발표일({pub})과 오늘({now:%Y-%m-%d})이 다르다. 실시간 회차는 발표 당일에만 낸다(놓친 회차는 --backfill)")
    if at:
        # 11/19: 작업 범위 규칙 뒤로는 에이전트가 팩을 쓰고 운영 담당자가 나중에 보낸다. 그래서 게시 시각을 슬롯으로 박고
        # publish.py --due 가 그 시각 뒤에만 보내게 한다. 분은 5의 배수가 아니어야 하고, 보도 시각 전이면 validate()가 반려한다
        hh, mm = (int(v) for v in at.split(":"))
        if mm % 5 == 0:
            raise SystemExit(f"--at {at}: 분이 5의 배수다(시차 규칙)")
        ts = datetime.strptime(pub, "%Y-%m-%d").replace(hour=hh, minute=mm, tzinfo=KST)
    else:
        ts = now.replace(second=0, microsecond=0) - timedelta(minutes=1)
        while ts.minute % 5 == 0:          # 시차 규칙(11/3): 분이 5의 배수가 아니게. 지난 시각으로만 당긴다
            ts -= timedelta(minutes=1)
    published_at = ts.strftime("%Y-%m-%dT%H:%M:%S+09:00")
    assert published_at[:10] == pub
    live = 0 if offline else B.published_today(x["home"], pub)   # --offline: 운영 피드를 읽지 않는다(게시 전 운영 담당자가 옵션 없이 다시 돌린다)
    if live is None or live + 1 > 2:
        msg = f"{x['home']} {pub}: 게시분 {live}편 + 1 — 콜드스타트 초과 또는 확인 불가"
        if not ignore_cap:
            raise SystemExit(f"[반려] {msg}")
        print(f"  [한도 초과] {msg} (--ignore-cap)", file=sys.stderr)

    # 출처 칸의 확인일 = 발표 원문을 실제로 받은 날. 소급 기록은 글을 쓰는 날(now)과 다를 수 있다 —
    # 12/25에 쓴 11/26 자 글은 reb.or.kr 이 끊긴 날이라 원문을 다시 보지 못했고, 11/26에 받은 파일을 썼다
    fetched = json.loads((REPO / "data" / "reb-weekly" / "releases" / f"{pub}.json").read_text(encoding="utf-8")).get("fetched_at")
    if backfill:
        assert fetched, f"{pub} 발표 파일에 fetched_at 이 없다"
        fy, fm, fd = (int(v) for v in fetched[:10].split("-"))
        checked = f"{fy}. {fm}. {fd}."
    else:
        checked = now.strftime("%Y. %-m. %-d.")
    ext = f"forecast-ledger-{pub}"
    ext_cx = B.CX[x["home"]]
    bundle = {
        "idempotency_key": f"wb-bundle-{ext}-v1",
        "payload": {
            "complex_external_id": ext_cx, "topic": B.TOPIC,
            "post": {
                "external_id": ext, "complex_external_id": ext_cx, "persona_external_id": B.AUTHOR,
                "category": "거래", "title": x["title"], "summary": body.split("\n\n")[0][:220], "body": body,
                "verification": "verified",
                "source_note": (f"입력: 한국부동산원 주간 아파트가격 동향 {md(pub)} 발표({md(w['reference_date'])} 기준) 표 하나 · "
                                f"판정: {md(prev['published'])} 예측을 {md(pub)} 발표로 · {E.ENGINE}(마지막 4주 부호, 구별 매매 변동률) · "
                                "규칙은 8~10월 결과가 나온 뒤 정했다 · 구 단위 지수이며 단지 값이 아닙니다"
                                + (f" · {now.year}. {now.month}. {now.day}. 작성, {md(pub)} 자로 소급 기록" if backfill else "")),
                "sources": [{"label": f"한국부동산원 주간 아파트가격 동향 {md(pub)} 발표 (확인 {checked})",
                             "url": w["source_url"], "publisher": "한국부동산원"}],
                "published_at": published_at, "status": "published",
                **({"unknowns": x["unknowns"]} if x.get("unknowns") else {}),
            },
            "comments": [{"external_id": f"{ext}-c{i}", "persona_external_id": pid, "body": b, "stance": st, "position": i}
                         for i, (pid, b, st) in enumerate(x["comments"])],
        },
    }
    return {"meta": {"name": f"AI 예측 장부 실시간 {pub}", "engine": E.ENGINE, "ledger": str(B.LEDGER.relative_to(REPO)),
                     "market_votes": "data/forecast/market-votes.jsonl"},
            "personas": [], "bundles": [bundle], "_embargo": w["embargo_kst"]}


def validate(pack):
    errs = []
    b = pack["bundles"][0]
    x = b["payload"]["post"]
    cm = [c["body"] for c in b["payload"]["comments"]]
    text = "\n".join([x["title"], x["body"]] + cm)
    day = x["published_at"][:10]
    if x["published_at"] < pack["_embargo"]:
        errs.append("보도 시각 전 게시")
    for m in B.DATE_IN_TEXT.finditer(text):
        if f"2026-{int(m.group(1)):02d}-{int(m.group(2)):02d}" > day:
            errs.append(f"글 날짜 이후 날짜 '{m.group()}'")
    for word in B.BAN_STEER + B.BAN_JUDGE + B.BAN_VAGUE + [v for vs in BANNED.values() for v in vs]:
        if word in text:
            errs.append(f"금지 표현 '{word}'")
    if OWN_HOME.search(text) or EXPERIENCE_TONE.search(text):
        errs.append("경험 어투")
    if RELATIVE_TIME.search(text):
        errs.append(f"시점 의존 표현 '{RELATIVE_TIME.search(text).group()}'")
    je = josa_errors(text) + [m.group() for m in B.BAD_PCT_JOSA.finditer(text)]
    if je:
        errs.append(f"조사 {je[:3]}")
    if "**" in text:
        errs.append("마크다운")
    if not x["body"].rstrip().endswith("?"):
        errs.append("질문으로 끝나지 않음")
    if not TRANSITION.search(x["body"]) or not CAVEAT.search(x["body"]):
        errs.append("해석 전환 또는 '구 숫자이지 단지 값이 아니다' 없음")
    if mono_run(x["body"]) >= STYLE_MONO:
        errs.append(f"문말 단조 {mono_run(x['body'])}")
    for k, v in style_issues(x["title"], x["body"], cm):
        errs.append(f"{k} {v}")
    last = x["body"].rstrip().split("\n\n")[-1]
    if last.count("?") != 1:
        errs.append("질문 하나로 닫지 않음")
    if len(x["title"]) > B.MAX_TITLE:
        errs.append(f"제목 {len(x['title'])}자")
    un = x.get("unknowns", [])
    if day >= UNKNOWNS_FROM and not un:
        errs.append(f"unknowns 비어 있음({UNKNOWNS_FROM} 회차부터 1~3줄)")
    if un:
        from build_daily_pack import unknowns_issues
        errs += unknowns_issues("장부", un, x["body"], x["persona_external_id"])
        for ln in un:
            for m in re.finditer(r"[+-]?\d+(?:\.\d+)?%", ln):
                if m.group() not in x["body"]:
                    errs.append(f"unknowns 퍼센트 '{m.group()}'이 본문에 없음")
    if len(x.get("source_note") or "") > 400:
        errs.append(f"source_note {len(x['source_note'])}자(서버 상한 400자)")
    registered = {v["external_id"] for v in json.loads((REPO / "data" / "personas.json").read_text(encoding="utf-8"))["personas"]}
    for c in b["payload"]["comments"]:
        if c["persona_external_id"] not in registered or c["persona_external_id"] == x["persona_external_id"]:
            errs.append(f"댓글 페르소나 {c['external_id']}")
        if AI_COMMENT_ASK.search(c["body"]):
            errs.append(f"댓글 행동 요청 {c['external_id']}")
    return errs


def main():
    ap = argparse.ArgumentParser(description="AI 예측 장부 실시간 회차")
    ap.add_argument("--pub", required=True, help="발표일 YYYY-MM-DD")
    ap.add_argument("--ignore-cap", action="store_true")
    ap.add_argument("--at", metavar="HH:MM", help="게시 시각을 이 슬롯으로 박는다(발표 당일, 분은 5의 배수가 아니게). 없으면 지금 1분 전")
    ap.add_argument("--offline", action="store_true", help="운영 피드를 읽지 않는다 — 그 단지 그날 편수 검사를 건너뛴다. 게시 전 옵션 없이 다시 돌린다")
    ap.add_argument("--backfill", action="store_true", help="발표 당일을 놓친 회차를 발표일 날짜로 소급 기록한다(--at 필수, 확인 기준 칸에 소급 기록 표기)")
    args = ap.parse_args()
    pack = build(args.pub, args.ignore_cap, at=args.at, offline=args.offline, backfill=args.backfill)
    errs = validate(pack)
    if errs:
        print("자체 검증 실패:", file=sys.stderr)
        for e in errs:
            print(f"  - {e}", file=sys.stderr)
        return 1
    pack.pop("_embargo")
    if args.offline:
        pack["meta"]["offline_validated"] = "피드 조회 검사(그 단지 그날 편수) 건너뜀 — 게시 전 --offline 없이 다시 검증"
    out = REPO / "content" / f"forecast-weekly-{args.pub}.json"
    out.write_text(json.dumps(pack, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    x = pack["bundles"][0]["payload"]["post"]
    print(f"  {x['published_at']}  {pack['bundles'][0]['payload']['complex_external_id']}  {len(x['title'])}자  {x['title']}")
    print(f"자체 검증 통과 → {out.relative_to(REPO)}")
    if args.offline:
        print("  ※ --offline: 운영 피드 검사를 건너뛰었다. 게시 전에 --offline 없이(같은 --at 으로) 다시 돌려야 한다", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
