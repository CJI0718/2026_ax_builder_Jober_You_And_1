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


def _all_months():
    return sorted(glob.glob(os.path.join(DIR, "메일첨부용", "*")))


def test_all_twelve_months_match_answers():
    """12개월 84건: 세 금액·지급일·귀속월이 정답과 같고, 확정된 건은 모두 정답 (이 파일들을 보고 고친 결과)."""
    ans = answers()
    seen = set()
    for f in _all_months():
        res = process_file(f)
        finish([res])
        for r in res.records:
            key = (r.period, r.employee.emp_no)
            assert key not in seen, key
            seen.add(key)
            assert (v(r.gross), v(r.deduction_total), v(r.net), r.pay_date) == ans[key], (os.path.basename(f), key)
    assert seen == set(ans)


def test_year_end_settlement_sheet_is_not_pay():
    res = process_file(glob.glob(os.path.join(DIR, "메일첨부용", "02_*"))[0])
    finish([res])
    assert {r.period for r in res.records} == {"2026-02"}
    assert any("연말정산 근거 표" in s for s in res.skipped)


def test_csv_period_from_column_not_filename():
    res = process_file(glob.glob(os.path.join(DIR, "메일첨부용", "05_*"))[0])
    finish([res])
    r = res.records[0]
    assert r.period == "2026-05" and "귀속연월" in r.period_source and r.pay_date == "2026-06-10"


def test_scanned_split_tables_are_held():
    res = process_file(glob.glob(os.path.join(DIR, "메일첨부용", "06_*"))[0])
    finish([res])
    assert len(res.records) == 7
    assert all(r.status != Status.CONFIRMED for r in res.records)      # OCR은 사람이 원본과 대조


def _held_by(res, code):
    from jober_payroll.review import classify
    return [r for r in res.records if r.questions and all(classify(q).code == code for q in r.questions)]


def test_send_anyway_closes_only_calc_basis_holds(tmp_path):
    """'그냥 보내기'(2026-12-15): 계산방법(시간)만 빠진 보류는 사장님 결정으로 닫고, 금액은 그대로·메모는 남긴다."""
    from jober_payroll.review import WAIVED_BY, WAIVED_NOTE, Store
    f = glob.glob(os.path.join(DIR, "메일첨부용", "03_*"))[0]
    store = Store(str(tmp_path / "review"))
    res = process_file(f, store)
    finish([res], store)
    held = _held_by(res, "hours")
    assert held                                              # 연장수당 시간 근거만 없는 직원
    before = {r.employee.emp_no: (v(r.gross), v(r.deduction_total), v(r.net)) for r in held}
    for r in held:
        store.add_action("ack", {"rid": r.record_id},
                         {"code": "hours"}, "사장님", "그냥 보내기", {})
    res = process_file(f, store)
    finish([res], store)
    after = {r.employee.emp_no: r for r in res.records}
    for sid, money in before.items():
        r = after[sid]
        assert r.status == Status.CONFIRMED and r.confirmed_by == WAIVED_BY
        assert (v(r.gross), v(r.deduction_total), v(r.net)) == money and WAIVED_NOTE in r.notes


def test_money_holds_are_not_waivable():
    from jober_payroll.review import WAIVABLE, classify
    for q in ["지급총액 − 공제총액이 실지급액과 다름", "지급 항목합과 지급총액이 다름", "스캔본(OCR)으로 읽은 금액 — 원본 이미지와 대조 확인 필요"]:
        assert classify(q).code not in WAIVABLE
