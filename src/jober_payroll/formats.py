"""엑셀·CSV·PDF 밖의 형식 → Grid (2026-11-30).

| 형식 | 읽는 법 | 원본 위치 표기 |
|---|---|---|
| .xls (옛 엑셀) | xlrd, 시트별 | 시트 · A1 |
| .docx (워드) | python-docx. 본문 순서대로 문단 = 한 칸짜리 줄, 표 = 칸 그대로 | 표N r행 c열 |
| .hwpx (한글 새 형식) | zip 안 Contents/section*.xml. 문단 = 한 줄, 표 칸은 cellAddr(행·열)대로 | 표N r행 c열 |
| .hwp (한글 5.0 바이너리) | olefile + zlib으로 BodyText 레코드를 직접 읽음. 표는 TABLE/LIST_HEADER 레코드의 행·열 주소대로 | 표N r행 c열 |
| .png .jpg .jpeg .tif .tiff .bmp (사진·스캔) | OCR → 단어 좌표 → PDF와 같은 줄·열 복원 | p1 r행 c열 (OCR) |

- 표가 여러 개면 한 격자 안에 위에서부터 차례로 놓는다 (표 사이에 빈 줄). 제목 문단(회사명·귀속월)이 표 위에 오도록.
- 병합 칸은 한 번만 넣는다 (금액이 두 번 잡히지 않게).
- 암호가 걸린 hwp, 배포용 hwp는 읽지 않고 이유를 알린다.
- 이 모듈은 한글(아래아한글) 프로그램이 없어도 동작한다 (순수 파이썬).
"""
from __future__ import annotations

import os
import re
import struct
import zipfile
import zlib

from .grid import Cell, Grid, _nonempty
from .schema import SourceRef

IMAGE_EXT = ("png", "jpg", "jpeg", "tif", "tiff", "bmp")


class Unreadable(ValueError):
    pass


_NESTED_ERROR = "겹친 표의 직원 범위를 구별하기 어려워요. 바깥 틀을 빼고 직원별 급여표만 저장해 주세요."


# ───────────────────────── 공통: 문단·표 목록 → 격자

class _Builder:
    def __init__(self, fname, sheet, kind):
        self.g = Grid(fname, sheet, kind=kind)
        self.r = 0
        self.tables = 0
        self.lines = {}
        self.paragraphs = {}

    def para(self, text):
        raw = text or ""
        text = re.sub(r"\s+", " ", text or "").strip()
        if not text:
            return
        self.r += 1
        self.paragraphs[self.r] = len(self.paragraphs) + 1
        if any(sep in raw for sep in ("\t", "|", "｜")):
            self.lines[self.r] = raw
        self.g.cells[(self.r, 1)] = Cell(text, SourceRef(self.g.file, sheet=self.g.sheet, cell=f"문단 {self.paragraphs[self.r]}행",
                                                         row=self.r, col=1, raw_text=text))

    def table(self, cells, *, nested=False, strikes=()):
        """cells: {(행0, 열0): 글자} — 0부터 시작. 빈 칸은 빠져도 된다."""
        if not cells:
            return
        self.tables += 1
        t = f"표{self.tables}" + (" 안쪽" if nested else "")
        if nested:
            self.g.print_layout = "nested"
        if self.r:
            self.r += 1                     # 표 앞 빈 줄
        base = self.r
        for (rr, cc), v in cells.items():
            v = re.sub(r"\s+", " ", v or "").strip()
            if not v:
                continue
            r, c = base + rr + 1, cc + 1
            self.g.cells[(r, c)] = Cell(v, SourceRef(self.g.file, sheet=self.g.sheet, cell=f"{t} {rr + 1}행 {cc + 1}열",
                                                     row=r, col=c, raw_text=v), strike=(rr, cc) in strikes)
        self.r = base + max(rr for rr, _ in cells) + 1

    def done(self):
        self.g.nrows = self.r
        self.g.ncols = max((c for _, c in self.g.cells), default=0)
        if self.lines:
            self._read_delimited()
        return self.g

    def documents(self):
        """급여 제목 아래의 단위·날짜 문단을 같은 구역으로 묶고 직원 머리글을 대조한다."""
        from bisect import bisect_right
        from dataclasses import replace
        from . import headers as H
        g = self.done()
        if len(self.paragraphs) < 2 or (self.tables < 2 and g.print_layout != "mixed"):
            return [g]
        starts = []
        title = None
        for r in self.paragraphs:
            if re.search(r"(급여|임금)\s*(대장|지급명세|명세)", str(g.get(r, 1))):
                title = r
            if title is None:
                continue
            # 표 앞에는 빈 줄이 하나 있다. 구분자가 있는 문단형 머리글은 바로 이어진다.
            if r+1 in self.paragraphs and (r+1, 2) not in g.cells:
                continue
            header = r+1 if r+1 in self.paragraphs else r+2
            fields = {H.lookup(v) for _, v in g.row_values(header)}
            if (H.ID, "성명") in fields and any(
                    f and (f[0] in (H.PAY, H.DED, H.GROSS, H.NET) or f == (H.ID, "생년월일")) for f in fields):
                starts.append(title)
            title = None
        if len(starts) < 2:
            return [g]
        # 표 번호와 문단 번호는 원본 기준이다. 직원의 행·열 인덱스만 구역 안에서 센다.
        sections = []
        for i, start in enumerate(starts):
            begin = start if i else 1
            end = starts[i+1] if i+1 < len(starts) else g.nrows+1
            part = Grid(g.file, f"문서 {i+1}구역", kind=g.kind, print_layout=g.print_layout,
                        nrows=end-begin, section_title=g.cell(start, 1).ref.cell)
            sections.append(part)
        for (r, c), cell in g.cells.items():
            i = max(0, bisect_right(starts, r)-1)
            part = sections[i]
            local = r-starts[i]+1 if i else r
            part.cells[local, c] = replace(cell, ref=replace(cell.ref, sheet=part.sheet, row=local))
            part.ncols = max(part.ncols, c)
        return sections

    def _read_delimited(self):
        """표와 섞여도 구분자가 있는 문단끼리만 읽는다. 순서와 모든 행의 칸 수를 대조한다."""
        from . import headers as H
        from .extract import _is_name, _norm_birth
        from .normalize import parse_amount, valid_birth
        from .sheets import pending_note

        for top, text in self.lines.items():
            delim = next((v for v in ("\t", "|", "｜") if 6 <= text.count(v) < 32), None)
            if not delim:
                continue
            heading = [s.strip() for s in text.split(delim)]
            fields = [H.lookup(s) for s in heading]
            if (None in fields or len(fields) != len(set(fields)) or (H.ID, "성명") not in fields
                    or (H.ID, "생년월일") not in fields
                    or {k for k, _ in fields} != {H.ID, H.PAY, H.DED, H.GROSS, H.DEDTOT, H.NET}
                    or sum(k == H.ID for k, _ in fields) != 2):
                continue
            if any(line.count(delim) >= 6 for r, line in self.lines.items() if r < top):
                raise Unreadable("문단 앞부분에 구분되지 않은 내역이 있어요. 항목명이 있는 표를 요청해 주세요.")
            name, birth = fields.index((H.ID, "성명")), fields.index((H.ID, "생년월일"))
            rows = {top: heading}
            data = 0
            for r in range(top + 1, self.r + 1):
                if r not in self.paragraphs:
                    if any(j > r and max(v.count(s) for s in ("\t", "|", "｜")) >= 6 for j, v in self.lines.items()):
                        raise Unreadable("문단형 급여표 사이에 다른 표가 있어요. 표별로 나누어 주세요.")
                    break
                line = self.lines.get(r, self.g.get(r, 1))
                values = [v.strip() for v in line.split(delim)]
                if r == self.r and pending_note(list(enumerate(values, 1))):
                    rows[r] = values
                    continue
                if values == heading and r < self.r and data:
                    rows[r] = values
                    continue
                if (len(values) != len(heading) or not _is_name(values[name])
                        or not valid_birth(_norm_birth(values[birth]) or "")
                        or any(parse_amount(v, dash_is_zero=True).value is None
                               for c, v in enumerate(values) if c not in (name, birth))):
                    raise Unreadable(f"문단 {self.paragraphs[r]}행에서 직원과 금액의 순서를 확인하기 어려워요. 칸이 나뉜 표를 요청해 주세요.")
                rows[r] = values
                data += 1
            if not data:
                raise Unreadable("문단의 항목명 다음에 직원별 금액이 없어요.")
            for r, values in rows.items():
                for c, v in enumerate(values, 1):
                    ref = SourceRef(self.g.file, sheet=self.g.sheet, row=r, col=c, raw_text=v,
                                    cell=f"문단 {self.paragraphs[r]}행 {c}열")
                    self.g.cells[r, c] = Cell(v, ref)
            self.g.ncols = max(self.g.ncols, len(heading))
            self.g.print_layout = "mixed" if self.tables else "paragraph"
            return


# ───────────────────────── .xls

def load_xls(path):
    import xlrd
    fname = os.path.basename(path)
    book = xlrd.open_workbook(path)
    grids = []
    for sh in book.sheets():
        if getattr(sh, "visibility", 0):
            grids.append(Grid(fname, sh.name, kind="xlsx", hidden_sheet=True))
            continue
        g = Grid(fname, sh.name, kind="xlsx", nrows=sh.nrows, ncols=sh.ncols)
        for r in range(sh.nrows):
            for c in range(sh.ncols):
                v = sh.cell_value(r, c)
                if isinstance(v, float) and v.is_integer():
                    v = int(v)
                if _nonempty(v):
                    coord = f"{xlrd.formula.colname(c)}{r + 1}"
                    g.cells[(r + 1, c + 1)] = Cell(v, SourceRef(fname, sheet=sh.name, cell=coord, row=r + 1, col=c + 1))
        grids.append(g)
    return grids


# ───────────────────────── .docx

def _word_marks(body):
    """확정 전 변경·숨김 내용은 읽지 않고, 본문에 직접 지정한 취소선은 표의 원본 칸에 연결한다."""
    from docx.oxml.ns import qn
    revisions = ("ins", "del", "moveFrom", "moveTo", "delText", "cellIns", "cellDel")
    if next(body.iter(*(qn("w:"+name) for name in revisions)), None) is not None:
        raise Unreadable("Word 변경 내용이 남아 있어요. 작성처에서 변경 사항을 검토하고 확정한 사본을 요청해 주세요.")
    strikes = set()
    for mark in body.iter(qn("w:vanish"), qn("w:strike"), qn("w:dstrike")):
        if mark.get(qn("w:val"), "1").lower() in ("0", "off", "false"):
            continue
        run = next(mark.iterancestors(qn("w:r")), None)
        if run is None or not any((t.text or "").strip() for t in run.iter(qn("w:t"))):
            continue
        if mark.tag == qn("w:vanish"):
            raise Unreadable("Word 본문에 숨김 글자가 있어요. 표시되는 직원과 금액만 남긴 최종본을 요청해 주세요.")
        cell = next(run.iterancestors(qn("w:tc")), None)
        if cell is None:
            raise Unreadable("Word 문단에 취소선이 있어요. 최종 내역만 남긴 사본을 요청해 주세요.")
        strikes.add(cell)
    return strikes


def load_docx(path):
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    fname = os.path.basename(path)
    doc = docx.Document(path)
    marked = _word_marks(doc.element.body)
    b = _Builder(fname, "문서", "docx")
    for el in doc.element.body.iterchildren():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "p":
            b.para(Paragraph(el, doc).text)
        elif tag == "tbl":
            tbl = Table(el, doc)
            nested = list(el.iterdescendants(el.tag))
            if nested:
                if (len(nested) != 1 or len(tbl.rows) != 1 or len(tbl.rows[0].cells) != 1
                        or tbl.cell(0, 0).text.strip()):
                    raise Unreadable(_NESTED_ERROR)
                tbl = Table(nested[0], doc)
            cells, seen, strikes = {}, set(), set()
            for ri, row in enumerate(tbl.rows):
                for ci, cell in enumerate(row.cells, start=getattr(row, "grid_cols_before", 0)):
                    # 병합 칸은 처음 한 번만. id()가 아니라 요소 자체를 담는다 (임시 객체 id는 재사용돼 일반 칸을 빠뜨렸음)
                    if cell._tc in seen:
                        continue
                    seen.add(cell._tc)
                    cells[(ri, ci)] = cell.text
                    if cell._tc in marked:
                        strikes.add((ri, ci))
            b.table(cells, nested=bool(nested), strikes=strikes)
    for s in doc.sections:                           # 머리말에 회사명이 있는 양식
        for p in s.header.paragraphs:
            b.para(p.text)
    return b.documents()


# ───────────────────────── .hwpx

_HP = "{http://www.hancom.co.kr/hwpml/2011/paragraph}"


def load_hwpx(path):
    from lxml import etree
    fname = os.path.basename(path)
    b = _Builder(fname, "문서", "hwpx")
    with zipfile.ZipFile(path) as z:
        struck = set()
        if "Contents/header.xml" in z.namelist():
            header = etree.fromstring(z.read("Contents/header.xml"))
            struck = {style.get("id") for style in header.iter("{*}charPr") if style.get("id") is not None
                      and any(v.get("shape", "NONE").upper() != "NONE" for v in style.findall("{*}strikeout"))}
        secs = sorted((n for n in z.namelist() if re.match(r"Contents/section\d+\.xml$", n)),
                      key=lambda n: int(re.search(r"(\d+)", n.rsplit("/", 1)[-1]).group(1)))
        if not secs:
            raise Unreadable("hwpx 안에 본문(section)이 없어요")
        for n in secs:
            root = etree.fromstring(z.read(n))
            for p in root.iterchildren(_HP + "p"):
                _hwpx_para(p, b, struck)
    return b.documents()


def _hwpx_text(el):
    # hp:lineBreak 뒤의 '월일', '총액' 등은 hp:t.text가 아니라 자식 노드의 tail에 있다.
    # 제어 문자 앞뒤의 숫자가 이어져 새 숫자가 되지 않게 공백으로 구분한다.
    chunks = []
    for t in el.iter(_HP + "t"):
        chunks.append(t.text or "")
        for child in t:
            chunks.append(("\t" if child.tag == _HP + "tab" else " ") + (child.tail or ""))
    return "".join(chunks)


def _hwpx_para(p, b, struck=()):
    marked = set()
    if struck:
        for run in p.iter(_HP+"run"):
            if run.get("charPrIDRef") not in struck or not any(_hwpx_text(t).strip() for t in run.findall(_HP+"t")):
                continue
            cell = next(run.iterancestors(_HP+"tc"), None)
            if cell is None:
                raise Unreadable("한글 문단에 취소선이 있어요. 최종 내역만 남긴 사본을 요청해 주세요.")
            marked.add(cell)
    own = []
    for node in p.iter():
        if node.tag == _HP + "tbl":
            continue
        if node.tag == _HP + "t" and not any(a.tag == _HP + "tbl" for a in node.iterancestors()):
            own.append(_hwpx_text(node))
    b.para("".join(own))
    for tbl in p.iter(_HP + "tbl"):
        if any(a.tag == _HP + "tbl" for a in tbl.iterancestors()):
            continue
        nested = list(tbl.iterdescendants(_HP + "tbl"))
        if nested:
            if (len(nested) != 1 or tbl.get("rowCnt") != "1" or tbl.get("colCnt") != "1"
                    or any(_hwpx_text(t).strip() for t in tbl.iter(_HP + "t")
                           if next(t.iterancestors(_HP + "tbl")) is tbl)):
                raise Unreadable(_NESTED_ERROR)
            tbl = nested[0]
        cells, strikes = {}, set()
        for tc in tbl.iter(_HP + "tc"):
            if next((a for a in tc.iterancestors(_HP + "tbl")), None) is not tbl:
                continue
            addr = tc.find(_HP + "cellAddr")
            if addr is None:
                continue
            sub = tc.find(_HP + "subList")
            pos = int(addr.get("rowAddr")), int(addr.get("colAddr"))
            if tc in marked:
                strikes.add(pos)
            cells[pos] = " ".join(
                _hwpx_text(pp) for pp in (sub.iterchildren(_HP + "p") if sub is not None else []))
        b.table(cells, nested=bool(nested), strikes=strikes)


# ───────────────────────── .hwp (한글 5.0 바이너리)

_T_PARA_TEXT, _T_LIST_HEADER, _T_TABLE = 67, 72, 77
_T_CHAR_SHAPE, _T_PARA_CHAR_SHAPE = 21, 68
_CHAR_CTRL = {0, 10, 13} | set(range(24, 32))      # 1글자짜리 제어 문자 (줄바꿈 등)


def _records(data):
    i, n = 0, len(data)
    while i + 4 <= n:
        h = struct.unpack_from("<I", data, i)[0]
        tag, level, size = h & 0x3FF, (h >> 10) & 0x3FF, (h >> 20) & 0xFFF
        i += 4
        if size == 0xFFF:
            size = struct.unpack_from("<I", data, i)[0]
            i += 4
        yield tag, level, data[i:i + size]
        i += size


def _para_text(payload):
    out, i, n = [], 0, len(payload) // 2
    while i < n:
        ch = struct.unpack_from("<H", payload, i * 2)[0]
        if ch < 32:
            if ch in _CHAR_CTRL:
                out.append(" " if ch in (10, 13) else "")
                i += 1
            else:
                if ch == 9:
                    out.append("\t")
                i += 8                               # 인라인·확장 제어 문자는 8글자 길이
            continue
        out.append(chr(ch))
        i += 1
    return "".join(out)


def _hwp_strikes(data):
    """HWP 5.0 문서 정보의 글자 모양 순번. 가운데 선을 사용한 취소선과 모양 지정 취소선을 구별한다."""
    found = set()
    shapes = (v for tag, _, v in _records(data) if tag == _T_CHAR_SHAPE)
    for i, shape in enumerate(shapes):
        if len(shape) >= 50:
            flags = struct.unpack_from("<I", shape, 46)[0]
            if (flags >> 18) & 7 and ((flags >> 2) & 3 == 2 or (flags >> 26) & 15):
                found.add(i)
    return found


def load_hwp(path):
    import olefile
    fname = os.path.basename(path)
    if not olefile.isOleFile(path):
        raise Unreadable("한글 5.0 형식(.hwp)이 아니에요 (예전 3.0 형식이면 한글에서 다른 이름으로 저장해 주세요)")
    ole = olefile.OleFileIO(path)
    try:
        flags = struct.unpack_from("<I", ole.openstream("FileHeader").read(), 36)[0]
        if flags & 0x02:
            raise Unreadable("암호가 걸린 한글 파일이에요")
        if flags & 0x04:
            raise Unreadable("배포용 한글 파일이라 내용을 읽을 수 없어요 (원본 파일을 요청하세요)")
        compressed = bool(flags & 0x01)
        struck = set()
        if ole.exists("DocInfo"):
            info = ole.openstream("DocInfo").read()
            struck = _hwp_strikes(zlib.decompress(info, -15) if compressed else info)
        secs = sorted((e for e in ole.listdir() if len(e) == 2 and e[0] == "BodyText" and e[1].startswith("Section")),
                      key=lambda e: int(e[1][7:]))
        b = _Builder(fname, "문서", "hwp")
        for e in secs:
            raw = ole.openstream(e).read()
            data = zlib.decompress(raw, -15) if compressed else raw
            _hwp_section(data, b, struck)
        return b.documents()
    finally:
        ole.close()


def _cell_addr(payload, nrows, ncols):
    """LIST_HEADER(셀) → (행, 열). 문서마다 앞부분 길이가 6 또는 8바이트라 둘 다 보고 표 크기 안에 드는 쪽."""
    for off in (8, 6):
        if len(payload) >= off + 4:
            col, row = struct.unpack_from("<HH", payload, off)
            if row < max(nrows, 1) and col < max(ncols, 1):
                return row, col
    return None


def _hwp_section(data, b, struck=()):
    stack = []
    paragraph = b""

    def finish_table():
        table = stack.pop()
        if stack:
            stack[-1]["inner"] = table
        elif "inner" in table:
            if any(v.strip() for v in table["cells"].values()):
                raise Unreadable(_NESTED_ERROR)
            b.table(table["inner"]["cells"], nested=True, strikes=table["inner"]["strikes"])
        else:
            b.table(table["cells"], strikes=table["strikes"])

    for tag, level, payload in _records(data):
        while stack and level < stack[-1]["level"]:
            finish_table()
        table = stack[-1] if stack else None
        if tag == _T_TABLE:
            if table and (len(stack) > 1 or "inner" in table or table["nrows"] != 1 or table["ncols"] != 1):
                raise Unreadable(_NESTED_ERROR)
            nrows, ncols = struct.unpack_from("<HH", payload, 4) if len(payload) >= 8 else (0, 0)
            stack.append({"level": level, "nrows": nrows, "ncols": ncols, "cells": {}, "cur": None, "strikes": set()})
        elif tag == _T_LIST_HEADER and table is not None and level == table["level"]:
            addr = _cell_addr(payload, table["nrows"], table["ncols"])
            table["cur"] = addr
            if addr is not None:
                table["cells"].setdefault(addr, "")
        elif tag == _T_PARA_TEXT:
            paragraph = payload
            t = _para_text(payload)
            if table is not None and level > table["level"]:
                if table["cur"] is not None:
                    prev = table["cells"].get(table["cur"], "")
                    table["cells"][table["cur"]] = (prev + " " + t).strip()
            elif table is None:
                b.para(t)
        elif tag == _T_PARA_CHAR_SHAPE and struck and paragraph:
            # UTF-16 단위의 시작 위치와 글자 모양 번호. 빈 줄·문단 끝에만 지정된 모양은 제외한다.
            spans = list(struct.iter_unpack("<II", payload))
            for (start, shape), (end, _) in zip(spans, spans[1:] + [(len(paragraph)//2, 0)]):
                if shape not in struck or not _para_text(paragraph[start*2:end*2]).strip():
                    continue
                if table is None or table["cur"] is None:
                    raise Unreadable("한글 문단에 취소선이 있어요. 최종 내역만 남긴 사본을 요청해 주세요.")
                table["strikes"].add(table["cur"])
            paragraph = b""
    while stack:
        finish_table()


# ───────────────────────── 사진·스캔 (OCR)

def load_image(path):
    from PIL import Image
    from .grid import ocr_grid, retry_table, with_ruled
    fname = os.path.basename(path)
    grids = []
    with Image.open(path) as im:
        frames = getattr(im, "n_frames", 1)
    if frames == 1:
        one = with_ruled(retry_table(ocr_grid(fname, 1, path), 1, path), fname, 1, path)
        return list(getattr(one, "ruled", None) or [one])
    import tempfile
    with Image.open(path) as im:                     # 여러 쪽 TIFF
        for k in range(frames):
            im.seek(k)
            fd, tmp = tempfile.mkstemp(suffix=".png"); os.close(fd)
            im.convert("RGB").save(tmp)
            try:
                one = with_ruled(retry_table(ocr_grid(fname, k + 1, tmp), k + 1, tmp), fname, k + 1, tmp)
                grids.extend(getattr(one, "ruled", None) or [one])
            finally:
                os.remove(tmp)
    return grids
