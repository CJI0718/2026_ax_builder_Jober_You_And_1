"""폴더 안 급여대장 파일의 구조를 훑어 출력한다 (시트·크기·병합·수식·앞부분 값).

사용: python -m jober_payroll.survey data/raw
"""
from __future__ import annotations

import io
import os
import sys


def _short(v, n=18):
    return str(v).replace("\n", "\\n")[:n]


def survey_xlsx(path, max_rows=40):
    import openpyxl
    wbf = openpyxl.load_workbook(path, data_only=False)
    wbv = openpyxl.load_workbook(path, data_only=True)
    for ws in wbf.worksheets:
        wv = wbv[ws.title]
        nform = sum(1 for r in ws.iter_rows() for c in r
                    if isinstance(c.value, str) and c.value.startswith("="))
        print(f"--- sheet '{ws.title}' dims={ws.dimensions} "
              f"merged={len(ws.merged_cells.ranges)} formulas={nform}")
        for r in wv.iter_rows(min_row=1, max_row=min(wv.max_row, max_rows)):
            vals = [(c.coordinate, c.value) for c in r if c.value is not None]
            if vals:
                print("  " + " | ".join(f"{k}:{_short(v)}" for k, v in vals))


def read_csv_text(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise ValueError(f"인코딩 판별 실패: {path}")


def survey_pdf(path):
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        for i, pg in enumerate(pdf.pages):
            print(f"--- page {i + 1} size={pg.width}x{pg.height}")
            print((pg.extract_text() or "")[:3000])


def main(root):
    for dp, _, fs in os.walk(root):
        for f in sorted(fs):
            p = os.path.join(dp, f)
            print("\n" + "=" * 80 + f"\n## {f}")
            ext = f.lower().rsplit(".", 1)[-1]
            if ext == "xlsx":
                survey_xlsx(p)
            elif ext == "csv":
                text, enc = read_csv_text(p)
                print(f"encoding={enc}\n{text[:2500]}")
            elif ext == "pdf":
                survey_pdf(p)


if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    main(sys.argv[1] if len(sys.argv) > 1 else "data/raw")
