#!/usr/bin/env python3
"""나이스 학사일정 — K-apt 교육시설 칸에 적힌 학교의 학사일정(12/23~).

  https://open.neis.go.kr/hub/schoolInfo       학교 이름 → 표준학교코드
  https://open.neis.go.kr/hub/SchoolSchedule   학교·기간 → 날짜별 행사

키 없이도 된다. 다만 키가 없으면 한 번에 행 5개만 주고 pIndex 를 무시한다(12/23 확인 —
list_total_count 58인데 1·2·3쪽이 같은 5행). 그래서 기간을 반으로 나눠 가며 창마다
5행 이하가 될 때까지 쪼갠다. 하루에 행이 6개 넘으면 그날은 다 받지 못했다고 남긴다.

학교는 K-apt 기본정보 교육시설 칸(관리주체 자기기입)에서만 고른다. 배정표가 아니다.
이름으로 schoolInfo 를 찾아 서울(B10) 한 곳만 나오는 경우만 쓴다 — 둘 이상이면 멈춘다.

  python3 neis_schedule.py --complex godeok-gracium --from 20261215 --to 20270305
결과: data/school-calendar/<조회일>/<slug>.json
"""
import argparse, json, os, sys, time, urllib.parse, urllib.request
from datetime import date, datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))
UA = "danji-content-agent/1.0"
HUB = "https://open.neis.go.kr/hub/"
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SOURCE = {
    "name": "나이스 교육정보 개방 포털 — 학사일정(SchoolSchedule)·학교기본정보(schoolInfo)",
    "url": "https://open.neis.go.kr/portal/data/service/selectServicePage.do?infId=OPEN17220190722175038389180",
    "publisher": "교육부·시도교육청",
}


def call(svc, **p):
    p.update(Type="json", ATPT_OFCDC_SC_CODE="B10", pIndex=1, pSize=100)
    if os.environ.get("NEIS_KEY"):
        p["KEY"] = os.environ["NEIS_KEY"]
    url = HUB + svc + "?" + urllib.parse.urlencode(p)
    for i in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=30) as r:
                d = json.load(r)
            break
        except Exception:
            if i == 3:
                raise
            time.sleep(2 * (i + 1))
    k = next(iter(d))
    if k == "RESULT":
        code = d["RESULT"].get("CODE")
        if code == "INFO-200":          # 해당하는 데이터가 없습니다
            return 0, []
        raise RuntimeError(f"{svc} {d['RESULT']}")
    head, body = d[k][0]["head"], d[k][1]["row"]
    total = head[0]["list_total_count"]
    assert head[1]["RESULT"]["CODE"] == "INFO-000", head
    return total, body


def school(name):
    total, rows = call("schoolInfo", SCHUL_NM=name)
    if total != 1:
        raise SystemExit(f"{name}: 서울에서 {total}곳이 나온다 — 이름을 짐작해 고르지 않는다")
    r = rows[0]
    return {"code": r["SD_SCHUL_CODE"], "name": r["SCHUL_NM"], "kind": r["SCHUL_KND_SC_NM"],
            "address": r["ORG_RDNMA"], "founded": r.get("FOND_YMD"), "office": r.get("JU_ORG_NM")}


def ymd(d):
    return d.strftime("%Y%m%d")


def schedule(code, d0, d1, out, gaps):
    total, rows = call("SchoolSchedule", SD_SCHUL_CODE=code, AA_FROM_YMD=ymd(d0), AA_TO_YMD=ymd(d1))
    time.sleep(0.3)
    if total <= len(rows):
        out.extend(rows)
        return
    if d0 == d1:                         # 하루에 6행 넘게 — 다 받지 못했다
        out.extend(rows)
        gaps.append({"date": ymd(d0), "total": total, "got": len(rows)})
        return
    mid = d0 + (d1 - d0) // 2
    schedule(code, d0, mid, out, gaps)
    schedule(code, mid + timedelta(days=1), d1, out, gaps)


def kapt_schools(slug):
    import glob, re
    fs = sorted(glob.glob(os.path.join(ROOT, "data", "complex-info", f"{slug}*.json")))
    info = json.load(open(fs[-1]))
    field = info["education_facility"]
    names = []
    for kind, inner in re.findall(r"(초등학교|중학교|고등학교)\(([^)]*)\)", field):
        for part in [x.strip() for x in inner.split(",") if x.strip()]:
            names.append((kind, part))
    return field, names, os.path.basename(fs[-1])


# 학년별 행사 여부 칸. 같은 날 학년마다 다른 행사가 있으면 행이 따로 온다(12/23 한영외고 방학식 3학년 12/30 · 1·2학년 12/31).
# 12/23 첫 조회분은 이 칸 없이 저장됐다 — 한영외고만 grade_detail 로 다시 받아 붙였다
GRADE_COLS = ["ONE_GRADE_EVENT_YN", "TW_GRADE_EVENT_YN", "THREE_GRADE_EVENT_YN",
              "FR_GRADE_EVENT_YN", "FIV_GRADE_EVENT_YN", "SIX_GRADE_EVENT_YN"]

SUFFIX = {"초등학교": "초등학교", "중학교": "중학교", "고등학교": "고등학교"}


def normalize(kind, part):
    """K-apt 칸의 줄임 이름 → 나이스 검색 이름. 짐작이 들어가는 곳이라 규칙을 좁게 둔다."""
    n = part.replace(" ", "")
    if n.endswith("초등하교"):                           # 원베일리 칸의 오타 '계성초등하교'(12/24) — 결과 파일에 kapt 원문이 남는다
        n = n[:-2] + "학교"
    if n.endswith(kind) or n.endswith("여자고등학교") or n.endswith("외국어고등학교"):
        return n
    if kind == "초등학교" and n.endswith("초"):          # '아현초' → '아현초등학교'
        return n + "등학교"
    if kind == "중학교" and n.endswith("중"):
        return n + "학교"
    if kind == "고등학교" and n.endswith("고"):          # '강동고' → '강동고등학교'
        return n[:-1] + "고등학교"
    if kind == "고등학교" and n.endswith("여자"):        # '상일여자' → '상일여자고등학교'
        return n + "고등학교"
    if kind == "고등학교" and n.endswith("외국어고"):
        return n[:-1] + "고등학교"
    return n + SUFFIX[kind]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--complex", required=True)
    ap.add_argument("--from", dest="d0", required=True)
    ap.add_argument("--to", dest="d1", required=True)
    a = ap.parse_args()
    d0 = datetime.strptime(a.d0, "%Y%m%d").date()
    d1 = datetime.strptime(a.d1, "%Y%m%d").date()
    field, names, info_file = kapt_schools(a.complex)
    now = datetime.now(KST)
    res = {"complex": a.complex, "fetched_at": now.isoformat(timespec="seconds"), "source": SOURCE,
           "kapt_field": field, "kapt_file": info_file, "window": [a.d0, a.d1],
           "note": "학교는 K-apt 교육시설 칸(관리주체 자기기입)에 적힌 이름뿐. 배정 학교가 아니다. "
                   "학사일정은 학교가 나이스에 넣은 값이라 바뀔 수 있다(LOAD_DTM).",
           "schools": [], "failures": []}
    for kind, part in names:
        q = normalize(kind, part)
        try:
            s = school(q)
        except SystemExit as e:
            res["failures"].append({"kapt": part, "query": q, "error": str(e)})
            print("  !", e, file=sys.stderr)
            continue
        rows, gaps = [], []
        schedule(s["code"], d0, d1, rows, gaps)
        seen, ev = set(), []
        for r in rows:
            key = (r["AA_YMD"], r["EVENT_NM"])
            if key in seen:
                continue
            seen.add(key)
            grades = ",".join(str(i + 1) for i, c in enumerate(GRADE_COLS) if r.get(c) == "Y")
            ev.append({"date": r["AA_YMD"], "event": r["EVENT_NM"], "kind": r.get("SBTR_DD_SC_NM"),
                       "grades": grades, "load": r.get("LOAD_DTM")})
        ev.sort(key=lambda x: x["date"])
        s.update(kapt=part, query=q, events=ev, gaps=gaps)
        res["schools"].append(s)
        print(f"  {s['name']}: 행 {len(ev)}" + (f" · 다 못 받은 날 {len(gaps)}" if gaps else ""), file=sys.stderr)
    outdir = os.path.join(ROOT, "data", "school-calendar", now.strftime("%Y-%m-%d"))
    os.makedirs(outdir, exist_ok=True)
    path = os.path.join(outdir, f"{a.complex}.json")
    json.dump(res, open(path, "w"), ensure_ascii=False, indent=1)
    print(path)


if __name__ == "__main__":
    main()
