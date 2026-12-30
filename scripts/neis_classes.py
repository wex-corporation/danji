#!/usr/bin/env python3
"""나이스 학급정보 — K-apt 교육시설 칸에 적힌 학교의 학년별 학급 수와 반 이름(12/30~).

  https://open.neis.go.kr/hub/schoolInfo   학교 이름 → 표준학교코드·설립 구분
  https://open.neis.go.kr/hub/classInfo    학교·학년도·학년 → 반 이름 행

키 없이는 한 번에 행 5개만 온다(pIndex·CLASS_NM 필터 무시 — 12/30 확인). 그래서 학년마다
  total  서버가 말한 행 수(list_total_count)
  names  실제로 받은 반 이름(최대 5개). total 과 같으면 full=true
로 나눠 적는다. 반 이름이 빈 행이 섞이는 학교가 있다(blank) — 그런 학년의 total 을 학급 수로 읽지 않는다.
자료는 2025·2026학년도만 있다(다른 학년도는 0행, 12/30 확인).

  python3 neis_classes.py --year 2026 --complex one-bailey mapo-raemian-prugio eunma godeok-gracium
결과: data/school-classes/<조회일>/<slug>.json
"""
import argparse, json, os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import neis_schedule as N

GRADES = {"초등학교": 6, "중학교": 3, "고등학교": 3}


def classes(s, year):
    def one(g):
        total, rows = N.call("classInfo", SD_SCHUL_CODE=s["code"], AY=year, GRADE=g)
        names = [r.get("CLASS_NM") for r in rows]
        return str(g), {"total": total, "names": sorted(x for x in names if x), "blank": sum(not x for x in names),
                        "full": total == len(rows)}, {r.get("LOAD_DTM") for r in rows}
    with ThreadPoolExecutor(3) as ex:
        res = list(ex.map(one, range(1, GRADES.get(s["kind"], 3) + 1)))
    return {g: v for g, v, _ in res}, sorted(set().union(*(l for _, _, l in res)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--complex", nargs="+", required=True)
    ap.add_argument("--year", nargs="+", default=["2026"])
    ap.add_argument("--kind", default="초중고", help="초·중·고 가운데 볼 학교")
    a = ap.parse_args()
    now = datetime.now(N.KST)
    for slug in a.complex:
        field, names, info_file = N.kapt_schools(slug)
        out = {"slug": slug, "fetched_at": now.isoformat(timespec="seconds"), "kapt_field": field, "kapt_file": info_file,
               "source": "나이스 교육정보 개방 포털 학급정보(classInfo)·학교기본정보(schoolInfo)",
               "note": "키 없이 학년마다 행 5개까지. total 은 서버가 말한 행 수, full=false 면 이름을 다 못 받았다. 배정표가 아니다",
               "schools": [], "failures": []}
        for kind, part in names:
            if kind[0] not in a.kind:
                continue
            q = N.normalize(kind, part)
            try:
                s = N.school(q)
            except SystemExit as e:
                out["failures"].append({"kapt": part, "query": q, "error": str(e)})
                continue
            s["estab"] = N.call("schoolInfo", SCHUL_NM=q)[1][0].get("FOND_SC_NM")     # 공립·사립·국립
            s["years"] = {}
            for y in a.year:
                s["years"][y], s["load"] = classes(s, y)
            out["schools"].append(s)
            print(slug, s["name"], {y: [(g, v["total"], v["names"][:5], v["blank"]) for g, v in d.items()] for y, d in s["years"].items()})
        d = os.path.join(N.ROOT, "data", "school-classes", now.strftime("%Y-%m-%d"))
        os.makedirs(d, exist_ok=True)
        json.dump(out, open(os.path.join(d, f"{slug}.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
