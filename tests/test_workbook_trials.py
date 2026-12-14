"""급여 원 단위·귀속·지급일·원본 위치를 따로 검사하며 라이브 API 호출은 쓰지 않는다."""
import random

import openpyxl
import pytest

from jober_payroll import review, workbook_trials as bench
from jober_payroll.context import find_period, find_unit, parse_date
from jober_payroll.llm import layout, views
from jober_payroll.pipeline import process_file, finish
from jober_payroll.schema import Status


def test_random_workbooks_and_held_model_layouts(tmp_path):
    trials = list(bench.run(tmp_path, 3991047, len(bench.STYLES)))
    assert len(trials) == len(bench.STYLES) * 3
    for trial in trials:
        assert trial["read"] == trial["exact"] == trial["target"], trial
        assert not trial["exceptions"] and not trial["wrong_confirmed"], trial
        if trial["mode"] != "rule":
            assert not trial["confirmed"] and trial["source"] in ("react", "decisions"), trial


def test_no_payment_date_can_supply_a_period():
    assert find_period([("제목", "지급일자 : 2027년 1월 5일")])[0] is None
    assert find_period([("제목", "귀속연월: 202613")])[0] is None
    assert find_period([("제목", "귀속 20261203")])[0] is None
    assert find_period([("제목", "귀속 2026/11 · 지급일 2026년 12월 10일")])[0] == "2026-11"
    assert parse_date("20260229")[0] is None


def test_context_cannot_invent_a_previous_month_or_unit(tmp_path):
    data = bench.case(random.Random(237), 0)
    path, spec = bench.workbook(tmp_path, data, 0, True)
    spec["context"] = ["귀속 2025-07", "단위: 천원", "회사명: 다른회사"]
    rows = layout.apply(spec, views.views(str(path))).records
    assert len(rows) == len(data.rows)
    assert all(not bench.mismatch(r, data) for r in rows)


def test_scaled_money_recognizes_skipped_employee_even_below_thousand(tmp_path):
    data = bench.case(random.Random(237), bench.STYLES.index("만원"))
    path, spec = bench.workbook(tmp_path, data, 0, True)
    spec["first_data_row"] += 1
    ev = layout.evaluate(spec, views.views(str(path)))
    assert ev["unread_money_rows"] and ev["confirmed"] == 0


@pytest.mark.parametrize("unit", ["단위: 천원", "단위: 백만원", "단위: USD"])
def test_conflicting_or_unsupported_unit_cannot_be_confirmed_by_generic_ack(tmp_path, unit):
    data = bench.case(random.Random(237), 0)
    path, _ = bench.workbook(tmp_path, data, 0, False)
    wb = openpyxl.load_workbook(path)
    wb.active["A2"] = "단위: 원"
    wb.active["A3"] = unit
    wb.save(path)
    res = process_file(str(path))
    finish([res])
    assert len(res.records) == len(data.rows)
    assert all(r.status == Status.REVIEW and any(review.classify(q).code == "unit_conflict" for q in r.questions)
               for r in res.records)
    assert "unit_conflict" not in review.ACKABLE
    assert find_unit([("제목", "식대는 10만원, 1천원씩 별도")]) == (1, None)


def test_formula_without_cached_value_remains_blocked(tmp_path):
    data = bench.case(random.Random(42), 0)
    path, _ = bench.workbook(tmp_path, data, 0, False)
    wb = openpyxl.load_workbook(path)
    wb.active.cell(data.first, data.cols["실지급액"]).value = "=1+1"
    wb.save(path)
    res = process_file(str(path))
    finish([res])
    row = res.records[0]
    assert row.status == Status.REVIEW and row.net is None
    assert any(review.classify(q).code == "no_formula_result" for q in row.questions)
    assert "no_formula_result" not in review.ACKABLE
