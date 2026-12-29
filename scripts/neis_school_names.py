#!/usr/bin/env python3
"""나이스 학교기본정보 — 법정동 이름이 들어간 학교와 그 학교의 주소 속 동(12/29~).

  https://open.neis.go.kr/hub/schoolInfo   학교 이름(부분 일치) → 학교 종류·도로명주소·개교기념일 등

구의 법정동 이름에서 '동'을 뗀 말(가락동 → '가락')로 서울 학교를 찾고, 도로명주소 뒤 괄호에 적힌
동 이름과 나란히 놓는다. 그 구 주소인 학교만 센다. 키 없이 행 5개까지만 주므로 6곳이 넘는 이름은
학교 종류로 나눠 받고, 나눈 합이 전체 수와 다르면 gaps 에 남긴다. 한 글자 이름(중동 등)은 건너뛴다.

법정동 목록은 data/stores/<조회일>/<구코드>.json(공단 상가정보의 동 이름)에서 가져온다. 손으로 적지 않는다.

  python3 neis_school_names.py --gu 11710 --extra 해누리
결과: data/school-names/<조회일>/<구코드>.json
"""
import argparse, json, re, sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from neis_schedule import KST, call

REPO = Path(__file__).resolve().parent.parent
KINDS = ["초등학교", "중학교", "고등학교", "특수학교", "각종학교(초)", "각종학교(중)", "각종학교(고)", "방송통신중학교", "방송통신고등학교"]
SOURCE = {"name": "나이스 교육정보 개방 포털 — 학교기본정보(schoolInfo)",
          "url": "https://open.neis.go.kr/hub/schoolInfo",
          "publisher": "교육부·시도교육청"}


def find(stem):
    total, rows = call("schoolInfo", SCHUL_NM=stem)
    if total <= 5:
        return total, rows
    out = []
    for k in KINDS:
        n, r = call("schoolInfo", SCHUL_NM=stem, SCHUL_KND_SC_NM=k)
        out += r
    return total, out


def dong_in(addr2, dongs):
    """괄호 안에서 법정동 이름을 찾는다. 못 찾으면 None — 짐작하지 않는다"""
    hit = [d for d in dongs if re.search(rf"(?<![가-힣]){d}(?![가-힣])", addr2 or "")]
    return hit[0] if len(hit) == 1 else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--gu", nargs="+", required=True)
    ap.add_argument("--extra", nargs="*", default=[], help="동 이름과 무관하게 이름으로 더 찾을 학교(그 구 주소만, extra 칸에 따로 둔다)")
    a = ap.parse_args()
    today = datetime.now(KST).date().isoformat()
    for gu in a.gu:
        src = sorted((REPO / "data" / "stores").glob(f"*/{gu}.json"))[-1]
        st = json.loads(src.read_text(encoding="utf-8"))
        dongs = sorted({v["name"] for c in st["codes"].values() for v in c["by_ldong"].values()})
        name = st["signgu_name"]
        stems = {d: re.sub(r"(동|\d*가)$", "", d) for d in dongs}
        todo = {d: s for d, s in stems.items() if len(s) >= 2}
        with ThreadPoolExecutor(5) as ex:
            res = dict(zip(todo, ex.map(find, todo.values())))
        schools, gaps = {}, []
        for d, (total, rows) in res.items():
            if len({r["SD_SCHUL_CODE"] for r in rows}) != total:
                gaps.append(f"{todo[d]}: 전체 {total}곳 중 {len(rows)}곳만 받음")
            for r in rows:
                road = " ".join((r["ORG_RDNMA"] or "").split())
                if name not in road.split():
                    continue
                s = schools.setdefault(r["SD_SCHUL_CODE"], {
                    "name": r["SCHUL_NM"], "kind": r["SCHUL_KND_SC_NM"], "road": road,
                    "road_detail": " ".join((r["ORG_RDNDA"] or "").split()), "dong": dong_in(r["ORG_RDNDA"], dongs),
                    "founded": r["FOND_YMD"], "anniversary": r["FOAS_MEMRD"], "load": r["LOAD_DTM"], "stems": []})
                s["stems"].append(d)
        extra = [{"name": r["SCHUL_NM"], "kind": r["SCHUL_KND_SC_NM"], "road": " ".join((r["ORG_RDNMA"] or "").split()),
                  "road_detail": " ".join((r["ORG_RDNDA"] or "").split()), "dong": dong_in(r["ORG_RDNDA"], dongs),
                  "founded": r["FOND_YMD"], "anniversary": r["FOAS_MEMRD"], "load": r["LOAD_DTM"]}
                 for x in a.extra for r in find(x)[1] if name in (r["ORG_RDNMA"] or "").split()]
        out = {"source": SOURCE, "extra": extra, "gu": gu, "gu_name": name, "fetched_at": datetime.now(KST).isoformat(timespec="seconds"),
               "dongs": dongs, "skipped_short": sorted(set(dongs) - set(todo)), "gaps": gaps,
               "note": "stems = 이름에 들어 있는 법정동. dong = 도로명주소 상세 칸에서 읽은 법정동(못 읽으면 null)",
               "schools": sorted(schools.values(), key=lambda s: (s["stems"], s["kind"], s["name"]))}
        p = REPO / "data" / "school-names" / today / f"{gu}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        ok = [s for s in out["schools"] if s["dong"] in s["stems"]]
        bad = [s for s in out["schools"] if s["dong"] and s["dong"] not in s["stems"]]
        print(f"{name}: 동 {len(dongs)} · 학교 {len(schools)} · 같은 동 {len(ok)} · 다른 동 {len(bad)} · 동 못 읽음 {len(schools)-len(ok)-len(bad)} · 빈틈 {gaps or '없음'}")
        for s in bad:
            print("   ", s["name"], s["stems"], "→", s["dong"], "|", s["road"], s["road_detail"])
        for s in out["schools"]:
            if not s["dong"]:
                print("   ?", s["name"], s["road"], s["road_detail"])


if __name__ == "__main__":
    sys.exit(main())
