"""번호식 헤더, 불규칙한 소계 간격, 숨긴 행, 같은 통합문서의 공단 고지 대조표."""
import random

import openpyxl
import pytest

from jober_payroll import numbered, numbered_trials as trials, pipeline, review
from jober_payroll.grid import source_grids


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")


def test_visible_workers_amount_origins_and_exact_error_count(tmp_path):
    runs = list(trials.run(tmp_path, 543283, 7))
    assert len(runs) == 7 * len(trials.CASES)
    for run in runs:
        assert not run["exceptions"] and not run["errors"] and not run["confirmed"], run
        assert run["read"] == run["exact"] == run["target"], run


@pytest.mark.parametrize("i", range(4))
def test_original_window_only_current_worker_and_correct_total_row(tmp_path, i):
    path = tmp_path / "블록.xlsx"
    _, truth, positions, bad = trials.make(path, random.Random(554 + i), i, "지급총액 오류")
    res = pipeline.process_file(str(path))
    grid = source_grids(str(path))[0]
    for r in res.records:
        win = review.original_window(str(path), r, res.tables)
        assert r.employee.emp_no in [cell["v"] for row in win["rows"] for cell in row["cells"]]
        assert "900101-2" not in str(win) and "0000-****-0000" not in str(win)
        assert not any(row["r"] in truth and row["r"] != r.row_source.row for row in win["rows"])
    rec = next(r for r in res.records if r.row_source.row == bad)
    assert any(f"{grid.nrows}행)과 직원 금액 합이 다름" in q for q in rec.questions)


def test_grand_total_only_contains_staff_after_subtotal(tmp_path):
    path = tmp_path / "전사합계.xlsx"
    _, truth, positions, _ = trials.make(path, random.Random(99), 0, "중간 소계")
    book = openpyxl.load_workbook(path)
    ws = book.active
    for k in trials.TOTALS:
        ws.cell(ws.max_row, positions[k][1]).value = sum(r[k] for r in list(truth.values())[len(truth)//2:])
    book.save(path)
    res = pipeline.process_file(str(path))
    assert len(res.records) == len(truth)
    assert all(any(f"{ws.max_row}행)과 직원 금액 합이 다름" in q for q in r.questions) for r in res.records)


@pytest.mark.parametrize("defect", ["금액 추가", "숨긴 줄", "불규칙 번호", "다음 직원 누락", "수식 미계산", "중복 사번", "열 방향 오류"])
def test_do_not_guess_when_pattern_breaks(tmp_path, defect):
    path = tmp_path / "변형.xlsx"
    data, truth, positions, _ = trials.make(path, random.Random(78), 0, "중간 소계")
    book = openpyxl.load_workbook(path)
    ws = book.active
    first, second = list(truth)[:2]
    if defect == "숨긴 줄":
        ws.row_dimensions[first + 1].hidden = True
    elif defect == "불규칙 번호":
        ws.cell(data.first, positions["성명"][1]).value = "① 성명\n③ 주민앞자리"
    elif defect == "금액 추가":
        ws.cell(first, positions["국민연금"][1]).value = "123 / 123 / 555"
    elif defect == "중복 사번":
        ws.cell(second, positions["사번"][1]).value = truth[first]["사번"]
    elif defect == "다음 직원 누락":
        ws.cell(second, positions["사번"][1]).value = ""
    elif defect == "수식 미계산":
        ws.cell(first, positions["지급총액"][1]).value = "=1000+2000"
    elif defect == "열 방향 오류":
        ws.cell(data.first, positions["소득세"][1]).value = "① 식대\n② 지방소득세"
    book.save(path)
    grid = source_grids(str(path))[0]
    assert numbered.proposal(grid, "grid:" + grid.sheet) is None
    assert not any(r.layout == numbered.LABEL for r in pipeline.process_file(str(path)).records)
