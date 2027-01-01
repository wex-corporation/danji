#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""라이브 글 품질 감사 — 게시된 글 전체를 같은 기준으로 채점한다.

출고 검사(shipping_audit.py)는 '서로 바꿔 끼워도 되는 글'만 본다. 이 스크립트는
CLAUDE.md 4·5장의 글쓰기 규칙을 **이미 나간 글**에 다시 걸어 기준선을 만든다.
품질이 나아지고 있는지는 이 숫자가 사이클마다 어떻게 움직이는지로 판단한다.

공개 API만 쓴다. 키가 필요 없어서 콘텐츠 저장소 밖의 에이전트도 그대로 돌릴 수 있다.

주의 — 글 상세 API(`/api/v1/posts/{id}`)는 부를 때마다 조회수를 1 올린다(2026-10-09 확인).
감사를 돌릴수록 유일한 반응 지표가 오염된다. 그래서 본문은 **로컬 팩(content/*.json)에서**
읽고, 조회수는 카운트가 안 오르는 목록 API에서 읽는다. 상세는 로컬 사본이 화면과 다르거나
사람 댓글이 있을 수 있는 글에만 부르고, 부른 횟수를 결과에 남긴다.

  python3 scripts/quality_audit.py                 # 전 단지
  python3 scripts/quality_audit.py --complex eunma # 한 단지
  python3 scripts/quality_audit.py --show Q6       # 특정 항목에 걸린 글만 자세히

결과: data/quality/<날짜>.json (글별 판정 + 요약). 같은 날 다시 돌리면 덮어쓴다.

항목 ID는 docs/writing-quality-loop.md 의 루브릭과 같다. 하나를 고치면 둘 다 고친다.
"""

import argparse
import json
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from itertools import combinations
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shipping_audit import COMPLEX_WORDS, get, jaccard, mask, tokens  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
KST = timezone(timedelta(hours=9))

# ── 하드 규칙: 하나라도 걸리면 결함 ─────────────────────────────
# 사실과 해석의 경계. 문장은 글마다 달라도 된다 — 같은 문장이 라이브 212편 중 108편에 박혀 있었다(10/31, W9)
TRANSITION = re.compile(r"여기서부터는\s*(해석|단서)|해석입니다|해석(을|하면|하자면|이에요|인데요)"
                        r"|제\s?(해석|생각|짐작|감상|읽기)(은|을|으로는|이에요|입니다|인데요)"
                        r"|(숫자|사실|자료|표)(는|가|이)?\s*여기까지|감상입니다")
DATED = re.compile(r"(확인|조회|기준|공개|발표)[^·]{0,20}20\d\d|20\d\d[.\-/]\s?\d{1,2}[.\-/]\s?\d{1,2}")
BANNED = {
    "출처불명": ["알려져 있", "라고 한다", "다고 한다", "인터넷에서", "찾아보니", "카더라", "들리는 말"],
    "경험창작": ["제가 살", "살아보니", "살아 보니", "우리 집은", "우리 동네는"],
    "고정도입": ["바깥 커뮤니티", "반복해서 올라오는"],
    "투자지시": ["매수하세요", "매도하세요", "지금 사", "지금 파", "지금이 기회", "오를 겁니다", "내릴 겁니다",
             "이하로 내놓지", "호가를 지켜"],
    # 학교 평가 딱지. 2026-11-03 규칙 변경으로 학교 수치·숫자 순위는 허용됐지만(school_issues), 딱지는 계속 막는다
    "서열": ["명문", "상위권", "최상위권", "학군지"],
    "우열비교": ["보다 낫", "보다 좋은 단지"],
    # 참고 인물 식별가능성 관리(명세 9.3). 11/3 인플루언서 말투 조사 문서의 별칭·채널명과 시그니처 표현.
    # 글·댓글·소개 어디에도 나오면 안 된다. 원본 대응표는 docs/persona-roster-2026-11.md(내부 전용)
    "사칭": ["빠르미", "브라이트튜브", "집읽남", "집 읽어 주는", "아기여우", "루크군", "봉급쟁이부자", "봉부닷컴",
           "명수네", "노부심", "부카페", "위포유", "머니고", "아임스마일", "청바람", "오디세이구", "다락방보보스",
           "단비쌤", "붇바위", "부동산공부방", "갓재우", "예측이 아니라 산수", "전망이 아니라 산수", "산수만 하겠",
           "너무 정상입니다", "퉁 쳐", "감이 아니라 데이터", "뭐라도 하면", "따뜻한 말은 다른 데", "부동산 담임",
           "콩을 심은 밭", "빵 공장", "빵공장", "천사도 악마도", "내 돈으로 살 수 있는 집 중", "잘 할 수 있죠",
           "추격 대신 선별", "제3의 봄", "보랏빛 소", "이자율 1%보다"],
    "말미고지": ["투자 권유가 아닙니다", "투자 판단은 본인"],
}
# 숫자+받침 있는 단위 뒤의 '로'('47명로'). '대·개'처럼 받침 없는 단위와
# ㄹ받침 단위('일·월')는 '로'가 맞다('24일로')
BAD_RO = re.compile(r"\d[\d,.]*\s?(명|층|원|동|분|회|건|권|년)로(?![가-힣])")
# '저희 집계'는 정상이다. 낱말로서의 '저희 집'만 잡는다
OWN_HOME = re.compile(r"저희 집(?!계)")

# ── 경고: 결함은 아니지만 품질 신호 ────────────────────────────
# 체험처럼 읽히는 어투. 데이터를 읽고 한 말일 수도 있어 사람이 문맥을 보고 판정한다
EXPERIENCE_TONE = re.compile(r"하더군요|더라고요|해 봤더니|가 보니")
RELATIVE_TIME = re.compile(r"오늘|어제|이번 주|지난주|이번 달|최근 들어")
# 서버가 2026-10 이후 AI 댓글에서 독자에게 행동을 청하거나 다음 글을 약속하는 문장을 지운다.
# 그런 문장뿐이면 422 empty_after_cleanup 으로 요청 전체를 거절한다(10/27 복구 중 확인. 규격 문서에는 없다).
# 서버 기준(10/31 서버 답변, 서버 저장소 docs/AGENT_INTEGRATION.md): 요구 어미가 붙은 독자 행동 요청과
# "다음 글에서 다루/알아보겠습니다"류 약속 문장을 걷어내고 남는 말이 8자 미만이면 거절. 아래는 그보다 넓게 잡는다
AI_COMMENT_ASK = re.compile(r"남겨\s?주|알려\s?주|적어\s?주|댓글로|제보|준비할게|덧붙이겠|이어서 적겠|다음 (주 )?글")
# 글 날짜 이후 날짜 검사(하루치·장부 생성기가 같이 쓴다). 2027-01-01에 고쳤다 — 전에는 연도를 2026으로 박아 둬서
# 2027년 글은 'M월 D일'이 무엇이든 전부 통과했다
DATE_KO = re.compile(r"(?:(20\d\d)년(?:은|엔|에는|의|에)? )?(\d{1,2})월 (\d{1,2})일")
DATE_PAST_WORD = re.compile(r"(그해|이듬해|지난해|작년|같은 해)(에|엔|의)? $")


def later_dates(text, d):
    """text 에서 글 날짜 d(YYYY-MM-DD) 뒤의 'M월 D일'을 돌려준다.
    연도가 붙어 있으면 그 연도로, 없으면 글과 같은 해로 읽는다. 반년 넘게 뒤로 읽히면(1월 글의 '12월 30일') 지난해로 본다.
    바로 앞에 '그해'·'지난해' 같은 말이 있으면 지난 날짜로 본다"""
    base, out = datetime.strptime(d, "%Y-%m-%d").date(), []
    for m in DATE_KO.finditer(text):
        if not m.group(1) and DATE_PAST_WORD.search(text[:m.start()]):
            continue
        y = int(m.group(1)) if m.group(1) else base.year
        try:
            t = base.replace(year=y, month=int(m.group(2)), day=int(m.group(3)))
        except ValueError:
            out.append(m.group())
            continue
        if not m.group(1) and (t - base).days > 180:
            continue
        if t > base:
            out.append(m.group())
    return out


MONO_RUN = 8          # '~니다.' 문말이 이만큼 연속되면 단조

# ── 문체 경고 W9~W13 (docs/writing-style.md). 2026-10-31 라이브 212편을 재서 넣었다 ──
# 결함은 아니다. 새 생성기는 validate()에서 style_issues()로 막고, 옛 글은 감사에서만 센다
STOCK_TRANSITION = "여기서부터는 해석입니다"
# 다짐·해명. 한계는 자료에 대한 사실로 한 번만 적는다("보도자료에 단지 이름이 없다"),
# 우리의 결심("~하지 않겠습니다")으로 적지 않는다
PLEDGE = re.compile(r"않겠습니다|적어 둡니다|적어 두겠|밝혀 둡|짐작으로")
# 장부식 나열 '서초 내린다 6 / 강남 내린다 6 / …'. 본문은 문장으로 쓴다
LEDGER = re.compile(r"(?:[^\n/.]|\.\d){1,30} / (?:[^\n/.]|\.\d){1,30} / ")
# 댓글이 글을 품평한다('이 글의 핵심', '나눠 적은 이유'). 댓글은 자기 관점을 하나 보탠다
COMMENT_REVIEW = re.compile(r"이 글|본문|핵심이겠|핵심입니다|나눠 적은|정리해 주")
STYLE_MONO = 4        # 새 글 기준. '~니다.' 4연속이면 문말을 섞는다(W2는 옛 글 감시용 8)


def style_issues(title, body, comments=()):
    """새 글에 거는 문체 검사. (ID, 설명) 목록을 돌려준다. 감사(W9~W13)와 생성기가 같이 쓴다."""
    out = []
    if STOCK_TRANSITION in body:
        out.append(("W9", f"판박이 전환문 '{STOCK_TRANSITION}'"))
    if LEDGER.search(body):
        out.append(("W10", f"장부식 나열 '{LEDGER.search(body).group()[:30]}'"))
    pl = PLEDGE.findall(body)
    if pl:
        out.append(("W11", f"다짐·해명 {'/'.join(sorted(set(pl)))}"))
    rv = [m.group() for c in comments for m in COMMENT_REVIEW.finditer(c)]
    if rv:
        out.append(("W12", f"댓글이 글을 품평 {'/'.join(sorted(set(rv)))}"))
    first = re.split(r"[\s,]", body.strip(), 1)[0]
    if any(first.startswith(w) for w in COMPLEX_WORDS) and first.endswith("의"):
        out.append(("W13", f"보고서식 첫 문장 '{first} …'"))
    return out
# ── 학교 지표 규칙 v2 (2026-11-03 대표님 "학교 서열금지 규칙 바꾸자") ──────────────
# 예전 규칙은 학교 이야기를 서열 어휘 금지 하나로 막았다. 이제 공식 출처의 학교 수치(진학 실적·학생 수 등)와
# 숫자 순위는 쓴다. 대신 아래를 지킨다. 원문은 CLAUDE.md 4장 '학교 지표'
SCHOOL_OUTCOME = re.compile(r"서울대|합격자|등록자|진학 실적|진학률|진학자|의대 (합격|진학)|SKY|학업성취")
SCHOOL_RANK = re.compile(r"\d+(곳|개 학교|개교) 중 \d+(번째|위)|\d+위")
SCHOOL_BASIS = re.compile(r"20\d\d학년도|20\d\d년 (입시|졸업|공시)")
SCHOOL_SMALL = re.compile(r"(합격|등록|진학)[^.?!\n]{0,12}(?<!\d)[12]명")
SCHOOL_PRICE = re.compile(r"\d\s?억|시세|집값|매매가|평당|호가|프리미엄")
SCHOOL_SOURCES = ("학교알리미", "교육부", "교육청", "대학교", "국회", "의원실", "한국교육개발원", "교육통계")


def school_issues(text, persona, sources):
    """학교 수치가 나오는 글의 검사. 문제 목록을 돌려준다(빈 목록이면 통과)."""
    if not SCHOOL_OUTCOME.search(text):
        return []
    out = []
    if persona.startswith("adv-"):
        out.append("홍보 페르소나는 진학 실적·학교 순위를 쓰지 않는다")
    labels = " ".join(f"{x.get('label', '')} {x.get('publisher', '')}" for x in sources)
    if not any(k in labels for k in SCHOOL_SOURCES) or "기사" in labels:
        out.append("학교 수치의 출처가 공식 공시·국회 제출 자료 원문이 아니다")
    if not SCHOOL_BASIS.search(text):
        out.append("학년도·연도 기준이 없다")
    if SCHOOL_RANK.search(text) and not re.search(r"\d+(곳|개 학교|개교) 중", text):
        out.append("순위에 비교군(몇 곳 중)이 없다")
    if SCHOOL_SMALL.search(text):
        out.append(f"소수 셀 '{SCHOOL_SMALL.search(text).group()}' — 3명 미만은 '3명 미만'으로 쓴다")
    for sent in re.split(r"(?<=[.?!])\s+", text):
        if SCHOOL_OUTCOME.search(sent) and SCHOOL_PRICE.search(sent):
            out.append(f"학교 수치와 가격을 한 문장에 엮었다: '{sent[:40]}'")
    return out


SIM_WARN = 0.35       # 마스킹 후 어절 자카드. 출고 검사 임계값과 같다
STALE_DAYS = 14       # 시점 의존 표현이 이 기간보다 오래된 글에 있으면 낡은 글


def has_batchim(ch):
    code = ord(ch) - 0xAC00
    return 0 <= code <= 11171 and code % 28 != 0


def josa_errors(text):
    """단지명 바로 뒤 조사만 본다. 일반 낱말은 어미와 구분이 안 돼 오탐이 많다."""
    errs = []
    for w in sorted(COMPLEX_WORDS, key=len, reverse=True):
        for m in re.finditer(re.escape(w) + r"(은|는|이|가|을|를|과|와)(?![가-힣])", text):
            j = m.group(1)
            want_batchim = j in ("은", "이", "을", "과")
            if has_batchim(w[-1]) != want_batchim:
                errs.append(m.group())
    errs += [m.group() for m in BAD_RO.finditer(text)]
    return errs


def mono_run(body):
    run = best = 0
    for s in re.split(r"(?<=[.?!])\s+", body):
        if s.rstrip().endswith("니다."):
            run += 1
            best = max(best, run)
        else:
            run = 0
    return best


def kst(ts):
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(KST)


def local_index():
    """content/*.json 의 글을 external_id 로 모은다. 같은 ID가 여러 팩에 있으면 전부 후보로 둔다."""
    idx = defaultdict(list)
    for f in sorted((REPO / "content").glob("*.json")):
        try:
            pack = json.loads(f.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        for b in pack.get("bundles") or []:
            pl = b.get("payload") or {}
            post = pl.get("post")
            if post and post.get("external_id"):
                idx[post["external_id"]].append((post, pl.get("comments") or []))
    return idx


def load_post(item, idx, stats):
    """화면과 같은 로컬 사본이 있으면 그걸 쓰고, 없으면 상세 API를 부른다(조회수 +1)."""
    for post, comments in idx.get(item.get("external_id") or "", []):
        same = (post.get("title") == item.get("title")
                and (post.get("summary") or "").strip() == (item.get("summary") or "").strip())
        live_cc = item.get("comment_count", 0)
        # 화면 댓글이 로컬보다 많으면 사람 댓글이 있을 수 있다 → 상세를 본다
        if same and live_cc <= len(comments):
            stats["local"] += 1
            d = dict(item)
            d.update(body=post.get("body", ""), sources=post.get("sources") or [],
                     source_note=post.get("source_note", ""),
                     # 서버에서 댓글이 사라졌으면 남은 게 어느 것인지 모르므로 본문을 비교에 쓰지 않는다
                     comments=[dict(c, author_trust="ai") for c in comments] if live_cc == len(comments) else [],
                     _sent_comments=len(comments))
            return d
    stats["detail"] += 1
    d = get(f"/api/v1/posts/{item['id']}")
    d["views"] = item.get("views", d.get("views", 0))   # 방금 오른 1을 빼고 목록 값을 쓴다
    time.sleep(0.08)
    return d


def audit_post(d, today):
    title, body, summary = d.get("title") or "", d.get("body") or "", d.get("summary") or ""
    srcs = d.get("sources") or []
    note = d.get("source_note") or ""
    comments = d.get("comments") or []
    text = "\n".join([title, summary, body])
    hard, warn = {}, {}

    verified = d.get("verification") == "verified"
    # Q1 출처: verified 면 출처가 있어야 한다
    if verified and not srcs:
        hard["Q1"] = "verified 인데 sources 없음"
    # Q2 사실/해석 분리. 사실 글(verified)에만 건다 — 의견 글은 전부가 해석이다
    if verified and len(body) >= 400 and not TRANSITION.search(body):
        hard["Q2"] = "전환 문장 없음 — 해석이 섞였는지 확인"
    # Q3 질문으로 닫기
    if not body.rstrip().endswith("?"):
        hard["Q3"] = "질문으로 끝나지 않음: " + body.rstrip()[-30:]
    # Q4 제목 34자
    if len(title) > 34:
        hard["Q4"] = f"제목 {len(title)}자"
    # Q5 마크다운
    if "**" in text:
        hard["Q5"] = "** 노출"
    # Q6 금지 표현
    hits = [f"{k}:{w}" for k, ws in BANNED.items() for w in ws if w in text]
    hits += [f"경험창작:{m.group()}" for m in OWN_HOME.finditer(text)]
    if hits:
        hard["Q6"] = ", ".join(hits)
    # Q7 조사
    je = josa_errors(text)
    if je:
        hard["Q7"] = ", ".join(je[:5])

    # W6 출처에 확인·조회 날짜가 없다. 자료가 갱신되면 이 글이 언제 기준인지 알 수 없다
    if verified and srcs and not (DATED.search(note) or any(DATED.search(s.get("label", "")) for s in srcs)):
        warn["W6"] = "출처·노트에 확인일 없음"
    # W7 체험처럼 읽히는 어투
    tone = sorted(set(EXPERIENCE_TONE.findall(body)))
    if tone:
        warn["W7"] = "/".join(tone)
    # W1 시점 의존 표현이 오래된 글에 남아 있다
    age = (today - kst(d["published_at"]).date()).days
    rel = sorted(set(RELATIVE_TIME.findall(body)))
    if rel and age > STALE_DAYS:
        warn["W1"] = f"{age}일 된 글에 {'/'.join(rel)}"
    # W2 문말 단조
    mr = mono_run(body)
    if mr >= MONO_RUN:
        warn["W2"] = f"'니다.' {mr}연속"
    # W3 관점 댓글
    ai_comments = [c for c in comments if (c.get("author_trust") or c.get("author_type")) == "ai"]
    humans = [c for c in comments if (c.get("author_trust") or "ai") != "ai"]
    live_ai = d.get("comment_count", len(comments)) - len(humans)
    if live_ai < 2:
        warn["W3"] = f"관점 댓글 {live_ai}개"
    # W8 보낸 댓글이 서버에서 사라졌다(2026-09 단지 소실 때 같이 빠진 것으로 보인다)
    sent = d.get("_sent_comments")
    if sent is not None and d.get("comment_count", 0) < sent:
        warn["W8"] = f"보낸 댓글 {sent}개 → 화면 {d.get('comment_count', 0)}개"
    # W9~W13 문체
    for k, v in style_issues(title, body, [c.get("body", "") for c in comments
                                           if (c.get("author_trust") or c.get("author_type") or "ai") == "ai"]):
        warn[k] = v

    return {
        "id": d["id"], "ext": d.get("external_id"), "complex": d.get("complex_slug"),
        "persona": d.get("persona_handle") or d.get("author_name"), "category": d.get("category"),
        "title": title, "published_at": d["published_at"], "age_days": age,
        "views": d.get("views", 0), "likes": d.get("likes", 0), "helpful": d.get("helpful_count", 0),
        "comments": len(comments), "human_comments": len(humans),
        "hard": hard, "warn": warn,
        "comment_bodies": [c.get("body", "") for c in ai_comments],
        "_tok": tokens(mask(body)),
    }


def main():
    ap = argparse.ArgumentParser(description="라이브 글 품질 감사")
    ap.add_argument("--complex", dest="only")
    ap.add_argument("--show", help="이 항목(Q1~Q7, W1~W13)에 걸린 글을 전부 출력")
    args = ap.parse_args()

    today = datetime.now(KST).date()
    cxs = [c for c in get("/api/v1/complexes?limit=50")["items"]
           if c["post_count"] > 0 and "테스트" not in c["name"]]
    if args.only:
        cxs = [c for c in cxs if c["slug"] == args.only]

    idx = local_index()
    stats = Counter()
    rows = []
    for c in cxs:
        for it in get(f"/api/v1/posts?complex={c['slug']}&limit=100")["items"]:
            rows.append(audit_post(load_post(it, idx, stats), today))
        print(f"  수집 {c['name']} 누적 {len(rows)}편", file=sys.stderr, flush=True)
    print(f"  본문 출처: 로컬 팩 {stats['local']}편 · 상세 API {stats['detail']}편"
          f"(이 {stats['detail']}편은 조회수가 1씩 올랐다)", file=sys.stderr)

    # W4 고유성: 마스킹 후 다른 라이브 글과 너무 닮았다
    for a, b in combinations(rows, 2):
        s = jaccard(a["_tok"], b["_tok"])
        for x, y in ((a, b), (b, a)):
            if s >= SIM_WARN and s > x.get("_sim", 0):
                x["_sim"], x["warn"]["W4"] = s, f"{s:.2f} ↔ {y['ext']}"
    # W5 댓글 돌려쓰기: 같은 댓글 본문이 여러 글에 달렸다
    cnt = Counter(b for r in rows for b in r["comment_bodies"])
    for r in rows:
        dup = [b for b in r["comment_bodies"] if cnt[b] > 1]
        if dup:
            r["warn"]["W5"] = f"중복 댓글 {len(dup)}개: {dup[0][:30]}"

    n = len(rows)
    clean = [r for r in rows if not r["hard"]]
    by_check = Counter(k for r in rows for k in list(r["hard"]) + list(r["warn"]))
    by_cx = defaultdict(lambda: [0, 0])
    by_persona = defaultdict(lambda: [0, 0])
    for r in rows:
        by_cx[r["complex"]][0] += 1
        by_cx[r["complex"]][1] += bool(r["hard"])
        by_persona[r["persona"]][0] += 1
        by_persona[r["persona"]][1] += len(r["hard"])

    print(f"\n[품질 감사] {today} · 라이브 {n}편")
    print(f"하드 규칙 무결함 {len(clean)}편 ({len(clean) / max(n, 1) * 100:.0f}%)\n")
    names = {"Q1": "출처·확인일", "Q2": "사실/해석 분리", "Q3": "질문으로 닫기", "Q4": "제목 34자",
             "Q5": "마크다운", "Q6": "금지 표현", "Q7": "조사",
             "W1": "낡은 시점 표현", "W2": "문말 단조", "W3": "관점 댓글 부족",
             "W4": "다른 글과 유사", "W5": "댓글 돌려쓰기", "W6": "출처 확인일 없음",
             "W7": "체험 어투(문맥 판정)", "W8": "댓글 유실",
             "W9": "판박이 전환문", "W10": "장부식 나열", "W11": "다짐·해명", "W12": "댓글이 글 품평",
             "W13": "보고서식 첫 문장"}
    for k in sorted(names, key=lambda k: (k[0], int(k[1:]))):
        print(f"  {k} {names[k]:12} {by_check.get(k, 0):>4}편")
    print("\n단지별 결함 글")
    for cx, (tot, bad) in sorted(by_cx.items()):
        print(f"  {cx:24}{bad:>3} / {tot}")
    print("\n페르소나별 결함 수 (상위 8)")
    for p, (tot, bad) in sorted(by_persona.items(), key=lambda x: -x[1][1])[:8]:
        print(f"  {p:16} 결함 {bad:>3} · 글 {tot}")
    print(f"\n반응: 조회 {sum(r['views'] for r in rows)} · 공감 {sum(r['likes'] for r in rows)} · "
          f"도움돼요 {sum(r['helpful'] for r in rows)} · 사람 댓글 {sum(r['human_comments'] for r in rows)}")

    if args.show:
        print(f"\n=== {args.show} ===")
        for r in rows:
            v = r["hard"].get(args.show) or r["warn"].get(args.show)
            if v:
                print(f"  [{r['complex']}] {r['ext']} | {r['title'][:28]} | {v}")

    out = REPO / "data" / "quality" / f"{today}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    for r in rows:
        r.pop("_tok", None); r.pop("_sim", None); r.pop("comment_bodies", None)
    out.write_text(json.dumps({
        "checked_at": datetime.now(KST).isoformat(timespec="seconds"),
        "posts": n, "clean": len(clean), "by_check": dict(by_check),
        "body_source": {"local_pack": stats["local"], "detail_api": stats["detail"]},
        "by_complex": {k: {"posts": v[0], "defective": v[1]} for k, v in by_cx.items()},
        "rows": rows,
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"\n→ {out.relative_to(REPO)}")


if __name__ == "__main__":
    main()
