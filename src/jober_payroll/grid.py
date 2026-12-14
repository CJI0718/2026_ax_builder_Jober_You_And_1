"""파일 → Grid (시트 하나 = 셀 격자). 모든 셀은 원본 위치를 가진다.

- xlsx: 수식은 캐시값(data_only)을 읽는다. 병합 셀은 채우지 않는다(금액 중복 방지).
- csv: UTF-8(BOM) → CP949 순서로 디코딩.
- pdf: 단어 좌표로 줄을 묶고, 숫자가 많은 줄의 단어 위치로 열 경계를 잡는다. 글자 레이어가 없는 쪽(스캔본)은 OCR.
- xls·docx·hwpx·hwp·사진: formats.py (2026-11-30)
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
    formula: str | None = None   # xlsx 원본 수식 (값은 캐시값). 금액을 만들지 않고 '어디서 왔나' 근거로만 쓴다
    strike: bool = False         # 취소선
    color: str | None = None     # 기본(검정)이 아닌 글자색 'rgb:FFFF0000' / 'theme:5'
    fill: str | None = None      # 기본(흰색·없음)이 아닌 칸 배경색


@dataclass
class Grid:
    file: str
    sheet: str
    cells: dict = field(default_factory=dict)   # (r, c) → Cell, 1부터 시작
    nrows: int = 0
    ncols: int = 0
    kind: str = "xlsx"
    transposed: bool = False
    hidden_rows: set = field(default_factory=set)   # 엑셀에서 숨긴 행·열 번호
    hidden_cols: set = field(default_factory=set)
    uncached: dict = field(default_factory=dict)    # (r, c) → "'시트'!K7 =SUM(..)" 수식만 있고 계산 결과가 저장되지 않은 칸
    row_texts: dict = field(default_factory=dict)   # r → 그 직원 블록의 다른 글자 칸 (llm/layout이 펼친 격자에서만)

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
                 nrows=self.ncols, ncols=self.nrows,
                 hidden_rows=set(self.hidden_cols), hidden_cols=set(self.hidden_rows))
        for (r, c), cell in self.cells.items():
            g.cells[(c, r)] = cell
        g.uncached = {(c, r): v for (r, c), v in self.uncached.items()}
        return g


def _nonempty(v):
    return v is not None and not (isinstance(v, str) and v.strip() == "")


def load(path: str) -> list[Grid]:
    from . import formats as F
    ext = path.lower().rsplit(".", 1)[-1]
    if ext in ("xlsx", "xlsm"):
        return load_xlsx(path)
    if ext == "csv":
        return [load_csv(path)]
    if ext == "pdf":
        return load_pdf(path)
    if ext == "xls":
        return F.load_xls(path)
    if ext == "docx":
        return F.load_docx(path)
    if ext == "hwpx":
        return F.load_hwpx(path)
    if ext == "hwp":
        return F.load_hwp(path)
    if ext in F.IMAGE_EXT:
        return F.load_image(path)
    raise ValueError(f"지원하지 않는 형식: .{ext}")


def load_xlsx(path):
    import openpyxl
    from openpyxl.utils import column_index_from_string
    fname = os.path.basename(path)
    wb = openpyxl.load_workbook(path, data_only=True)
    try:
        wbf = openpyxl.load_workbook(path, data_only=False)   # 수식 글자 (값은 위 캐시값)
    except Exception:
        wbf = None
    grids = []
    for ws in wb.worksheets:
        wf = wbf[ws.title] if wbf is not None and ws.title in wbf.sheetnames else None
        g = Grid(fname, ws.title, kind="xlsx", nrows=ws.max_row, ncols=ws.max_column)
        g.hidden_rows = {r for r, d in ws.row_dimensions.items() if d.hidden}
        for key, d in ws.column_dimensions.items():   # 'B' 또는 묶음 'B:D'(min~max)
            if d.hidden:
                lo = d.min or column_index_from_string(key)
                hi = d.max or lo
                g.hidden_cols |= set(range(lo, hi + 1))
        for row in ws.iter_rows():
            for c in row:
                if _nonempty(c.value):
                    f = wf.cell(c.row, c.column).value if wf is not None else None
                    g.cells[(c.row, c.column)] = Cell(
                        c.value, SourceRef(fname, sheet=ws.title, cell=c.coordinate,
                                           row=c.row, col=c.column),
                        formula=f if isinstance(f, str) and f.startswith("=") else None,
                        strike=bool(c.font is not None and c.font.strike),
                        color=_font_color(c), fill=_fill_color(c))
                elif wf is not None:
                    f = wf.cell(c.row, c.column).value
                    if isinstance(f, str) and f.startswith("="):
                        g.uncached[(c.row, c.column)] = f"'{ws.title}'!{c.coordinate} {f[:40]}"
        grids.append(g)
    return grids


_DEFAULT_FONT = {"FF000000", "00000000"}
_DEFAULT_FILL = {"FFFFFFFF", "00FFFFFF", "00000000"}


def _color_key(col, default, default_theme):
    if col is None:
        return None
    if col.type == "rgb" and isinstance(col.rgb, str):
        return None if col.rgb.upper() in default else f"rgb:{col.rgb.upper()}"
    if col.type == "theme" and col.theme is not None:
        return None if col.theme == default_theme else f"theme:{col.theme}"
    return None


def _font_color(c):
    return _color_key(c.font.color, _DEFAULT_FONT, 1) if c.font is not None else None


def _fill_color(c):
    f = c.fill
    if f is None or f.fill_type != "solid":
        return None
    return _color_key(f.fgColor, _DEFAULT_FILL, 0)


def read_text(path):
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp949"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    raise ValueError("인코딩 판별 실패 (UTF-8·CP949 아님)")


def _csv_rows(text):
    """구분자 판별: 쉼표·세미콜론·탭 중 '같은 칸 수(3칸 이상)로 나뉘는 줄'이 가장 많은 것.
    세미콜론 CSV를 쉼표로 나누면 금액('2,920,000')까지 쪼개져 줄마다 칸 수가 달라지므로 가려진다. 같으면 쉼표."""
    from collections import Counter
    best = None
    for delim in (",", ";", "	"):
        rows = list(csv.reader(io.StringIO(text), delimiter=delim))
        lens = Counter(len(r) for r in rows if len(r) >= 3)
        score = lens.most_common(1)[0][1] if lens else 0
        if best is None or score > best[0]:
            best = (score, delim, rows)
    return best[2], best[1]


def load_csv(path):
    fname = os.path.basename(path)
    text, enc = read_text(path)
    rows, delim = _csv_rows(text)
    label = f"CSV({enc})" if delim == "," else f"CSV({enc}, {'탭' if delim == chr(9) else delim} 구분)"
    g = Grid(fname, label, kind="csv", nrows=len(rows),
             ncols=max((len(r) for r in rows), default=0))
    for i, row in enumerate(rows, 1):
        for j, v in enumerate(row, 1):
            if _nonempty(v):
                g.cells[(i, j)] = Cell(v.strip(), SourceRef(
                    fname, sheet=None, cell=f"{i}행 {j}열", row=i, col=j, raw_text=v))
    return g


_NUMTOK = re.compile(r"^[-+]?[\d,]+(\.\d+)?$|^-$")


def drop_watermark(page):
    """비스듬히 찍힌 글자(워터마크 '급여담당자 열람용' 등)를 뺀다 — 금액 칸에 글자가 섞여 들어온다 (팀원 시험 07).
    똑바른 글자와 90도로 누운 글자는 그대로 둔다."""
    slant = lambda o: o.get("object_type") == "char" and abs(o["matrix"][0]) > 0.02 and abs(o["matrix"][1]) > 0.02
    return page.filter(lambda o: not slant(o)) if any(slant(c) for c in page.chars) else page


def load_pdf(path):
    import pdfplumber
    fname = os.path.basename(path)
    grids = []
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, 1):
            page = drop_watermark(page)
            words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
            if len(words) < 5:                       # 글자 레이어가 없는 쪽 = 스캔본 → OCR
                grids.append(_scanned_page(path, fname, pno))
                continue
            lines = _group_lines(words)
            grids.append(_pdf_grid(fname, pno, lines))
    return grids


def _scanned_page(path, fname, pno, dpi=200):
    import tempfile
    import pymupdf as fitz
    fd, tmp = tempfile.mkstemp(suffix=".png"); os.close(fd)
    try:
        with fitz.open(path) as d:
            d[pno - 1].get_pixmap(dpi=dpi).save(tmp)
        return ocr_grid(fname, pno, tmp)
    finally:
        os.remove(tmp)


def ocr_grid(fname, pno, image_path):
    """이미지 한 장 → OCR 단어 → PDF와 같은 줄·열 복원. 실패하면 이유 한 줄짜리 격자 (직원 0명으로 끝나고 이유가 남음)."""
    from .ocr import OcrUnavailable, read_words
    try:
        words, engine = read_words(image_path)
    except OcrUnavailable as e:
        g = Grid(fname, f"p{pno}", kind="ocr", nrows=1, ncols=1)
        g.cells[(1, 1)] = Cell(f"OCR 불가: {e}", SourceRef(fname, page=pno, row=1, col=1))
        return g
    hs = sorted(w["bottom"] - w["top"] for w in words) or [10]
    tol = max(3.0, hs[len(hs) // 2] * 0.45)          # 줄 묶음 허용 폭 = 글자 높이의 절반쯤
    g = _pdf_grid(fname, pno, _group_lines(words, tol), cluster=True)
    g.kind = "ocr"
    return g


def _phrases(ws):
    """OCR 헤더 줄: 띄어쓰기 한 칸 거리로 붙은 단어('주' '근무시간')를 한 덩어리로 → 열 하나에 들어가게."""
    if not ws:
        return ws
    hs = sorted(w["bottom"] - w["top"] for w in ws)
    gap = hs[len(hs) // 2] * 0.35                   # 띄어쓰기 한 칸 ≈ 글자 높이의 0.3배 (칸 사이는 이보다 넓다)
    out = [dict(ws[0])]
    for w in ws[1:]:
        if w["x0"] - out[-1]["x1"] <= gap:
            out[-1]["text"] += " " + w["text"]
            out[-1]["x1"] = max(out[-1]["x1"], w["x1"])
        else:
            out.append(dict(w))
    return out


def _cluster_columns(words):
    """단어 x 구간을 왼쪽부터 겹치거나 아주 가까우면 같은 열로 묶는다 → [(x0, x1)]."""
    spans = sorted((w["x0"], w["x1"]) for w in words)
    if not spans:
        return [(0, 1)]
    heights = sorted(w["bottom"] - w["top"] for w in words if "bottom" in w) or [10]
    gap = heights[len(heights) // 2] * 0.6          # 열 사이 최소 간격 ≈ 글자 높이의 0.6배
    cols = [list(spans[0])]
    for a, b in spans[1:]:
        if a <= cols[-1][1] + gap:
            cols[-1][1] = max(cols[-1][1], b)
        else:
            cols.append([a, b])
    return [tuple(c) for c in cols]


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


def _pdf_grid(fname, pno, lines, cluster=False):
    g = Grid(fname, f"p{pno}", kind="pdf")
    data_idx = [i for i, ws in enumerate(lines) if _is_data_line(ws)]
    if not data_idx:
        for i, ws in enumerate(lines, 1):
            t = " ".join(w["text"] for w in ws)
            g.cells[(i, 1)] = Cell(t, SourceRef(fname, page=pno, row=i, col=1, raw_text=t))
        g.nrows, g.ncols = len(lines), 1
        return g

    if cluster:
        # OCR: 한 줄(예: 합계 줄)에 없는 열(부서 등)도 있으므로, 직원 줄 전체의 단어 중심을 모아 열을 나눈다
        cols = _cluster_columns([w for i in data_idx for w in lines[i]])
    else:
        # 열 기준: 토큰이 가장 많은 데이터 줄
        anchor = max((lines[i] for i in data_idx), key=len)
        cols = [(w["x0"], w["x1"]) for w in anchor]

    def col_of(w):
        cx = (w["x0"] + w["x1"]) / 2
        if cluster:
            return min(range(len(cols)), key=lambda k: abs(cx - (cols[k][0] + cols[k][1]) / 2))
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
    if cluster:
        hs = sorted(w["bottom"] - w["top"] for w in lines[first]) or [10]
        line_gap = hs[len(hs) // 2] * 2.5
    while i >= 0 and not _is_data_line(lines[i]):
        t = " ".join(w["text"] for w in lines[i])
        if ":" in t or len(lines[i]) <= 1:
            break
        if cluster:   # OCR: 표 바로 위에 붙어 있는 줄만 헤더 (멀리 떨어진 큰 제목은 제목으로)
            below = lines[hdr[0] if hdr else first]
            if min(w["top"] for w in below) - max(w["bottom"] for w in lines[i]) > line_gap:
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
        for w in (_phrases(lines[li]) if cluster else lines[li]):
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
                    joined = None
                    if cluster:     # OCR이 '11,000'을 '11' '000'으로 끊어 읽은 경우
                        from .ocr import join_number
                        joined = join_number(str(prev.value), w["text"])
                    g.cells[key] = Cell(joined or f"{prev.value} {w['text']}", prev.ref)
                else:
                    g.cells[key] = Cell(w["text"], SourceRef(
                        fname, page=pno, row=li + 1, col=k + 1, raw_text=w["text"]))
        else:
            t = " ".join(w["text"] for w in ws)
            g.cells[(r, 1)] = Cell(t, SourceRef(fname, page=pno, row=li + 1, col=1, raw_text=t))
    g.nrows, g.ncols = r, len(cols)
    return g
