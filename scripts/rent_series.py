#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""한 단지의 전월세 신고를 계약월마다 센다 — 비가격 칸만 남긴다.

`rent_volume.py`는 몇 달을 묶어 비율을 낸다(표본 30 아래면 비율을 안 낸다).
이 스크립트는 달마다 **건수**만 센다 — 전체 · 전세(월세 0) · 월세 낀 계약 · 갱신(종전 보증금 기재) ·
계약 구분 '갱신' · 갱신요구권 '사용'. 보증금·월세 금액은 저장하지 않는다.

실행:
  python3 scripts/rent_series.py --complex mapo-raemian-prugio --from 202410 --to 202609
  → data/rents/series/<slug>-<from>_<to>.json
"""

import argparse
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))
import rent_volume as rv  # noqa: E402
from trade_registry import month_range  # noqa: E402
import apicache  # noqa: E402

KST = timezone(timedelta(hours=9))


def fetch_month(key, lawd, ym, from_cache=False):
    """구·계약월 하나(끝 페이지까지). 라이브면 스냅숏에도 남기고, from_cache 면 스냅숏만 읽는다."""
    if from_cache:
        return apicache.load("rent", lawd, ym)[1]
    rows = rv.fetch(key, lawd, ym)
    apicache.save_rent(lawd, ym, rows)
    return rows


def run(slug, a, b, from_cache=False):
    lawd, names = TARGET[slug]
    key = None if from_cache else rv.service_key()
    months = {}
    for ym in month_range(a, b):
        rows = [r for r in fetch_month(key, lawd, ym, from_cache) if r["apt"] in names]
        months[ym] = {
            "n": len(rows),
            "jeonse": sum(1 for r in rows if not apicache.has_monthly(r)),
            "with_monthly": sum(1 for r in rows if apicache.has_monthly(r)),
            "pre_deposit": sum(1 for r in rows if apicache.pre_deposit_filled(r)),
            "type_renew": sum(1 for r in rows if r["contract_type"] == "갱신"),
            "type_new": sum(1 for r in rows if r["contract_type"] == "신규"),
            "type_blank": sum(1 for r in rows if not r["contract_type"]),
            "rr_used": sum(1 for r in rows if r["use_rr_right"] == "사용"),
            "rr_filled": sum(1 for r in rows if r["use_rr_right"]),
            "area_le60": sum(1 for r in rows if r["area_m2"] <= 60),
        }
        assert months[ym]["jeonse"] + months[ym]["with_monthly"] == months[ym]["n"]
        if not from_cache:
            time.sleep(0.2)
    out = REPO / "data" / "rents" / "series" / f"{slug}-{a}_{b}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "slug": slug, "lawd_cd": lawd, "apt_names": sorted(names),
        "fetched_at": apicache.fetched_at(from_cache), "from_cache": from_cache,
        "source": "국토교통부 아파트 전월세 실거래가 자료(공공데이터포털 15058017, getRTMSDataSvcAptRent)",
        "note": "계약월별 건수. 보증금·월세 금액은 저장하지 않는다. with_monthly = 월세가 0보다 큰 계약(반전세 포함). "
                "pre_deposit = 종전 보증금 칸이 채워진 계약, type_renew = 계약 구분 '갱신'(채움률이 서로 달라 섞지 않는다)",
        "months": months,
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return out, months


TARGET = {
    "mapo-raemian-prugio": ("11440", {"마포래미안푸르지오1단지", "마포래미안푸르지오2단지",
                                      "마포래미안푸르지오3단지", "마포래미안푸르지오4단지"}),
    "ricents": ("11710", {"리센츠"}),
    "one-bailey": ("11650", {"래미안원베일리"}),
    "eunma": ("11680", {"은마"}),          # 11/23 추가 — 전월세 신고서 단지 이름도 매매와 같은 '은마'
    "helio-city": ("11710", {"헬리오시티"}),        # 11/23 추가 — 이름은 rent_volume.COMPLEXES 와 같다
    "godeok-gracium": ("11740", {"고덕그라시움", "고덕 그라시움"}),
}


def gu_dongs(lawd, a, b, from_cache=False):
    """구 전체 전월세 신고를 달마다 동별·단지별 건수로. 금액은 저장하지 않는다."""
    from collections import Counter
    key = None if from_cache else rv.service_key()
    months = {}
    for ym in month_range(a, b):
        rows = fetch_month(key, lawd, ym, from_cache)
        months[ym] = {"total": len(rows),
                      "by_dong": dict(Counter(r["dong"] for r in rows).most_common()),
                      "by_dong_apt": {dg: dict(Counter(r["apt"] for r in rows if r["dong"] == dg).most_common())
                                      for dg in sorted({r["dong"] for r in rows})}}
        if not from_cache:
            time.sleep(0.2)
    out = REPO / "data" / "rents" / "gu" / f"{lawd}-{a}_{b}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "lawd_cd": lawd, "fetched_at": apicache.fetched_at(from_cache), "from_cache": from_cache,
        "source": "국토교통부 아파트 전월세 실거래가 자료(공공데이터포털 15058017, getRTMSDataSvcAptRent)",
        "note": "계약월별 동·단지 건수. 금액은 저장하지 않는다", "months": months,
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return out


def blank_block(slug, a, b, from_cache=False):
    """계약 구분 칸(contractType)이 빈 계약을 달마다 — 계약 기간·면적·층·월세 여부·계약일 분포.

    12/2: 원베일리 2025년 11월 177건 중 110건이 계약 구분 빈칸 · 계약 기간 '25.12~27.11' · 월세 붙음 · 전용 59.96㎡/46.93㎡였다.
    같은 달 구 전체에서 빈칸 계약이 어느 단지에 몰렸는지도 함께 남긴다. 금액은 저장하지 않는다"""
    from collections import Counter
    lawd, names = TARGET[slug]
    key = None if from_cache else rv.service_key()
    months = {}
    for ym in month_range(a, b):
        all_rows = fetch_month(key, lawd, ym, from_cache)
        rows = [r for r in all_rows if r["apt"] in names]
        bl = [r for r in rows if not r["contract_type"]]
        gb = [r for r in all_rows if not r["contract_type"]]
        months[ym] = {
            "n": len(rows), "blank": len(bl),
            "blank_term": dict(Counter(r["contract_term"] for r in bl).most_common()),
            "blank_area": {f"{k:.2f}": v for k, v in Counter(r["area_m2"] for r in bl).most_common()},
            "blank_floor": dict(sorted(Counter(r["floor"] for r in bl if r["floor"] is not None).items())),
            "blank_with_monthly": sum(1 for r in bl if apicache.has_monthly(r)),
            "blank_pre_deposit": sum(1 for r in bl if apicache.pre_deposit_filled(r)),
            "blank_rr_used": sum(1 for r in bl if r["use_rr_right"] == "사용"),
            "blank_deal_date": dict(sorted(Counter(r["deal_date"] for r in bl).items())),
            "gu_total": len(all_rows), "gu_blank": len(gb),
            "gu_blank_by_apt": dict(Counter(r["apt"] for r in gb).most_common(10)),
        }
        if not from_cache:
            time.sleep(0.2)
    out = REPO / "data" / "rents" / "blank" / f"{slug}-{a}_{b}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "slug": slug, "lawd_cd": lawd, "apt_names": sorted(names),
        "fetched_at": apicache.fetched_at(from_cache), "from_cache": from_cache,
        "source": "국토교통부 아파트 전월세 실거래가 자료(공공데이터포털 15058017, getRTMSDataSvcAptRent)",
        "note": "계약 구분 칸이 빈 계약만 따로. 보증금·월세 금액은 저장하지 않는다(blank_with_monthly = 월세 0원 초과 건수)",
        "months": months,
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return out


def main():
    ap = argparse.ArgumentParser(description="전월세 신고 계약월별 건수")
    ap.add_argument("--complex", choices=sorted(TARGET))
    ap.add_argument("--gu", help="구 코드. 주면 동·단지별 건수만 센다")
    ap.add_argument("--from", dest="a", required=True)
    ap.add_argument("--to", dest="b", required=True)
    ap.add_argument("--from-cache", action="store_true",
                    help="data.go.kr 이 끊긴 날 — 밤에 받아 둔 스냅숏(data/.apicache)만 읽는다. 확인일은 스냅숏 조회일")
    ap.add_argument("--blank", action="store_true", help="--complex 와 함께 — 계약 구분 칸이 빈 계약만 따로 센다(data/rents/blank/)")
    a = ap.parse_args()
    if a.blank:
        print(blank_block(a.complex, a.a, a.b, a.from_cache).relative_to(REPO))
        apicache.note_cache(a.from_cache)
        return 0
    if a.gu:
        print(gu_dongs(a.gu, a.a, a.b, a.from_cache).relative_to(REPO))
        apicache.note_cache(a.from_cache)
        return 0
    out, months = run(a.complex, a.a, a.b, a.from_cache)
    print(out.relative_to(REPO))
    apicache.note_cache(a.from_cache)
    for ym, m in months.items():
        print(" ", ym, m)


if __name__ == "__main__":
    sys.exit(main())
