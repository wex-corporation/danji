#!/usr/bin/env python3
"""나이스 급식식단정보 — K-apt 교육시설 칸에 적힌 학교의 급식표(12/31~).

  https://open.neis.go.kr/hub/mealServiceDietInfo   학교·기간 → 날짜·끼니별 식단

키 없이는 한 번에 행 5개만 온다(neis_schedule.py 와 같다). 창을 반으로 쪼개 5행 이하로 받는다.
학교는 커밋된 학사일정 결과(data/school-calendar/)에 있는 학교를 그대로 쓴다 — 이름을 다시 고르지 않는다.
식단은 학교가 나이스에 미리 넣은 계획이라 실제 배식과 다를 수 있다. 요리명 뒤 괄호 숫자는 알레르기 유발 식품 번호라
raw 에 남기고 dishes 에서는 뗀다.

  python3 neis_meals.py --schools-from ../data/school-calendar/2026-12-23/godeok-gracium.json --from 20261221 --to 20270115
결과: data/school-meals/<조회일>/<slug>.json
"""
import argparse, json, os, re, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import neis_schedule as N


def meals(code, d0, d1, out, gaps):
    total, rows = N.call("mealServiceDietInfo", SD_SCHUL_CODE=code, MLSV_FROM_YMD=N.ymd(d0), MLSV_TO_YMD=N.ymd(d1))
    time.sleep(0.2)
    if total <= len(rows):
        out.extend(rows)
    elif d0 == d1:
        out.extend(rows)
        gaps.append({"date": N.ymd(d0), "total": total, "got": len(rows)})
    else:
        mid = d0 + (d1 - d0) // 2
        meals(code, d0, mid, out, gaps)
        meals(code, mid + timedelta(days=1), d1, out, gaps)


def dish(x):
    return re.sub(r"\s*\((?:\d+\.)*\d*\.?\)\s*$", "", x.strip()).strip()


def one(s, d0, d1):
    rows, gaps = [], []
    meals(s["code"], d0, d1, rows, gaps)
    ms = [{"date": r["MLSV_YMD"], "meal": r["MMEAL_SC_NM"], "raw": r["DDISH_NM"],
           "dishes": [dish(x) for x in r["DDISH_NM"].split("<br/>") if x.strip()],
           "kcal": r.get("CAL_INFO"), "load": r.get("LOAD_DTM")} for r in rows]
    ms.sort(key=lambda m: (m["date"], ["조식", "중식", "석식"].index(m["meal"])))
    assert len({(m["date"], m["meal"]) for m in ms}) == len(ms), s["name"]
    return {k: s[k] for k in ("code", "name", "kind", "kapt")} | {"meals": ms, "gaps": gaps}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--schools-from", required=True)
    ap.add_argument("--from", dest="d0", required=True)
    ap.add_argument("--to", dest="d1", required=True)
    a = ap.parse_args()
    cal = json.load(open(a.schools_from, encoding="utf-8"))
    d0, d1 = (datetime.strptime(x, "%Y%m%d").date() for x in (a.d0, a.d1))
    now = datetime.now(N.KST)
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(lambda s: one(s, d0, d1), cal["schools"]))
    out = {"complex": cal["complex"], "fetched_at": now.isoformat(timespec="seconds"),
           "source": "나이스 교육정보 개방 포털 급식식단정보(mealServiceDietInfo)", "url": N.HUB + "mealServiceDietInfo",
           "schools_from": os.path.relpath(os.path.abspath(a.schools_from), os.path.abspath(N.ROOT)), "window": [a.d0, a.d1],
           "note": "학교가 미리 넣은 식단 계획. 실제 배식과 다를 수 있다. 학교는 K-apt 교육시설 칸의 이름뿐이고 배정표가 아니다", "schools": res}
    d = os.path.join(N.ROOT, "data", "school-meals", now.strftime("%Y-%m-%d"))
    os.makedirs(d, exist_ok=True)
    json.dump(out, open(os.path.join(d, f"{cal['complex']}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for s in res:
        print(s["name"], len(s["meals"]), "행", s["gaps"] or "", (s["meals"][0]["date"], s["meals"][-1]["date"]) if s["meals"] else "")


if __name__ == "__main__":
    main()
