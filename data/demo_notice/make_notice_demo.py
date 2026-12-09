"""가상 4대보험 고지내역 만들기 — 고지내역 대조(docs/20 L5) 시연용.

바탕: data/raw/카페소라결_급여대장_2026-11.csv (과제 배포 가상 데이터)에서 읽은 직원별 공제액.
실제 공단 고지서가 아니다. 대조 화면에 나올 경우를 일부러 넣었다 (README 표 참고).

다시 만들기: python data/demo_notice/make_notice_demo.py
"""
import csv
import os
import sys
from decimal import Decimal as D, ROUND_FLOOR

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(ROOT, "src"))

from jober_payroll.pipeline import finish, process_file  # noqa: E402

SRC = os.path.join(ROOT, "data", "raw", "카페소라결_급여대장_2026-11.csv")
OUT = os.path.join(HERE, "가상_4대보험_고지내역_카페소라결_2026-11.csv")
ITEMS = ("국민연금", "건강보험", "장기요양보험", "고용보험")


def f10(v):
    return (D(v) / 10).to_integral_value(rounding=ROUND_FLOOR) * 10


def val(r, k):
    return next((i.amount.value for i in r.items if i.name_std == k and i.amount.value is not None), D(0))


def main():
    res = process_file(SRC)
    finish([res])
    rows = []
    for r in res.records:
        a = {k: val(r, k) for k in ITEMS}
        n = r.employee.name
        if n == "윤동우":
            continue                                   # ① 고지에 없음 (취득신고 누락 가정)
        if n == "하현빈":                              # ② 공단 보수월액 300만원 (급여 기준과 다름)
            hi = f10(D(3000000) * D("0.03595"))
            a = {"국민연금": f10(D(3000000) * D("0.0475")), "건강보험": hi,
                 "장기요양보험": f10(hi * D("0.1314")), "고용보험": f10(D(3000000) * D("0.009"))}
        if n == "박나우":                              # ③ 두루누리 80% 지원 → 연금·고용 고지 20%
            a["국민연금"] = f10(a["국민연금"] * D("0.2"))
            a["고용보험"] = f10(a["고용보험"] * D("0.2"))
        if n == "김영우":                              # ④ 끝수 10원 차이
            a["건강보험"] -= 10
        rows.append([n, r.employee.birth or ""] + [int(a[k]) for k in ITEMS])
    rows.append(["이서진", "1999-04-02", 61750, 46730, 6140, 11700])   # ⑤ 고지에만 있음 (퇴사 상실신고 지연 가정, 가상 인물)
    with open(OUT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["# 가상 고지내역 (시연용) — 카페소라결 2026-11 보험료, 금액은 근로자 부담분"])
        w.writerow(["성명", "생년월일", "국민연금(근로자)", "건강보험(근로자)", "장기요양(근로자)", "고용보험(근로자)"])
        w.writerows(rows)
    print("wrote", OUT, len(rows), "rows")


if __name__ == "__main__":
    main()
