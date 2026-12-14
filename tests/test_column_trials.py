"""전치형 대장의 항목명 위치가 달라도 원본에서 같은 직원의 열 하나만 읽는다."""
import random

import openpyxl
import pytest

from jober_payroll import column_trials as trials
from jober_payroll import pipeline, review
from jober_payroll.schema import Status
from jober_payroll.workbook_trials import case


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")


@pytest.mark.parametrize("side", trials.SIDES)
@pytest.mark.parametrize("trap", trials.TRAPS)
def test_staff_column_order_and_control_totals(tmp_path, side, trap):
    data = case(random.Random(2766), 1)
    for offset in (2, 3):
        r = trials.check(tmp_path / "대장.xlsx", data, side, trap, offset)
        assert r["target"] == r["read"] == r["exact"] == r["matched_view"] > 0
        assert r["wrong_confirmed"] == r["unexpected"] == r["errors"] == 0
        if trap in ("숨긴 직원", "실지급 불일치"):
            assert r["confirmed"] == len(data.rows) - 1
        elif trap in ("임시본", "성명 없음", "합계 오류"):
            assert not r["confirmed"]
        else:
            assert r["confirmed"] == len(data.rows)


@pytest.mark.parametrize("change", ["수식", "비교 열과 같은 이름", "식별 열 없음"])
def test_staff_before_label_needs_independent_evidence(tmp_path, change):
    path = tmp_path / "시험용.xlsx"
    data = case(random.Random(688), 0)
    expected, rows, label = trials.workbook(path, data, "오른쪽", "없음", 3)
    wb = openpyxl.load_workbook(path)
    ws = wb.active
    first = min(expected)
    if change == "수식":
        ws.cell(rows["실지급액"], first).value = "=1+2"
    elif change == "비교 열과 같은 이름":
        ws.cell(rows["성명"], first).value = "전월"
    else:
        for c in [label, *expected]:
            ws.cell(rows["생년월일"], c).value = None
    wb.save(path)
    wb.close()
    res = pipeline.process_file(str(path))
    pipeline.finish([res])
    assert not res.errors and len(res.records) == len(expected)
    rec = next(rec for rec in res.records if rec.row_source.col == first)
    assert rec.status == Status.REVIEW and rec.questions
    if change == "식별 열 없음":
        assert all(r.status == Status.REVIEW for r in res.records)
    if change == "수식":
        assert any("수식" in q for q in rec.questions)
    view = review.original_window(str(path), rec, res.tables)
    texts = {cell["v"] for row in view["rows"] for cell in row["cells"]}
    assert "지급총액" in texts and expected[first + 1]["성명"] not in texts
