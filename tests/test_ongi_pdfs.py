"""온기제과점 1년치 (data/test_ongi_20261215) — PDF가 지급표·공제표로 나뉜 달 (3·8·10·12월). 네트워크 없음, AI 끔."""
import csv
import glob
import os

import pytest

from jober_payroll.pipeline import finish, process_file
from jober_payroll.schema import Status

DIR = os.path.join(os.path.dirname(__file__), "..", "data", "test_ongi_20261215")
pytestmark = pytest.mark.skipif(not os.path.isdir(DIR), reason="온기제과점 시험 파일 없음")


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")


def answers():
    out = {}
    for r in csv.DictReader(open(os.path.join(DIR, "정답지", "직원별_정답_84건.csv"), encoding="utf-8-sig")):
        out[(r["귀속연월"], r["사번"])] = (int(r["지급총액"]), int(r["공제총액"]), int(r["실지급액"]), r["지급일"])
    return out


def v(a):
    return int(a.value) if a is not None and a.value is not None else None


@pytest.mark.parametrize("m", ["03", "08", "10", "12"])
def test_split_pay_and_deduction_tables(m):
    res = process_file(glob.glob(os.path.join(DIR, "메일첨부용", f"{m}_*"))[0])
    finish([res])
    ans = answers()
    assert len(res.records) == 7
    for r in res.records:
        want = ans[(r.period, r.employee.emp_no)]
        assert (v(r.gross), v(r.deduction_total), v(r.net), r.pay_date) == want, r.employee.emp_no


def test_same_name_kept_apart_by_emp_no():
    res = process_file(glob.glob(os.path.join(DIR, "메일첨부용", "08_*"))[0])
    finish([res])
    kim = {r.employee.emp_no: v(r.net) for r in res.records if r.employee.name == "김서윤"}
    assert kim == {"OB-03": 2786390, "OB-06": 1107390}      # 공제표는 줄 순서가 달라도 사번으로 잇는다


def test_bonus_sheet_added_with_both_sources():
    res = process_file(glob.glob(os.path.join(DIR, "메일첨부용", "12_*"))[0])
    finish([res])
    r = next(r for r in res.records if r.employee.emp_no == "OB-01")
    assert "3,942,770" in r.gross.source.raw_text and "720,000" in r.gross.source.raw_text
    nob = next(r for r in res.records if r.employee.emp_no == "OB-06")   # 시급제는 성과급 없음 → 정기분 그대로
    assert v(nob.net) == 1428470


def test_prev_month_column_not_read():
    res = process_file(glob.glob(os.path.join(DIR, "메일첨부용", "10_*"))[0])
    finish([res])
    r = next(r for r in res.records if r.employee.emp_no == "OB-01")
    assert v(r.net) == 3369960 and any("전월" in n for n in r.notes)
    assert all(r.status != Status.CONFIRMED or not r.questions for r in res.records)
