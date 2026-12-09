"""docs/20 검증 층 — 공제 검산(L2)·유형 신호(L4)·달력 (audit.py, rates.py).

원칙 확인: 검산은 판정(status)과 금액을 바꾸지 않는다.
"""
import os
from decimal import Decimal as D

import pytest

from jober_payroll.audit import (CHECK, INFO, NEAR, OK, audit_all, audit_insurance, audit_signals, floor10, summary)
from jober_payroll.rates import TABLE, pending, pick
from jober_payroll.schema import (Amount, Employee, IncomeType, ItemKind, LineItem, PayrollRecord, SourceRef)

RAW = os.path.join(os.path.dirname(__file__), "..", "data", "raw")


# ───────── 요율표: 시행 월별로 값이 바뀐다

@pytest.mark.parametrize("key,month,val", [
    ("np_emp", "2025-12", D("0.045")),
    ("np_emp", "2026-01", D("0.0475")),
    ("np_emp", "2027-01", D("0.05")),
    ("np_base_max", "2026-06", D(6370000)),
    ("np_base_max", "2026-07", D(6590000)),
    ("hi_emp", "2027-03", D("0.03595")),
    ("lt_ratio", "2026-11", D("0.1314")),
    ("lt_ratio", "2027-01", D("0.1390")),
    ("ei_emp", "2027-01", D("0.009")),     # 2027 1.0%는 미확정이라 꺼져 있음 → 0.9% 유지
    ("min_wage", "2027-01", D(10700)),
])
def test_rate_pick(key, month, val):
    assert pick(key, month).value == val


def test_lt_ratio_before_rounding_change_is_unrounded():
    r = pick("lt_ratio", "2026-10")
    assert r.value != D("0.1314") and abs(r.value - D("0.1314")) < D("0.0001")


def test_unconfirmed_rate_is_pending_not_picked():
    assert [p.value for p in pending("ei_emp", "2027-02")] == [D("0.010")]
    assert pending("ei_emp", "2026-12") == []


def test_every_rate_has_source_and_confidence():
    for r in TABLE:
        assert r.source and r.confidence in ("공식", "공식-보도", "2차", "미확정")
        assert r.enabled or r.confidence == "미확정"


def test_floor10():
    assert floor10(D("13683.99")) == 13680 and floor10(D(26070)) == 26070


# ───────── 손으로 만든 한 사람

def _rec(period="2026-11", pay=None, ded=None, hours=None, income=IncomeType.WAGE, birth=None, pay_date=None):
    src = SourceRef(file="t.xlsx", sheet="s", cell="A1")
    items = [LineItem(ItemKind.PAY, k, k, Amount(D(v), src)) for k, v in (pay or {}).items()]
    items += [LineItem(ItemKind.DEDUCTION, k, k, Amount(D(v), src)) for k, v in (ded or {}).items()]
    gross = sum((D(v) for v in (pay or {}).values()), D(0))
    r = PayrollRecord(record_id="t", file="t.xlsx", layout="가로표", workplace="테스트", workplace_source="A1",
                      period=period, period_source="A1", pay_date=pay_date or f"{period}-25", pay_date_source="A1",
                      employee=Employee(name="홍길동", birth=birth), income_type=income, items=items,
                      gross=Amount(gross, src))
    if hours is not None:
        r.attendance["근로시간"] = Amount(D(hours), src)
    return r


def _get(audits, name):
    return next(a for a in audits if a.name == name)


def test_all_match_for_2026_11():
    # 과세 2,520,000 (식대 20만 비과세) — 들꽃여울 서예혁과 같은 값
    r = _rec(pay={"기본급": 2520000, "식대": 200000},
             ded={"국민연금": 119700, "건강보험": 90590, "장기요양보험": 11900, "고용보험": 22680,
                  "소득세": 37620, "지방소득세": 3760})
    a = audit_insurance(r)
    for n in ("국민연금", "건강보험", "장기요양보험", "고용보험", "지방소득세", "연금·건보 보수월액"):
        assert _get(a, n).state == OK, (n, _get(a, n).detail)


def test_pension_and_health_point_to_different_bases():
    r = _rec(pay={"기본급": 3000000}, ded={"국민연금": 142500, "건강보험": 71900})   # 연금 300만, 건보 200만 기준
    assert _get(audit_insurance(r), "연금·건보 보수월액").state == CHECK


def test_bonus_month_is_info_not_error():
    # 보수월액 250만으로 떼는데 이번 달 상여로 380만 → 참고 (정상일 수 있음)
    r = _rec(pay={"기본급": 2500000, "상여금": 1300000}, ded={"국민연금": 118750, "건강보험": 89870, "고용보험": 22500})
    a = audit_insurance(r)
    assert _get(a, "국민연금").state == INFO and _get(a, "건강보험").state == INFO
    assert _get(a, "고용보험").state == INFO and "신고 보수 기준" in _get(a, "고용보험").detail


def test_far_off_amount_is_check():
    r = _rec(pay={"기본급": 3000000}, ded={"국민연금": 14250})   # 30만원 기준 — 10배 차이
    assert _get(audit_insurance(r), "국민연금").state == CHECK


def test_pension_cap():
    # 과세 800만 → 기준소득월액 상한 659만(2026-07~) × 4.75% = 313,025 → 313,020
    r = _rec(pay={"기본급": 8000000}, ded={"국민연금": 313020})
    assert _get(audit_insurance(r), "국민연금").state == OK


def test_long_term_care_ten_won_is_near():
    r = _rec(pay={"기본급": 2520000}, ded={"건강보험": 90590, "장기요양보험": 11890})
    assert _get(audit_insurance(r), "장기요양보험").state == NEAR


def test_long_term_care_without_health_is_check():
    r = _rec(pay={"기본급": 2520000}, ded={"장기요양보험": 11900})
    assert _get(audit_insurance(r), "장기요양보험").state == CHECK


def test_local_tax_mismatch():
    r = _rec(pay={"기본급": 2520000}, ded={"소득세": 37620, "지방소득세": 3700})
    assert _get(audit_insurance(r), "지방소득세").state == CHECK


def test_2027_employment_rate_change_is_flagged_as_pending():
    r = _rec(period="2027-01", pay={"기본급": 2000000}, ded={"고용보험": 18000})
    a = [x for x in audit_insurance(r) if x.name == "고용보험"]
    assert a[0].state == OK and any("확정 전" in x.detail for x in a)


def test_short_hours_without_insurance_is_info():
    r = _rec(pay={"기본급": 557280}, ded={"국민연금": 0, "건강보험": 0}, hours=54)
    assert _get(audit_signals(r), "연금·건보 없음").state == INFO


def test_full_hours_without_pension_health_but_employment_is_check():
    r = _rec(pay={"기본급": 1310640}, ded={"국민연금": 0, "건강보험": 0, "고용보험": 11790}, hours=107)
    assert _get(audit_signals(r), "고용보험만 공제").state == CHECK


def test_no_pension_over_60_is_info():
    r = _rec(pay={"기본급": 2500000}, ded={"국민연금": 0, "건강보험": 89870}, birth="1960-03-01")
    assert _get(audit_signals(r), "국민연금 없음").state == INFO


def test_business_income_is_not_audited():
    r = _rec(pay={"강사료": 1000000}, ded={"소득세": 30000, "지방소득세": 3000}, income=IncomeType.BUSINESS)
    assert audit_insurance(r) == []
    sig = audit_signals(r)
    assert [a.state for a in sig] == [INFO] and "3.3%" in sig[0].name   # 근로자성 안내만 (판단하지 않음)


def test_audit_does_not_change_status_or_amounts():
    r = _rec(pay={"기본급": 3000000}, ded={"국민연금": 14250})
    before = (r.status, [i.amount.value for i in r.items])
    audit_all([r])
    assert (r.status, [i.amount.value for i in r.items]) == before


# ───────── 배포 시험 데이터 15개: 회귀 기준

@pytest.fixture(scope="module")
def raw_records():
    from jober_payroll.pipeline import process_folder
    return [r for res in process_folder(RAW) for r in res.records]


def test_raw15_summary(raw_records):
    s = summary(raw_records)
    assert s.get(CHECK, 0) == 0                      # 공제검산 층에서 설명 안 되는 것 없음 (2026-12-10 기준)
    assert s[OK] >= 400 and s.get(NEAR, 0) <= 5


def test_raw15_signal_checks_are_known(raw_records):
    checks = sorted((r.employee.name, a.name) for r in raw_records for a in r.audits if a.state == CHECK)
    # 둘 다 연금·건보 없이 고용보험만 공제 — 석상경은 이달 107시간이라 단시간 제외로도 설명 안 됨
    assert checks == [("석상경", "고용보험만 공제"), ("전영민", "고용보험만 공제")]


def test_raw15_multi_month_explains_bonus(raw_records):
    r = next(r for r in raw_records if r.employee.name == "우준경" and r.period == "2026-10")
    pen = next(a for a in r.audits if a.name == "국민연금")
    assert pen.state == INFO and "여러 달 비교로 확인됨" in pen.detail


# ───────── L3 최저임금 · 사업장 규모

from jober_payroll.audit import audit_min_wage, audit_workplace  # noqa: E402


def _hourly(rate, period="2026-11"):
    r = _rec(period=period, pay={"기본급": 1000000})
    r.attendance["시급"] = Amount(D(rate), SourceRef(file="t.xlsx", cell="B1"))
    return r


def test_min_wage_hourly():
    assert audit_min_wage(_hourly(10320))[0].state == OK
    assert audit_min_wage(_hourly(9300))[0].state == INFO          # 90% 이상 → 수습 감액 가능
    assert audit_min_wage(_hourly(9000))[0].state == CHECK
    assert audit_min_wage(_hourly(10500, "2027-01"))[0].state == INFO    # 2027 최저임금 10,700원의 90% 이상
    assert audit_min_wage(_hourly(9500, "2027-01"))[0].state == CHECK


def test_min_wage_monthly_209h():
    assert audit_min_wage(_rec(pay={"기본급": 2000000, "식대": 200000}))[0].state == OK
    assert audit_min_wage(_rec(pay={"기본급": 2000000}))[0].state == INFO      # 2,156,880 미만, 80% 이상
    assert audit_min_wage(_rec(pay={"기본급": 600000})) == []                   # 단시간으로 보고 판단 안 함


def test_workplace_size_and_unpaid_premium():
    recs = []
    for i in range(5):
        r = _rec(pay={"기본급": 2500000})
        r.employee = Employee(name=f"직원{i}")
        recs.append(r)
    recs[0].notes.append("연장근로수당: 가산율 없이(1.0) 재현됨 — 상시 5인 미만 사업장이면 가산 의무 없음")
    audit_workplace(recs)
    assert any(a.name == "상시근로자 5인 기준" and "5명" in a.detail for a in recs[1].audits)
    assert any(a.name == "가산수당" and a.state == CHECK for a in recs[0].audits)


# ───────── 사업장 정보 (회사가 입력) — 5인 기준·대표자·두루누리

def _five(n=3):
    recs = []
    for i in range(n):
        r = _rec(pay={"기본급": 2000000}, ded={"국민연금": 95000, "고용보험": 18000})
        r.employee = Employee(name=f"직원{i}")
        recs.append(r)
    return recs


def test_profile_headcount_overrides_file_count():
    recs = _five(3)
    recs[0].notes.append("연장근로수당: 가산율 없이(1.0) 재현됨")
    audit_workplace(recs, {"테스트": {"headcount": 7}})
    a = next(a for a in recs[1].audits if a.name == "상시근로자 5인 기준")
    assert "회사가 입력한 상시근로자 7명" in a.detail
    assert any(a.name == "가산수당" and a.state == CHECK for a in recs[0].audits)


def test_profile_form_and_durunuri():
    recs = _five(2)
    audit_workplace(recs, {"테스트": {"form": "개인", "durunuri": True}})
    assert any(a.name == "개인사업자 대표" for a in recs[0].audits)
    assert all(any(a.name == "두루누리" for a in r.audits) for r in recs)   # 과세 200만 < 270만


def test_no_profile_no_owner_or_durunuri_notes():
    recs = _five(2)
    audit_workplace(recs, None)
    assert not any(a.name in ("개인사업자 대표", "두루누리") for r in recs for a in r.audits)


def test_odd_months_do_not_crash():
    for m in ("미상", "2024-05", None):
        r = _rec(period="2026-11", pay={"기본급": 2000000}, ded={"국민연금": 95000, "건강보험": 71900, "장기요양보험": 9440})
        r.period = m
        audit_all([r])          # 요율표 밖 달·형식이 아닌 귀속월 → 조용히 건너뜀
        assert not any(a.layer in ("공제검산", "법정하한") for a in r.audits)   # 요율표가 없으면 검산하지 않음
