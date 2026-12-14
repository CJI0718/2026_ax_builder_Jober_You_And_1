"""LLM이 고를 수 있는 '보기' — 같은 파일을 여러 방식으로 읽은 격자 (docs/22).

어떤 보기로 읽을지는 모델이 정한다. 보기마다 모든 셀은 원본 위치(SourceRef)를 가진다.
- grid:<시트>            기존 규칙 엔진이 쓰는 격자 (xlsx·csv·pdf 모두)
- pdftable:p<쪽>:t<번호>  pdfplumber가 괘선으로 찾은 표 (PDF만). 칸 하나 = 셀 하나라 쌓인 헤더도 열이 맞는다
이미지(render_page)는 구조를 눈으로 보는 용도일 뿐, 금액은 반드시 보기의 셀에서 온다.
"""
from __future__ import annotations

import base64
from copy import copy
import io
import os

from ..grid import Cell, Grid, content_key, drop_watermark, source_grids
from ..leave_table import payroll_grid
from ..schema import SourceRef

_CACHE: dict = {}


def views(path: str) -> dict[str, Grid]:
    key = content_key(path)
    if key in _CACHE:
        return _CACHE[key]
    out: dict[str, Grid] = {}
    for g in source_grids(path):
        if g.hidden_sheet:
            continue
        view = copy(payroll_grid(g))
        view.context = []
        out[f"grid:{g.sheet}"] = view
    if path.lower().endswith(".pdf"):
        out.update(_pdf_tables(path))
    _CACHE.clear() if len(_CACHE) > 10 else None
    _CACHE[key] = out
    return out


def _pdf_tables(path: str) -> dict[str, Grid]:
    import pdfplumber
    fname = os.path.basename(path)
    out = {}
    with pdfplumber.open(path) as pdf:
        for pno, page in enumerate(pdf.pages, 1):
            page = drop_watermark(page)
            for ti, t in enumerate(page.find_tables()):
                rows = t.extract()
                if not rows or len(rows) < 2:
                    continue
                vid = f"pdftable:p{pno}:t{ti}"
                g = Grid(fname, f"p{pno}표{ti + 1}", kind="pdf")
                for r, row in enumerate(rows, 1):
                    for c, v in enumerate(row, 1):
                        if v is None or str(v).strip() == "":
                            continue
                        v = str(v).strip()        # 줄바꿈은 남긴다 — 한 칸에 값이 여러 개일 수 있다 (layout.tokens)
                        g.cells[(r, c)] = Cell(v, SourceRef(fname, sheet=g.sheet, page=pno, row=r, col=c, raw_text=v))
                g.nrows, g.ncols = len(rows), max(len(x) for x in rows)
                top = t.bbox[1]
                lines = (page.crop((0, 0, page.width, top)).extract_text() or "").splitlines() if top > 1 else []
                foot = (page.crop((0, t.bbox[3], page.width, page.height)).extract_text() or "").splitlines() \
                    if t.bbox[3] < page.height - 1 else []
                g.context = [x.strip() for x in lines + foot if x.strip()]
                out[vid] = g
    return out


def describe(path: str) -> list[dict]:
    """보기 목록: id, 크기, 맨 위 몇 줄 미리보기."""
    res = []
    for vid, g in views(path).items():
        head = []
        for r in range(1, min(g.nrows, 3) + 1):
            head.append(" | ".join(str(v)[:18] for _, v in g.row_values(r))[:200])
        res.append({"view": vid, "rows": g.nrows, "cols": g.ncols, "context": g.context[:4], "head": head})
    return res


def show(path: str, view: str, r0: int = 1, r1: int = 30, c0: int = 1, c1: int = 40) -> str:
    g = views(path).get(view)
    if g is None:
        return f"없는 보기: {view}"
    return show_raw(g, view, r0, r1, c0, c1)


def show_raw(g, view: str, r0: int = 1, r1: int = 30, c0: int = 1, c1: int = 40) -> str:
    r1, c1 = min(r1, g.nrows, r0 + 59), min(c1, g.ncols)
    lines = [f"[{view}] {g.nrows}행×{g.ncols}열, 표시 {r0}-{r1}행 {c0}-{c1}열. 형식: 행번호: (열)값"]
    if g.context:
        lines.append("표 바깥 글자: " + " / ".join(g.context[:6]))
    for r in range(max(1, r0), r1 + 1):
        vals = [f"({c}){str(v).replace(chr(10), '⏎')[:60]}" for c, v in g.row_values(r) if c0 <= c <= c1]
        lines.append(f"{r}: " + "  ".join(vals))
    return "\n".join(lines)


def render_page(path: str, page: int, resolution: int = 90) -> str | None:
    """PDF 한 쪽 → PNG base64 (구조 파악용). PDF가 아니면 None."""
    if not path.lower().endswith(".pdf"):
        return None
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        if not 1 <= page <= len(pdf.pages):
            return None
        im = pdf.pages[page - 1].to_image(resolution=resolution).original
        buf = io.BytesIO()
        im.save(buf, format="PNG")
        return base64.b64encode(buf.getvalue()).decode()
