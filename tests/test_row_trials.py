"""통합 대장의 직원행 근거를 모델이 생략해도 원본과 대조한다."""
from copy import deepcopy
import datetime as dt
import random

import openpyxl
from openpyxl.utils import get_column_letter
import pytest

from jober_payroll import headers as H, pipeline, review, row_trials, workbook_trials
from jober_payroll.context import _row_value
from jober_payroll.llm import layout, views
from jober_payroll.schema import Status
from jober_payroll.verify import verify_all


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")


def test_mixed_rows_in_each_path(tmp_path):
    results = list(row_trials.run(tmp_path, 993301, 2))
    assert len(results) == 2 * 3 * len(row_trials.CASES)
    for row in results:
        assert row["read"] == row["target"] and not row["exceptions"] and not row["wrong_confirmed"], row
        if row["scenario"] in row_trials.CLEAR:
            assert row["exact"] == row["target"], row
        else:
            assert row["blocked"] == row["target"] and row["confirmed"] == 0, row
        if row["mode"] != "rule":
            assert row["confirmed"] == 0, row


@pytest.mark.parametrize("raw,expected", [
    (202611.0, "2026-11"), ("2026년 2월", "2026-02"), ("2026/9", "2026-09"), (dt.date(2026, 10, 1), "2026-10"),
    ("202600", None), ("2026-14", None), ("20261101", None), ("2026년 10월부터 12월까지", None),
])
def test_period_values_must_be_explicit(raw, expected):
    assert _row_value("귀속기간", raw) == expected


@pytest.mark.parametrize("coded", [True, False])
@pytest.mark.parametrize("action", ["공란", "숨김", "수식", "직원한명"])
def test_weak_evidence_does_not_leak_across_rows_and_keeps_original_cell(tmp_path, coded, action):
    path = tmp_path / "가상카페 급여대장.xlsx"
    data = workbook_trials.case(random.Random(142), 0)
    spec, _ = row_trials.make(path, data, "영문", coded, 901)
    wb = openpyxl.load_workbook(path)
    ws = wb.active
    col = next(c.column for c in ws[data.first - 1] if c.value == "Pay Date")
    cell = ws.cell(data.first, col)
    coord = cell.coordinate
    if action == "숨김":
        ws.column_dimensions[get_column_letter(col)].hidden = True
    elif action == "수식":
        cell.value = "=DATE(2026,11,25)"
    elif action == "공란":
        cell.value = None
    else:
        cell.value = "2026-02-30"
    wb.save(path)
    wb.close()
    if coded:
        copied = deepcopy(spec)
        result = layout.apply(spec, views.views(str(path)))
        assert spec == copied
    else:
        result = pipeline.extract_file(str(path))
    verify_all(result.records)
    first, *others = result.records
    assert first.pay_date is None and coord in first.pay_date_source
    assert first.status == Status.REVIEW and any(review.classify(q).code == "pay_date" for q in first.questions)
    assert all((rec.pay_date is None) == (action == "숨김") for rec in others)
    win = review.original_window(str(path), first, result.tables)
    paid, = first.context_refs["지급일"]
    assert paid.cell == coord and win["positions"][paid] == f"cell-{data.first}-{col}"


def test_context_column_cannot_be_repurposed_as_money(tmp_path):
    path = tmp_path / "통합.xlsx"
    data = workbook_trials.case(random.Random(54), 1)
    spec, _ = row_trials.make(path, data, "영문", True, 4)
    vs = views.views(str(path))
    grid = next(iter(vs.values()))
    c = next(i for i, raw in grid.row_values(data.first - 1) if raw == "Pay Period")
    fake = dict(dr=0, c=c, role="ded", label="기타", std=None)
    with pytest.raises(layout.SpecError, match="귀속월"):
        layout.apply({**spec, "fields": [*spec["fields"], fake]}, vs)
    fake["role"] = "info"
    assert layout.apply({**spec, "fields": [*spec["fields"], fake]}, vs).records[0].period
    fake["_from_header"] = True
    assert layout.validate({**spec, "fields": [*spec["fields"], fake]}, vs)


def test_context_refers_to_real_payroll_not_a_previous_or_planned_date():
    assert H.lookup("지급일(예정)")[0] == H.INFO
    assert H.lookup("귀속월(전월)")[0] == H.INFO
    assert H.lookup("지급일(YYYY-MM-DD)") == (H.CTX, "지급일")
    assert _row_value("지급일", "2026-02-30") is None
    assert _row_value("지급일", "2026-11-15 또는 2026-11-16") is None
    assert _row_value("지급일", "20261125") == "2026-11-25"
