"""급여와 연차를 같은 행 번호로 연결하지 않는다. 원본과 표시 좌표는 그대로 남긴다."""
from copy import deepcopy
from pathlib import Path

import openpyxl
import pytest

from jober_payroll import context, leave_table, leave_trials, pipeline
from jober_payroll.grid import source_grids
from jober_payroll.llm import layout, views
from jober_payroll.schema import Status

from test_team_ledgers import path as team_file, truth


def test_team_06_keeps_all_pay_but_no_leave_amounts():
    source = Path(__file__).resolve().parents[1] / "data" / "test_ledgers_20261214"
    if not source.exists():
        pytest.skip("팀 자료 없음")
    path = team_file("06")
    result = pipeline.process_file(path)
    pipeline.finish([result])
    expected = {name: totals for name, totals in truth()["06"].values()}
    assert {r.employee.name: (r.gross.value, r.deduction_total.value, r.net.value)
            for r in result.records} == expected
    assert any("연차 현황표" in x and "O5" in x for x in result.skipped)
    for r in result.records:
        assert context.missing_workplace(r.workplace) and r.status == Status.REVIEW
        assert any("사업장명 근거" in q for q in r.questions)
        assert not any("분류 못 한 열" in q for q in r.questions)
        assert all(i.amount.source.col < 14 for i in r.items)
    assert any("추가수당" in q for r in result.records for q in r.questions)
    assert source_grids(path)[0].get(8, 17) == 11.5


def test_left_right_and_reordered_lists(tmp_path):
    rows = list(leave_trials.run(tmp_path, 8271, 8))
    assert len(rows) == 24
    for r in rows:
        assert not r["exceptions"] and not r["errors"] and not r["wrong_confirmed"], r
        assert r["target"] == r["read"] == r["exact"]
        assert r["confirmed"] == (r["target"] if r["mode"] == "rule" else 0)


@pytest.mark.parametrize("index", range(4))
def test_bad_name_column_is_rejected_and_cache_stays_intact(tmp_path, index):
    _, path, data, spec, c = leave_trials.sample(tmp_path, 1429, index)
    raw = source_grids(str(path))[0]
    grid = views.views(str(path))
    shown = grid[spec["views"][0]]
    assert not shown.get(data.first, c) and raw.get(data.first, c)
    assert shown.separate_table and not raw.separate_table
    assert shown.get(data.first, data.cols["성명"]) == data.rows[0]["성명"]
    assert layout.apply(spec, grid).skipped
    wrong = deepcopy(spec)
    next(f for f in wrong["fields"] if f["std"] == "성명")["c"] = c
    assert layout.validate(wrong, grid)
    with pytest.raises(layout.SpecError):
        layout.apply(wrong, grid)
    assert source_grids(str(path))[0].get(data.first, c) == raw.get(data.first, c)


@pytest.mark.parametrize("trap", [
    "누락", "수식", "숨김열", "숨김행", "급여제목", "합계오류", "초과", "다른열", "일수단위아님", "빈열없음", "급여합계누락",
])
def test_uncertain_side_table_stays_in_view(tmp_path, trap):
    _, path, data, _, c = leave_trials.sample(tmp_path, 16, 1)
    book = openpyxl.load_workbook(path)
    sheet = book.active
    r = data.first
    if trap == "누락":
        sheet.cell(r, c).value = None
    if trap == "수식":
        sheet.cell(r, c + 3).value = "=SUM(1,2)"
    if trap == "숨김열":
        sheet.column_dimensions[sheet.cell(r, c + 1).column_letter].hidden = True
    if trap == "숨김행":
        sheet.row_dimensions[r].hidden = True
    if trap == "급여제목":
        sheet.cell(r - 2, c).value = "연차수당 정산 내역"
    if trap == "합계오류":
        sheet.cell(r, c + 2).value += 1
    if trap == "초과":
        sheet.cell(r, c + 1).value = 4800
        sheet.cell(r, c + 2).value = 4000
        sheet.cell(r, c + 3).value = 800
    if trap == "다른열":
        sheet.cell(r - 1, c + 4, "연차수당")
        sheet.cell(r, c + 4, 150000)
    if trap == "일수단위아님":
        sheet.cell(r - 1, c + 1).value = "총연차(원)"
    if trap == "빈열없음":
        sheet.cell(r - 1, c - 1, "정산금")
    if trap == "급여합계누락":
        sheet.cell(r - 1, data.cols["실지급액"]).value = None
    book.save(path)
    book.close()
    raw = source_grids(str(path))[0]
    assert leave_table.payroll_grid(raw) is raw
    assert not next(iter(views.views(str(path)).values())).separate_table


@pytest.mark.parametrize("label", ["중소기업", "소상공인", "경리자체엑셀"])
def test_generic_filename_is_not_company(label):
    assert context.missing_workplace(context.find_workplace([], f"06_{label}_급여대장.xlsx")[0])
    assert context.find_workplace([("A1", "사업장명: 가상카페")], f"{label}.xlsx")[0] == "가상카페"
