"""발표용 합성 원본 5종. 달마다 한 종류만 넣어 파일 범위가 겹치지 않게 한다."""
from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path
import sys
import tempfile

from openpyxl import load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src")]
from scripts import bench_complex as C
from scripts.bench_complex_live import aliases

CASES = (
    ("01_연속명세서", "slips", 171101, 13, "normal"),
    ("02_다단표_동명이인", "pages", 171101, 1, "normal"),
    ("03_쪽마다_열이동", "shift", 171101, 0, "normal"),
    ("04_정산대기", "pages", 171101, 2, "orphan"),
    ("05_AI선택_비표준제목", "pages", 179711, 0, "normal"),
)


def present(sample, dest):
    book = load_workbook(sample.path)
    ws = book.active
    ws.sheet_view.showGridLines = False
    ws.sheet_view.zoomScale = 85
    ws.freeze_panes = "A3"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A3
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1
    ws.print_options.horizontalCentered = True
    ws.oddFooter.left.text = "자버 급여 시연   /   합성 자료"
    ws.oddFooter.right.text = "&P / &N"
    starts = {pos["성명"][0] for pos in sample.refs}
    places = {pos: label for refs in sample.refs for label, pos in refs.items()}
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ws.max_column)
    widths = {}
    for row in ws.iter_rows():
        is_header = any(c.value in ("성명", "지급항목") for c in row)
        for c in row:
            if c.value is None:
                continue
            label = places.get((c.row, c.column))
            money = label and label not in ("성명", "생년월일")
            color, ink, bold = "F3F6FC", "233658", False
            if c.row == 1:
                color, ink, bold = "182A4A", "FFFFFF", True
            elif sample.fault == "orphan" and c.row == ws.max_row:
                color, ink, bold = "FFF0D6", "834B05", True
            elif is_header and not label:
                color, ink, bold = "344F8C", "FFFFFF", True
            elif label == "실지급액":
                color, ink, bold = "DCEFE8", "10543F", True
            elif label in ("지급총액", "공제총액"):
                color, ink, bold = "DFE9FF", "143B7C", True
            elif label == "성명":
                color, ink, bold = "E7E5FF", "373074", True
            elif not label:
                color, ink, bold = "E2E8F5", "243D6A", True
            if c.row > 1:
                width = len(str(c.value).encode("euc_kr", errors="replace")) + 5 if not label else 18
                widths[c.column] = max(widths.get(c.column, 0), width, 17)
            c.fill = PatternFill("solid", fgColor=color)
            c.font = Font(name="맑은 고딕", color=ink, size=15 if c.row == 1 else 10, bold=bold)
            c.alignment = Alignment(vertical="center", horizontal="right" if money else "left", indent=1)
            if money and isinstance(c.value, (int, float)):
                c.number_format = "#,##0"
        idx = row[0].row
        ws.row_dimensions[idx].height = 38 if idx == 1 else (29 if idx in starts else (23 if any(c.value is not None for c in row) else 8))
    for i in range(1, ws.max_column+1):
        ws.column_dimensions[get_column_letter(i)].width = widths.get(i, 2.5)
    with dest.open("xb") as fp:
        book.save(fp)
    book.close()
    return replace(sample, path=dest)


def build(out):
    out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as tmp:
        for name, kind, seed, index, fault in CASES:
            ai = name.startswith("05")
            sample = C.generate(tmp, seed, index, kind, fault, labels=aliases(seed, index) if ai else None)
            sample = present(sample, out / f"{name}_{sample.data.period}.xlsx")
            if not ai:
                stats = C.run(sample)
                if not stats["all_exact"] or stats["unsafe"]:
                    raise ValueError((name, stats))
            print(sample.path.name, len(sample.data.rows), "명", sample.data.pay_date, "AI 선택" if ai else "원본 대조 완료")


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("out", type=Path)
    build(cli.parse_args().out)
