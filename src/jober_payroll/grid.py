"""파일 → Grid (시트 하나 = 셀 격자). 모든 셀은 원본 위치를 가진다.

- xlsx: 수식은 캐시값(data_only)을 읽는다. 병합 셀은 채우지 않는다(금액 중복 방지).
- csv: UTF-8(BOM) → CP949 순서로 디코딩.
- pdf: 단어 좌표로 줄을 묶고, 숫자가 많은 줄의 단어 위치로 열 경계를 잡는다.
  여러 줄로 쪼개진 헤더는 열마다 위→아래로 이어 붙여 한 줄로 만든다.
"""
from __future__ import annotations

import csv
import io
import os
import re
from dataclasses import dataclass, field

from .schema import SourceRef


@dataclass
class Cell:
    value: object
    ref: SourceRef


@dataclass
class Grid:
    file: str
    sheet: str
    cells: dict = field(default_factory=dict)   # (r, c) → Cell, 1부터 시작
    nrows: int = 0
    ncols: int = 0
    kind: str = "xlsx"
    transposed: bool = False

    def get(self, r, c):
        cell = self.cells.get((r, c))
        return None if cell is None else cell.value

    def cell(self, r, c):
        return self.cells.get((r, c))

    def row_values(self, r):
        return [(c, self.cells[(r, c)].value) for c in range(1, self.ncols + 1)
                if (r, c) in self.cells and _nonempty(self.cells[(r, c)].value)]

    def texts(self):
        """격자 안 모든 문자열 (맥락 추출용)."""
        out = []
        for r in range(1, self.nrows + 1):
            for c, v in self.row_values(r):
                if isinstance(v, str):
                    out.append(v)
        return out

    def transpose(self) -> "Grid":
        g = Grid(self.file, self.sheet, kind=self.kind, transposed=True,
                 nrows=self.ncols, ncols=self.nrows)
        for (r, c), cell in self.cells.items():
            g.cells[(c, r)] = cell
        return g


def _nonempty(v):
    return v is not None and not (isinstance(v, str) and v.strip() == "")


def load(path: str) -> list[Grid]:
    ext = path.lower().rsplit(".", 1)[-1]
    if ext in ("xlsx", "xlsm"):
        return load_xlsx(path)
    if ext == "csv":
        return [load_csv(path)]
    if ext == "pdf":
        return load_pdf(path)
    raise ValueError(f"지원하지 않는 형식: .{ext}")


def load_xlsx(path):
    import openpyxl
    fname = os.path.basename(path)
    wb = openpyxl.load_workbook(path, data_only=True)
    grids = []
    for ws in wb.worksheets:
        g = Grid(fname, ws.title, kind="xlsx", nrows=ws.max_row, ncols=ws.max_column)
        for row in ws.iter_rows():
            for c in row:
                if _nonempty(c.value):
                    g.cells[(c.row, c.column)] = Cell(
                        c.value, SourceRef(fname, sheet=ws.title, cell=c.coordinate,
                                           row=c.row, col=c.column))
        grids.append(g)
    return grids


def read_text(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise ValueError("인코딩 판별 실패 (UTF-8·CP949 아님)")


def load_csv(path):
    fname = os.path.basename(path)
    text, enc = read_text(path)
    rows = list(csv.reader(io.StringIO(text)))
    g = Grid(fname, f"CSV({enc})", kind="csv", nrows=len(rows),
             ncols=max((len(r) for r in rows), default=0))
    for i, row in enumerate(rows, 1):
        for j, v in enumerate(row, 1):
            if _nonempty(v):
                g.cells[(i, j)] = Cell(v.strip(), SourceRef(
                    fname, sheet=None, cell=f"{i}행 {j}열", row=i, col=j, raw_text=v))
    return g


_NUMTOK = re.compile(r"^[-+]?[\d,]+(\.\d+)?$|^-$")


def load_pdf(path):
    import pdfplumber
    fname = os.path.basename(path)
    grids = []
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, 1):
            words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
            lines = _group_lines(words)
            grids.append(_pdf_grid(fname, pno, lines))
    return grids


def _group_lines(words, tol=3.0):
    lines = []
    for w in sorted(words, key=lambda w: (round(w["top"]), w["x0"])):
        if lines and abs(lines[-1][0] - w["top"]) <= tol:
            lines[-1][1].append(w)
        else:
            lines.append([w["top"], [w]])
    return [sorted(ws, key=lambda w: w["x0"]) for _, ws in lines]


def _is_data_line(ws):
    nums = sum(1 for w in ws if _NUMTOK.match(w["text"]))
    return nums >= 5


def _pdf_grid(fname, pno, lines):
    g = Grid(fname, f"p{pno}", kind="pdf")
    data_idx = [i for i, ws in enumerate(lines) if _is_data_line(ws)]
    if not data_idx:
        for i, ws in enumerate(lines, 1):
            t = " ".join(w["text"] for w in ws)
            g.cells[(i, 1)] = Cell(t, SourceRef(fname, page=pno, row=i, col=1, raw_text=t))
        g.nrows, g.ncols = len(lines), 1
        return g

    # 열 기준: 토큰이 가장 많은 데이터 줄
    anchor = max((lines[i] for i in data_idx), key=len)
    cols = [(w["x0"], w["x1"]) for w in anchor]

    def col_of(w):
        cx = (w["x0"] + w["x1"]) / 2
        # 겹치는 열 우선, 없으면 중심 거리
        best, bd = 0, 1e9
        for k, (a, b) in enumerate(cols):
            if a - 2 <= cx <= b + 2:
                return k
            d = min(abs(cx - a), abs(cx - b))
            if d < bd:
                best, bd = k, d
        return best

    first, last = data_idx[0], data_idx[-1]
    # 헤더 줄 = 첫 데이터 줄 바로 위에서 위로, 숫자 없는 연속 줄. 맨 위 제목·메타 줄(콜론 포함)은 제외
    hdr = []
    i = first - 1
    while i >= 0 and not _is_data_line(lines[i]):
        t = " ".join(w["text"] for w in lines[i])
        if ":" in t or len(lines[i]) <= 1:
            break
        hdr.insert(0, i)
        i -= 1
    meta = list(range(0, i + 1))

    r = 0
    for li in meta:
        r += 1
        t = " ".join(w["text"] for w in lines[li])
        g.cells[(r, 1)] = Cell(t, SourceRef(fname, page=pno, row=li + 1, col=1, raw_text=t))
    # 헤더 합성
    r += 1
    parts = {k: [] for k in range(len(cols))}
    for li in hdr:
        for w in lines[li]:
            parts[col_of(w)].append(w["text"])
    for k, ps in parts.items():
        if ps:
            t = "".join(ps)
            g.cells[(r, k + 1)] = Cell(t, SourceRef(
                fname, page=pno, row=hdr[0] + 1 if hdr else r, col=k + 1, raw_text=" / ".join(ps)))
    # 데이터·합계 줄
    for li in range(first, len(lines)):
        r += 1
        ws = lines[li]
        if li <= last and (_is_data_line(ws)):
            for w in ws:
                k = col_of(w)
                key = (r, k + 1)
                if key in g.cells:  # 같은 열에 두 단어(예: 이름 띄어쓰기)
                    prev = g.cells[key]
                    g.cells[key] = Cell(f"{prev.value} {w['text']}", prev.ref)
                else:
                    g.cells[key] = Cell(w["text"], SourceRef(
                        fname, page=pno, row=li + 1, col=k + 1, raw_text=w["text"]))
        else:
            t = " ".join(w["text"] for w in ws)
            g.cells[(r, 1)] = Cell(t, SourceRef(fname, page=pno, row=li + 1, col=1, raw_text=t))
    g.nrows, g.ncols = r, len(cols)
    return g
