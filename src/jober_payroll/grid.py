"""파일 → Grid (시트 하나 = 셀 격자). 모든 셀은 원본 위치를 가진다.

- xlsx: 수식은 캐시값(data_only)을 읽는다. 병합 셀은 채우지 않는다(금액 중복 방지).
- csv: UTF-8(BOM) → CP949 순서로 디코딩.
- pdf: 단어 좌표로 줄을 묶고, 숫자가 많은 줄의 단어 위치로 열 경계를 잡는다. 글자 레이어가 없는 쪽(스캔본)은 OCR.
- xls·docx·hwpx·hwp·사진: formats.py (2026-11-30)
  여러 줄로 쪼개진 헤더는 열마다 위→아래로 이어 붙여 한 줄로 만든다.
"""
from __future__ import annotations

import csv
import hashlib
import io
import os
import re
from dataclasses import dataclass, field
from functools import lru_cache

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
    hidden_sheet: bool = False                     # 숨김·매우 숨김 시트는 제목만 남기고 내용은 읽지 않는다
    uncached_refs: dict = field(default_factory=dict)  # 펼친 표에서도 미계산 칸은 금액 셀과 별도로 원본 위치만 보존
    separate_table: str = ""                       # 같은 시트에서 급여와 분리한 표의 원본 위치
    notes: list = field(default_factory=list)       # 격자를 만들며 남긴 메모 (원장·카드를 펼친 경우) → 읽은 레코드 메모로
    print_layout: str = ""                        # PDF 쪽별 명세서, 다단표, 제목 없는 이어진 쪽
    pdf_turns: dict[int, int] = field(default_factory=dict)  # 원본 쪽별 글자 회전, 0은 방향 혼합
    scan_boxes: dict = field(default_factory=dict)    # 단독 숫자 단어의 OCR 확대 전 좌표만 보관
    ocr_differ: list = field(default_factory=list)   # 스캔을 여러 번 읽어 서로 다르게 나온 금액 칸 (사람이 먼저 볼 곳)
    scan_dpi: int = 0                                # PDF에서 선택한 스캔 쪽의 렌더링 해상도
    section_title: str = ""                          # 여러 급여 제목 중 이 표의 제목이 있는 문단 또는 쪽·행
    pdf_people: tuple | None = None                  # 쪽 제목 없이 이어진 직원의 물리 쪽·행. 빈 튜플은 연결 실패

    def get(self, r, c):
        cell = self.cells.get((r, c))
        return None if cell is None else cell.value

    def cell(self, r, c):
        return self.cells.get((r, c))

    def empty_ref(self, r, c):
        """비어 있는 직원별 정보도 표를 펼치기 전의 원본 위치를 표시한다."""
        if self.transposed:
            r, c = c, r
        if self.kind in ("xls", "xlsx"):
            from openpyxl.utils import get_column_letter
            return SourceRef(self.file, sheet=self.sheet, row=r, col=c, cell=f"{get_column_letter(c)}{r}")
        return SourceRef(self.file, row=r, col=c)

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
        g.uncached_refs = {(c, r): v for (r, c), v in self.uncached_refs.items()}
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


def content_key(path):
    """같은 경로·시각·크기로 덮어쓴 파일도 바뀐 바이트를 구별한다."""
    with open(path, "rb") as f:
        return os.path.abspath(path), hashlib.file_digest(f, "sha256").digest()


@lru_cache(maxsize=24)
def _small_source(path, digest):
    # 파일에서 읽은 셀만 재사용한다. 파싱·담당자 조치·다른 파일 대조·검산은 매번 새로 수행한다.
    return load(path)


def source_grids(path: str) -> list[Grid]:
    """원본 대조와 판정에서 공유하는 읽기 전용 격자. 대형 파일은 캐시 밖에서 읽는다."""
    if os.path.getsize(path) > 512 * 1024:
        return load(path)
    return _small_source(*content_key(path))


def load_xlsx(path):
    """값이나 수식이 있는 칸만 사용한다. 뒤쪽에 서식만 남은 엑셀도 좌표를 보존한다."""
    import openpyxl
    from openpyxl.utils import column_index_from_string
    fname = os.path.basename(path)
    source = openpyxl.load_workbook(path, data_only=False)
    cached = None
    grids = []
    try:
        for ws in source.worksheets:
            g = Grid(fname, ws.title, kind="xlsx")
            if ws.sheet_state != "visible":
                g.hidden_sheet = True
                grids.append(g)
                continue
            g.hidden_rows = {r for r, d in ws.row_dimensions.items() if d.hidden}
            for key, d in ws.column_dimensions.items():
                if d.hidden:
                    lo = d.min or column_index_from_string(key)
                    g.hidden_cols.update(range(lo, (d.max or lo) + 1))
            # openpyxl의 일반 모드에서 iter_rows()는 서식만 있는 맨 끝 칸까지 빈 Cell을 만든다.
            # 로드된 실제 셀만 순회한다. 병합의 빈 하위 칸과 값 없는 서식은 건너뛴다.
            for pos, c in ws._cells.items():
                value, formula = c.value, None
                if c.data_type == "f":
                    if cached is None:
                        cached = openpyxl.load_workbook(path, data_only=True)
                    val_cell = cached[ws.title]._cells.get(pos)
                    value = val_cell.value if val_cell else None
                    formula = c.value if isinstance(c.value, str) else getattr(c.value, "text", None) or "=수식"
                if not formula and not _nonempty(value):
                    continue
                r, col = pos
                g.nrows, g.ncols = max(g.nrows, r), max(g.ncols, col)
                if not _nonempty(value):
                    g.uncached[pos] = f"'{ws.title}'!{c.coordinate} {formula[:40]}"
                    continue
                g.cells[pos] = Cell(
                    value, SourceRef(fname, sheet=ws.title, cell=c.coordinate, row=r, col=col),
                    formula=formula, strike=bool(c.font is not None and c.font.strike),
                    color=_font_color(c), fill=_fill_color(c))
            _check_span(g)
            grids.append(g)
    finally:
        source.close()
        if cached is not None:
            cached.close()
    return grids


def _check_span(g: Grid):
    """실제 값이 극단적으로 먼 곳에 있으면 조용히 잘라서 일부만 읽지 않는다."""
    area = g.nrows * g.ncols
    size = len(g.cells) + len(g.uncached)
    if (area > 2_000_000 or g.nrows > 100_000) and area > 100 * size:
        raise ValueError(f"'{g.sheet}'의 값이 서로 너무 멀리 떨어져 있어요. "
                         "급여 표와 단위·귀속월만 새 시트에 붙여 넣고 다시 올려 주세요.")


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
    g = Grid(fname, label, kind="csv")
    for i, row in enumerate(rows, 1):
        for j, v in enumerate(row, 1):
            if _nonempty(v):
                g.nrows, g.ncols = i, max(g.ncols, j)
                g.cells[(i, j)] = Cell(v.strip(), SourceRef(
                    fname, sheet=None, cell=f"{i}행 {j}열", row=i, col=j, raw_text=v))
    _check_span(g)
    return g


_NUMTOK = re.compile(r"^[-+]?[\d,]+(\.\d+)?$|^-$")


def drop_watermark(page):
    """비스듬히 찍힌 글자(워터마크 '급여담당자 열람용' 등)를 뺀다 — 금액 칸에 글자가 섞여 들어온다 (팀원 시험 07).
    똑바른 글자와 90도로 누운 글자는 그대로 둔다."""
    slant = lambda o: o.get("object_type") == "char" and abs(o["matrix"][0]) > 0.02 and abs(o["matrix"][1]) > 0.02
    return page.filter(lambda o: not slant(o)) if any(slant(c) for c in page.chars) else page


def text_page(page):
    """글자와 숫자 방향이 일치할 때만 한 쪽의 사본을 바로 세운다. 원본과 스캔은 변경하지 않는다."""
    from collections import Counter
    from copy import copy
    from pdfplumber.page import Page

    page = drop_watermark(page)
    facing, digits = Counter(), Counter()
    for char in page.chars:
        text = char["text"].strip()
        if not text:
            continue
        x, y = char["matrix"][:2]
        direction = (0 if x >= 0 else 180) if abs(x) >= abs(y) else (90 if y < 0 else 270)
        facing[direction] += 1
        if text.isdigit():
            digits[direction] += 1
    if sum(n for angle, n in digits.items() if angle) < 12:
        return page, None
    angle, count = digits.most_common(1)[0]
    if not angle or count < sum(digits.values()) or facing[angle] < .95 * sum(facing.values()):
        return page, 0
    obj = copy(page.page_obj)
    obj.rotate = (page.rotation - angle) % 360
    obj.attrs = dict(obj.attrs, Rotate=obj.rotate)
    upright = Page(page.pdf, obj, page.page_number, initial_doctop=page.initial_doctop)
    return drop_watermark(upright), angle


def _empty_print_page(page):
    """Word가 표 다음에 공백 문자 하나만 인쇄한 쪽. 워터마크를 거르기 전의 원본으로 판정한다."""
    if page.page_obj.attrs.get("Annots") or any(items for kind, items in page.objects.items() if kind != "char"):
        return False
    return all(not ch["text"].strip() for ch in page.chars)


def load_pdf(path):
    import pdfplumber
    from . import printed
    fname = os.path.basename(path)
    grids, pages_lines, ocr_lines = [], [], []      # ocr_lines: 글자 쪽은 글자 줄, 스캔 쪽은 OCR 줄
    turns = {}
    sections = {}
    blank_count = 0
    with pdfplumber.open(path) as pdf:
        end = len(pdf.pages)
        while end > 2 and _empty_print_page(pdf.pages[end-1]):
            end -= 1
        for pno, page in enumerate(pdf.pages, 1):
            # 이미 두 쪽 이상 이어진 글자 급여표만 해당한다. 중간 쪽·스캔·선·주석은 건너뛰지 않는다.
            if not sections and pno == end + 1 and all(pages_lines):
                head = printed.opening(grids[0], pages_lines)
                if (printed.is_continuation(head, pages_lines) or
                        (head.print_layout == "card" and printed.continuous_cards(head, pages_lines) is not None)):
                    blank_count = len(pdf.pages) - end
                    break
            page, turn = text_page(page)
            if turn is not None:
                turns[pno] = turn
            words = page.extract_words(keep_blank_chars=False, use_text_flow=False)
            if len(words) < 5 and not (grids and pno == end and not page.images
                                       and printed.short_tail(grids[0], words)):
                sg = _scanned_page(path, fname, pno)
                if len(tables := getattr(sg, "ruled", ())) > 1:
                    sections[pno] = tables           # 한 쪽에 선으로 나뉜 급여표가 여럿 (근무조별 등)
                grids.append(sg)
                pages_lines.append(None)
                ocr_lines.append(getattr(sg, "ocr_lines", None))
                continue
            lines = _group_lines(words)
            pages_lines.append(lines)
            ocr_lines.append(lines)
            parts = printed.titled_sections(fname, pno, lines, page.rects)
            if parts:
                sections[pno] = parts
                grids.append(parts[0])  # 쪽 번호와 목록 순서를 맞추고 전체를 읽은 뒤 구역을 펼친다.
                continue
            raw = _pdf_grid(fname, pno, lines, rects=page.rects)
            grids.append(printed.narrow(raw, lines, pno))
    candidate, joined = False, None
    if not sections and len(grids) > 1 and all(pages_lines):
        first = printed.opening(grids[0], pages_lines)
        candidate = printed.is_continuation(first, pages_lines)
        if candidate:
            joined = printed.continuous_table(first, pages_lines)
        elif first is not grids[0] and first.print_layout == "card":
            joined = printed.continuous_cards(first, pages_lines)
    split = None
    if any(getattr(g, "ruled", ()) for g in grids) and all(ocr_lines):
        split = _split_scan(fname, ocr_lines)         # 지급표·공제표로 나뉜 스캔은 표마다 읽기보다 사번으로 잇기가 먼저
    if split is not None:
        grids = [split]
    elif sections:
        grids = [part for pno, g in enumerate(grids, 1) for part in sections.get(pno, [g])]
    elif joined is not None:
        grids = [joined]
    else:
        grids = _assemble_pdf(fname, grids, pages_lines, ocr_lines)
        if grids and candidate:
            grids[0].pdf_people = ()
    if blank_count and len(grids) == 1:
        grids[0].notes = [*grids[0].notes, f"PDF 끝에 빈 쪽이 {blank_count}장 있어 앞쪽 급여표만 읽었어요."]
    if grids and turns:
        grids[0].pdf_turns = turns
    return grids


def _split_scan(fname, ocr_lines, scanned=True):
    from . import pdfsplit
    sg, _ = pdfsplit.build(fname, ocr_lines)
    if sg is not None and scanned:
        sg.kind = "ocr"
        sg.notes.insert(0, "스캔본 — 글자는 OCR로 읽음 (숫자 오인식 가능, 합계 행 검산으로 확인)")
    return sg


def _assemble_pdf(fname, grids, pages_lines, ocr_lines):
    from . import printed
    if len(grids) > 1 and all(pages_lines) and grids[0].print_layout == "card":
        series = printed.continuous_cards(grids[0], pages_lines)
        if series is not None:
            return [series]
    grids = _join_pages(grids)
    if all(ocr_lines):                               # 지급표·공제표로 나뉜 PDF(스캔본 포함) → 사번으로 이어 직원별 표 하나로
        sg = _split_scan(fname, ocr_lines, scanned=not all(pages_lines))
        if sg is not None:
            return [sg]
    if all(pages_lines):                             # 개인별 명세서 카드가 좌우로 나란한 PDF → 직원별 표 하나로
        from . import pdfcard
        if pdfcard.looks_card_pages(pages_lines):
            cg, _ = pdfcard.build(fname, pages_lines)
            if cg is not None:
                return [cg]
    for i in range(1, len(grids)):
        grids[i] = printed.carry_header(grids[i-1], grids[i])
    return grids


def _scan_resolution(page):
    """한 장의 저해상도 종이 스캔만 원본에 가까운 해상도로 펼친다. 합성 페이지에는 적용하지 않는다."""
    if page.rotation:
        return
    images = page.get_image_info()
    if len(images) != 1:
        return
    image, rect = images[0], page.rect
    if (not rect.width or not rect.height or rect.height > 1.55*rect.width
            or any(abs(a-b) > 1.0 for a, b in zip(rect, image["bbox"]))):
        return
    x = image["width"] * 72 / rect.width
    y = image["height"] * 72 / rect.height
    if 70 <= x < 140 and abs(x-y) <= 1 and image["width"] < 2200:
        return round((x+y) / 2)


def _scan_header(g):
    """첫 판독에 성명이 빠진 금액표인지, 대체 판독에서 직원 표 전체를 찾았는지 구별한다."""
    from . import headers as H
    missing = False
    for r in range(1, min(20, g.nrows)+1):
        fields = [H.lookup(v) for _, v in g.row_values(r)]
        roles = {f[0] for f in fields if f}
        if (H.ID, "성명") in fields:
            complete = ({H.PAY, H.DED, H.GROSS, H.DEDTOT, H.NET} <= roles
                        and (H.ID, "생년월일") in fields and fields.count((H.ID, "성명")) == 1)
            return "complete" if complete and r < g.nrows else "other"
        if H.PAY in roles and H.DED in roles and roles.intersection({H.NET, H.GROSS, H.DEDTOT}):
            missing = True
    return "missing" if missing else "other"


def _scanned_page(path, fname, pno, dpi=300):
    """스캔 한 쪽. 표의 칸 선이 뚜렷하면 칸대로 읽고(ruled), 아니면 글자 간격으로 짐작한다."""
    base = _spaced_page(path, fname, pno, dpi)
    import tempfile
    import pymupdf as fitz
    fd, tmp = tempfile.mkstemp(suffix=".png"); os.close(fd)
    try:
        with fitz.open(path) as d:
            d[pno - 1].get_pixmap(dpi=base.scan_dpi or dpi).save(tmp)
        return with_ruled(base, fname, pno, tmp)
    finally:
        os.remove(tmp)


def with_ruled(base, fname, pno, image_path):
    """선을 따라 읽은 표가 더 나으면 그것을, 아니면 처음 판독(base)을 쓴다."""
    if base.nrows == 1 and str(base.get(1, 1)).startswith("OCR 불가"):
        return base
    import subprocess
    from . import ruled
    from .ocr import date_marks, header_hints, payroll_rows, read_words

    def read_image(im):
        import tempfile
        fd, tmp = tempfile.mkstemp(suffix=".png"); os.close(fd)
        try:
            im.save(tmp)
            return read_words(tmp, table_width=im.width, flat=True)[0]
        finally:
            os.remove(tmp)

    try:
        tables = ruled.build(fname, pno, image_path, lambda w: read_words(image_path, table_width=w)[0], read_image)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as e:
        base.notes.append(f"표의 칸 선으로 다시 읽지 못했어요 ({type(e).__name__}). 첫 OCR 결과를 원본과 대조해 주세요.")
        return base
    if not tables:
        return base
    for g in tables:
        header_hints(g)
        date_marks(g)
        g.scan_dpi = base.scan_dpi
        g.ocr_lines = getattr(base, "ocr_lines", None)
    before, after = payroll_rows(base), payroll_rows(tables[0]) if len(tables) == 1 else None
    if before and after and before[3].total() > after[3].total():
        return base                                   # 처음 판독이 더 많은 직원을 검산까지 맞춘 경우
    tables[0].ruled = tables
    return tables[0]


def _spaced_page(path, fname, pno, dpi=300):
    import tempfile
    import pymupdf as fitz
    fd, tmp = tempfile.mkstemp(suffix=".png"); os.close(fd)
    try:
        with fitz.open(path) as d:
            page = d[pno - 1]
            native = _scan_resolution(page)
            page.get_pixmap(dpi=native or dpi).save(tmp)
            result = ocr_grid(fname, pno, tmp, low_resolution=bool(native))
            render_dpi = native or dpi
            result.scan_dpi = render_dpi
            if native:
                result = retry_table(result, pno, tmp)
                result.scan_dpi = native
                result.notes.append(f"낮은 해상도({native}dpi)의 스캔본을 확대했어요. 원본의 이름과 숫자를 확인해 주세요.")
            elif dpi > 150 and _scan_header(result) == "missing":
                # 추정한 성명 열을 끼워 넣거나 두 판독의 값을 섞지 않는다.
                page.get_pixmap(dpi=150).save(tmp)
                render_dpi = 150
                retry = ocr_grid(fname, pno, tmp)
                if _scan_header(retry) == "complete":
                    result = retry
                    result.scan_dpi = render_dpi
                    result.notes.append("첫 판독에서 성명 열이 빠져 다른 해상도로 한 쪽 전체를 다시 읽었어요. 직원 수를 대조해 주세요.")
            if not native:
                result = retry_table(result, pno, tmp)
                if not result.scan_dpi:
                    result.scan_dpi = render_dpi
        return result
    finally:
        os.remove(tmp)


def retry_table(result, pno, image_path):
    """가로형 급여표의 절반 이상을 검산할 수 없을 때만 폭을 달리해 쪽 전체를 다시 읽는다."""
    from PIL import Image
    from .ocr import payroll_rows, prefer_table
    before = payroll_rows(result)
    if not before or before[3].total()*2 > before[0]:
        return result
    with Image.open(image_path) as src:
        if src.width < src.height or src.width < 750:
            return result
        width = 3300 if src.width < 1000 else 1750
    import subprocess
    try:
        other = ocr_grid(result.file, pno, image_path, table_width=width)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        result.notes.append("다른 크기로 다시 읽지 못했어요. 첫 OCR 결과를 원본과 대조해 주세요.")
        return result
    if prefer_table(before, payroll_rows(other)):
        other.notes.append("글자와 금액이 불분명해 한 쪽 전체를 다른 크기로 다시 읽었어요. 직원별 원본을 확인해 주세요.")
        return other
    return result


def ocr_grid(fname, pno, image_path, *, low_resolution=False, table_width=0):
    """이미지 한 장 → OCR 단어 → PDF와 같은 줄·열 복원. 실패하면 이유 한 줄짜리 격자 (직원 0명으로 끝나고 이유가 남음)."""
    from .ocr import OcrUnavailable, date_marks, header_hints, read_words
    try:
        options = {"table_width": table_width} if table_width else {"low_resolution": True} if low_resolution else {}
        words, engine = read_words(image_path, **options)
    except OcrUnavailable as e:
        g = Grid(fname, f"p{pno}", kind="ocr", nrows=1, ncols=1)
        g.cells[(1, 1)] = Cell(f"OCR 불가: {e}", SourceRef(fname, page=pno, row=1, col=1))
        return g
    hs = sorted(w["bottom"] - w["top"] for w in words) or [10]
    tol = max(3.0, hs[len(hs) // 2] * 0.45)          # 줄 묶음 허용 폭 = 글자 높이의 절반쯤
    lines = _group_lines(words, tol)
    if (len(lines) > 3 and len(lines[1]) == 1 and lines[1][0]["text"] == ","
            and any("귀속" in w["text"] for w in lines[0])
            and any(w["text"] == "성명" for w in lines[2])):
        # 제목 날짜 사이의 쉼표만 아래로 내려간 경우, 별도 직원 줄로 세지 않는다.
        lines[0].extend(lines.pop(1))
    g = _pdf_grid(fname, pno, lines, cluster=True)
    g.kind = "ocr"
    header_hints(g)
    date_marks(g)
    # 지급표·공제표 잇기(pdfsplit)용 줄: 글자 높이를 PDF 글자 크기(약 9pt)로 맞춘 좌표 (위치 비교만 쓰고 금액은 OCR 글자 그대로)
    k = 9.0 / max(hs[len(hs) // 2], 1)
    pts = [dict(w, x0=w["x0"] * k, x1=w["x1"] * k, top=w["top"] * k, bottom=w["bottom"] * k) for w in words]
    g.ocr_lines = _group_lines(pts, 9.0 * 0.45)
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


def _header_sig(g):
    """PDF 쪽 격자의 머리글 줄(글자 칸이 3개 이상인 첫 줄과 그 다음 줄) → (첫 줄 번호, 서명)."""
    for r in range(1, g.nrows + 1):
        vals = g.row_values(r)
        if len(vals) >= 3 and all(isinstance(v, str) and not _NUMTOK.match(v.replace(" ", "")) for _, v in vals):
            nxt = g.row_values(r + 1)
            two = nxt if len(nxt) >= 3 and all(isinstance(v, str) and not _NUMTOK.match(v.replace(" ", "")) for _, v in nxt) else []
            return r, (tuple(vals), tuple(two))
    return None, None


def _continues(prev, g, first):
    """다음 쪽 첫 직원 줄이 앞쪽 직원의 이어짐인가: '계속' 표시가 있거나, 앞쪽에 이미 나온 사번 꼴 값이 다시 나옴."""
    ids = {v.strip() for (_, _), cell in prev.cells.items() for v in [cell.value]
           if isinstance(v, str) and re.fullmatch(r"[A-Za-z]{0,3}-?\d{2,}", v.strip())}
    for r in range(first, min(first + 2, g.nrows + 1)):
        vals = [str(v).strip() for _, v in g.row_values(r)]
        if any("계속" in v for v in vals) or any(v in ids for v in vals):
            return True
    return False


def _join_pages(grids):
    """머리글이 똑같은 PDF 쪽이 이어지면 한 표로 잇는다 (한 사람의 줄이 다음 쪽으로 넘어가는 경우).
    뒤 쪽의 제목·머리글 줄은 빼고, 앞 쪽 표 아래 글자 줄(쪽 번호·이월 안내)은 이은 표 맨 끝으로 옮긴다."""
    out = []
    for g in grids:
        prev = out[-1] if out else None
        if (prev is None or prev.kind != "pdf" or g.kind != "pdf" or "OCR" in (g.sheet or "")
                or prev.print_layout or g.print_layout):
            out.append(g)
            continue
        h1, s1 = _header_sig(prev)
        h2, s2 = _header_sig(g)
        if not s1 or s1 != s2:
            out.append(g)
            continue
        if h1 > 1 and h2 > 1 and prev.row_values(h1-1) != g.row_values(h2-1) and all(
                re.search(r"(급여|임금)\s*(대장|명세)", str(src.get(h-1, 1)))
                for src, h in ((prev, h1), (g, h2))):
            # 같은 사번이 있어도 독립적인 급여 제목을 버리면 뒷쪽의 사업장·월이 바뀔 수 있다.
            out.append(g)
            continue
        hdr_n = 2 if s2[1] else 1
        if not _continues(prev, g, h2 + hdr_n):        # 쪽마다 직원이 따로 끝나는 대장(1차 07 ERP)은 쪽별로 둔다
            out.append(g)
            continue
        last_data = max((r for r in range(1, prev.nrows + 1) if len(prev.row_values(r)) >= 3), default=prev.nrows)
        tail = [prev.row_values(r) for r in range(last_data + 1, prev.nrows + 1)]
        m = Grid(prev.file, f"{prev.sheet}+{g.sheet}", kind="pdf", notes=list(prev.notes))
        for (r, c), cell in prev.cells.items():
            if r <= last_data:
                m.cells[(r, c)] = cell
        r0 = last_data
        for r in range(h2 + hdr_n, g.nrows + 1):
            for c, _ in g.row_values(r):
                m.cells[(r0 + 1 + r - h2 - hdr_n, c)] = g.cells[(r, c)]
        for i, rr in enumerate(range(last_data + 1, prev.nrows + 1), 1):
            for c, _ in prev.row_values(rr):
                m.cells[(r0 + g.nrows - h2 - hdr_n + 1 + i, c)] = prev.cells[(rr, c)]
        m.nrows = r0 + g.nrows - h2 - hdr_n + 1 + len(tail)
        m.ncols = max(prev.ncols, g.ncols)
        m.notes.append(f"PDF {prev.sheet}·{g.sheet}의 머리글이 같아 한 표로 이어 읽음 (쪽을 넘어간 직원 줄)")
        out[-1] = m
    return out


def _table_top(rects, data_line):
    """첫 직원 줄을 담은 칸 테두리에서 위로 맞닿은 칸을 따라 올라가 표의 맨 윗선을 찾는다. 테두리가 없으면 None."""
    y = min(w["top"] for w in data_line)
    yc = (y + max(w["bottom"] for w in data_line)) / 2
    cx = (data_line[0]["x0"] + data_line[0]["x1"]) / 2
    cur = [rc for rc in rects if rc["top"] - 1 <= yc <= rc["bottom"] + 1 and rc["x0"] - 1 <= cx <= rc["x1"] + 1]
    if not cur:
        return None
    top = min(rc["top"] for rc in cur)
    for _ in range(20):
        up = [rc for rc in rects if abs(rc["bottom"] - top) <= 2 and rc["top"] < top - 1]
        if not up:
            break
        top = min(rc["top"] for rc in up)
    return top


def _multi_header(lines, hdr, cols, rects):
    """여러 줄 PDF 머리글 → [묶음 줄 {열: 글자}, 칸 이름 줄 {열: 글자}] 또는 None.
    PDF에 그려진 칸 테두리(rect)로 병합 칸이 덮는 열을 정한다 (글자 위치로 짐작하지 않음).
    칸 이름 = 그 열을 덮는 가장 아래 칸의 글자. 묶음 = 그 위 칸들 중 지급/공제 같은 묶음 이름이나 '전월' 표시.
    테두리가 없거나 묶음 이름이 둘 미만이면 None (원래 방식으로 합침)."""
    from . import headers as H
    if not rects:
        return None
    top_y = min(w["top"] for w in lines[hdr[0]]) - 2
    bot_y = max(w["bottom"] for w in lines[hdr[-1]]) + 2
    words = [w for li in hdr for w in lines[li]]
    boxes = []
    for rc in rects:
        if rc["bottom"] < top_y or rc["top"] > bot_y or rc["x1"] - rc["x0"] < 5:
            continue
        inside = [w for w in words if rc["x0"] <= (w["x0"] + w["x1"]) / 2 <= rc["x1"]
                  and rc["top"] <= (w["top"] + w["bottom"]) / 2 <= rc["bottom"]]
        span = [k for k, (a, b) in enumerate(cols) if rc["x0"] <= (a + b) / 2 <= rc["x1"]]
        if inside and span:
            inside.sort(key=lambda w: (round(w["top"]), w["x0"]))
            boxes.append((rc["top"], span, "".join(w["text"] for w in inside)))
    if not boxes:
        return None
    leaf, top, found = {}, {}, False
    for k in range(len(cols)):
        cover = sorted((t, txt) for t, span, txt in boxes if k in span)
        if not cover:
            continue
        leaf[k] = cover[-1][1]
        ups = [txt for _, txt in reversed(cover[:-1])]       # 가까운(아래) 칸부터
        pick = next((t for t in ups if H.group_role(t) or H.norm(t) in H.PREV_MONTH_LABELS), None)
        found = found or bool(pick)
        top[k] = pick or (ups[0] if ups else "·")
    if not found or len({H.group_role(t) for t in top.values()} - {None}) < 2:
        return None
    return [top, leaf]


def _pdf_grid(fname, pno, lines, cluster=False, rects=None):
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
    hs = sorted(w["bottom"] - w["top"] for w in lines[first]) or [10]
    line_gap = hs[len(hs) // 2] * 2.5
    table_top = _table_top(rects, lines[first]) if (rects and not cluster) else None
    from .printed import repeated_header
    while i >= 0 and not _is_data_line(lines[i]):
        t = " ".join(w["text"] for w in lines[i])
        if ":" in t or len(lines[i]) <= 1:
            break
        if not cluster and hdr and re.search(r"(?:급여|임금|상여)\s*(?:대장|명세)|귀속\s*\d{4}", t):
            # Word가 PDF로 인쇄한 제목은 글자가 여러 칸에 걸쳐 있어도 머리글에 합치지 않는다.
            break
        if (not cluster and len(hdr) == 1
                and re.fullmatch(r"(?:직원정보|인적사항|사원정보)?지급(?:내역|항목)?공제(?:내역|항목)?(?:합계|총계)?",
                                 re.sub(r"\s+", "", t))
                and repeated_header(lines[hdr[0]], len(cols), col_of)):
            # 하단에 단독으로 유효한 제목이 모두 있으면 상단 그룹명은 원본의 별도 줄로 둔다.
            break
        if table_top is not None and max(w["bottom"] for w in lines[i]) < table_top:
            break                                    # 표 테두리 위쪽 글자 = 제목·안내문 (머리글 아님)
        if cluster or hdr:   # 표 바로 위에 붙어 있는 줄만 헤더 (멀리 떨어진 큰 제목은 제목으로). 글자 PDF는 첫 머리글 줄 위부터 적용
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
    if not cluster and len(hdr) >= 2:
        two = _multi_header(lines, hdr, cols, rects)
        if two:
            for row_vals, li in zip(two, (hdr[0], hdr[-1])):
                r += 1
                for k, t in row_vals.items():
                    g.cells[(r, k + 1)] = Cell(t, SourceRef(fname, page=pno, row=li + 1, col=k + 1, raw_text=t))
            hdr = []
    if not cluster and len(hdr) == 2:
        # 두 머리글 줄이 각각 거의 모든 열을 채우면 (지급 줄용 / 공제 줄용) 합치지 않고 두 줄로 둔다
        full = []
        for li in hdr:
            ks = [col_of(w) for w in lines[li]]
            full.append(len(set(ks)) == len(ks) and len(ks) >= 0.7 * len(cols))
        if all(full):
            for li in hdr:
                r += 1
                for w in lines[li]:
                    k = col_of(w)
                    g.cells[(r, k + 1)] = Cell(w["text"], SourceRef(fname, page=pno, row=li + 1, col=k + 1, raw_text=w["text"]))
            hdr = []
    if hdr or not g.cells or max(rr for rr, _ in g.cells) < r:   # 머리글을 이미 줄로 적었으면 빈 줄을 만들지 않는다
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
        if li <= last and (_is_data_line(ws) or (not cluster and repeated_header(ws, len(cols), col_of))):
            for w in ws:
                k = col_of(w)
                key = (r, k + 1)
                if key in g.cells:  # 같은 열에 두 단어(예: 이름 띄어쓰기)
                    g.scan_boxes.pop(key, None)
                    prev = g.cells[key]
                    joined = None
                    if cluster:     # OCR이 '11,000'을 '11' '000'으로 끊어 읽은 경우
                        from .ocr import join_number
                        joined = join_number(str(prev.value), w["text"])
                    g.cells[key] = Cell(joined or f"{prev.value} {w['text']}", prev.ref)
                else:
                    g.cells[key] = Cell(w["text"], SourceRef(
                        fname, page=pno, row=li + 1, col=k + 1, raw_text=w["text"]))
                    if cluster and re.fullmatch(r"[-+]?\d[\d,.]{0,16}", w["text"]):
                        g.scan_boxes[key] = w["x0"], w["top"], w["x1"], w["bottom"]
        else:
            t = " ".join(w["text"] for w in ws)
            g.cells[(r, 1)] = Cell(t, SourceRef(fname, page=pno, row=li + 1, col=1, raw_text=t))
    g.nrows, g.ncols = r, len(cols)
    return g
