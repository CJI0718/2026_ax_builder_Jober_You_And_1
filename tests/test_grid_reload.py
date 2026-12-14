"""엑셀의 서식 범위와 원본 재사용. 거대한 빈 사각형을 만들거나 이전 파일을 대조하지 않는다."""
import os
from pathlib import Path

import openpyxl
import pytest

from jober_payroll import grid, pipeline, review
from jober_payroll.llm import views


DEMO = sorted((Path(__file__).resolve().parents[1] / "data" / "demo").glob("*.csv"))


def test_distant_format_only_cell_and_uncached_formula(tmp_path, monkeypatch):
    f = tmp_path / "서식만 남은 파일.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["B2"] = "가상 회사"
    ws["D4"] = 2750000
    ws["E4"] = "=D4"
    ws["XFD1048576"].number_format = "#,##0"
    wb.save(f)
    wb.close()
    # 회귀 시에도 실제 크기의 빈 칸을 생성하지 않고 검사에 실패한다.
    def no_rectangle(*args, **kwargs):
        pytest.fail("서식 영역의 모든 빈 칸을 만들지 않아야 함")
    monkeypatch.setattr(openpyxl.worksheet.worksheet.Worksheet, "iter_rows", no_rectangle)
    g, = grid.load_xlsx(str(f))
    assert (g.nrows, g.ncols) == (4, 5)
    assert g.cell(4, 4).ref.cell == "D4" and g.get(4, 4) == 2750000
    assert "=D4" in g.uncached[4, 5] and g.get(4, 5) is None


def test_distant_value_never_silently_truncated(tmp_path):
    f = tmp_path / "멀리 있는 금액.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"], ws["K3"], ws["A300000"] = "제목", 1234567, "추가 수당 1000000"
    wb.save(f)
    wb.close()
    res = pipeline.process_file(str(f))
    assert "값이 서로 너무 멀리" in res.errors[0] and not res.records


def test_same_timestamp_same_size_replacement_updates_source_and_llm_views(tmp_path, monkeypatch):
    f = tmp_path / "교체.csv"
    old = DEMO[0].read_bytes()
    new = old.replace("하현빈".encode(), "김가람".encode())
    assert len(old) == len(new) and old != new
    f.write_bytes(old)
    stamp = f.stat()
    real = grid.load
    called = []

    def counted(path):
        called.append(path)
        return real(path)

    monkeypatch.setattr(grid, "load", counted)
    for i, name in enumerate(("하현빈", "김가람"), 1):
        if i == 2:
            f.write_bytes(new)
            os.utime(f, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        for _ in range(2):
            res = pipeline.process_file(str(f))
            rec = res.records[0]
            assert rec.employee.name == name
            window = review.original_window(str(f), rec, res.tables)
            assert any(cell["v"] == name for row in window["rows"] for cell in row["cells"])
            raw, = views.views(str(f)).values()
            assert raw.get(3, 1) == name
            rec.employee.name = "이전 검토 화면"
            assert len(called) == i


def test_empty_csv_trailer_retains_physical_coordinates(tmp_path):
    path = tmp_path / "엑셀 내보내기.csv"
    path.write_text("\n,직원,급여,,,,,\n,가온,300000,,,,,\n,,,,,,,,,\n", encoding="utf-8")
    g = grid.load_csv(str(path))
    assert (g.nrows, g.ncols) == (3, 3)
    assert g.get(3, 3) == "300000" and g.cell(3, 3).ref.short() == "3행 3열"
