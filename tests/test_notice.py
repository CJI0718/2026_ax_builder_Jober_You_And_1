"""docs/20 L5 — 공단 고지내역 대조 (notice.py). 시연용 가상 고지내역(data/demo_notice)으로 경우별 확인."""
import glob
import os
from decimal import Decimal as D

import pytest

from jober_payroll.audit import CHECK, INFO, NEAR, OK
from jober_payroll.notice import read_notice, reconcile
from jober_payroll.pipeline import finish, process_file

ROOT = os.path.join(os.path.dirname(__file__), "..")
SRC = os.path.join(ROOT, "data", "raw", "카페소라결_급여대장_2026-11.csv")


@pytest.fixture(scope="module")
def recs():
    res = process_file(SRC)
    finish([res])
    return res.records


@pytest.fixture(scope="module")
def lines(recs):
    path = glob.glob(os.path.join(ROOT, "data", "demo_notice", "*.csv"))[0]
    rows, notes = read_notice(path)
    assert len(rows) == 5 and notes == []
    return reconcile(recs, rows, "2026-11")


def _l(lines, name, item):
    return next(l for l in lines if l.name == name and l.item == item)


def test_durunuri_full_deduction_is_check(lines):
    for k in ("국민연금", "고용보험"):
        l = _l(lines, "박나우", k)
        assert l.state == CHECK and "두루누리" in l.why
    assert _l(lines, "박나우", "건강보험").state == OK


def test_base_difference(lines):
    l = _l(lines, "하현빈", "국민연금")
    assert l.state == CHECK and "3,000,000" in l.why
    assert _l(lines, "하현빈", "장기요양보험").state == INFO     # 건강보험 차이를 따라 움직임


def test_rounding_is_near(lines):
    assert _l(lines, "김영우", "건강보험").state == NEAR


def test_missing_on_either_side(lines):
    assert _l(lines, "윤동우", "전체").state == CHECK            # 명세서엔 공제, 고지엔 없음
    assert _l(lines, "이서진", "전체").state == CHECK            # 고지엔 있음, 급여대장엔 없음
    assert _l(lines, "민하석", "전체").state == OK               # 둘 다 0원


def test_audits_attached_to_records(recs, lines):
    r = next(r for r in recs if r.employee.name == "박나우")
    assert any(a.layer == "고지대조" and a.state == CHECK for a in r.audits)


def test_total_columns_are_halved(tmp_path, recs):
    p = tmp_path / "n.csv"
    p.write_text("성명,국민연금 합계,건강보험 합계,고용보험 합계\n김영우,104400,79000,20000\n", encoding="utf-8")
    rows, notes = read_notice(str(p))
    assert rows[0].amounts["국민연금"] == D(52200) and rows[0].amounts["건강보험"] == D(39500)
    assert rows[0].amounts["고용보험"] is None and any("고용보험은 비교하지 않아요" in n for n in notes)


def test_same_name_without_birth_is_not_matched(tmp_path, recs):
    p = tmp_path / "n.csv"
    p.write_text("성명,생년월일,국민연금\n김영우,1990-01-01,52200\n김영우,1991-01-01,52200\n", encoding="utf-8")
    rows, _ = read_notice(str(p))
    out = reconcile([r for r in recs if r.employee.name == "김영우"], rows, "2026-11")
    assert any(l.name == "김영우" and l.state == CHECK and "고지내역에 이 직원이 없음" in l.why for l in out)


def test_header_not_found(tmp_path):
    p = tmp_path / "n.csv"
    p.write_text("a,b\n1,2\n", encoding="utf-8")
    rows, notes = read_notice(str(p))
    assert rows == [] and notes


def test_base_column_is_used_in_message(tmp_path, recs):
    p = tmp_path / "n.csv"
    p.write_text("성명,보수월액,국민연금\n하현빈,3000000,142500\n", encoding="utf-8")
    rows, _ = read_notice(str(p))
    assert rows[0].base == D(3000000)
    out = reconcile([r for r in recs if r.employee.name == "하현빈"], rows, "2026-11")
    assert "공단 신고 보수월액 3,000,000원(고지내역)" in out[0].why
