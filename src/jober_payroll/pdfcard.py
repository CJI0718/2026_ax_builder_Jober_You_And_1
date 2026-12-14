"""PDF 개인별 명세서 카드 (한 쪽에 여러 명, 좌우로 나란히) → 한 사람 한 줄 표로 펼친다.

예 (팀원 시험 2차 05 노을빛연구소):
    장시은 R-302 제작팀 / 원본          신윤성 R-304 운영팀 / 원본
    지급 내역      공제 내역            지급 내역      공제 내역
    기본급 3,680,000  사회보험 295,760   기본급 3,100,000  사회보험 284,100
    ...
    지급총액 4,140,000 공제총액 354,060  ...
    차인지급액 3,785,940                 차인지급액 3,136,480

원칙
- 카드 경계는 '지급 내역' 글자의 x 위치로 나눈다. 카드 안에서 '공제 내역' x 위치보다 왼쪽 라벨은 지급, 오른쪽은 공제.
- 금액은 PDF 글자 그대로 옮긴다 (출처 = 쪽·줄·글자 위치). '-'는 엔진 규칙대로(0으로 읽고 검산이 맞을 때만 확정).
- 같은 사번 카드가 '재출력·재발급·사본'으로 또 나오면: 모든 금액이 같을 때만 한 번만 읽고 메모를 남긴다.
  금액이 다르면 둘 다 남겨 엔진이 중복으로 보류하게 한다 (어느 쪽이 맞는지 사람이 정한다).
"""
from __future__ import annotations

import re

from .grid import Cell, Grid, _NUMTOK
from .schema import SourceRef

_ID = re.compile(r"^[A-Za-z]{1,3}-?\d{2,6}$")
_NAME = re.compile(r"^[가-힣]{2,5}$")
_DEPT = re.compile(r"(팀|부|과|실|센터|본부|매장|지점)$")
_COPY = re.compile(r"재출력|재발급|사본|재교부")
_AMT = re.compile(r"^\(?-?[\d,]+\)?$|^-$")


def _sections(lines):
    """'지급 내역 … 공제 내역' 줄들 → [(줄 번호, [(지급x, 공제x), ...])]"""
    out = []
    for i, ws in enumerate(lines):
        t = [w["text"] for w in ws]
        pays = [ws[j]["x0"] for j in range(len(ws) - 1) if t[j] == "지급" and t[j + 1] == "내역"]
        deds = [ws[j]["x0"] for j in range(len(ws) - 1) if t[j] == "공제" and t[j + 1] == "내역"]
        if pays and len(pays) == len(deds) and all(p < d for p, d in zip(pays, deds)):
            out.append((i, list(zip(pays, deds))))
    return out


def looks_card_pages(pages_lines) -> bool:
    return any(_sections(lines) for lines in pages_lines) and \
        sum(len(c) for lines in pages_lines for _, c in _sections(lines)) >= 2


def _in(w, lo, hi):
    cx = (w["x0"] + w["x1"]) / 2
    return lo - 4 <= w["x0"] and cx < hi


def _cards_on_page(fname, pno, lines):
    secs = _sections(lines)
    cards = []
    for si, (i, spans) in enumerate(secs):
        stop = secs[si + 1][0] - 1 if si + 1 < len(secs) else len(lines)
        for k, (px, dx) in enumerate(spans):
            hi = spans[k + 1][0] - 4 if k + 1 < len(spans) else 1e9
            head, hl = [], i - 1                     # 이름·사번 줄: 바로 위 3줄 안에서 사번 모양 글자가 있는 줄 ('재발급 기록' 같은 줄은 건너뜀)
            copy = False
            for li in range(i - 1, max(i - 4, -1), -1):
                ws = [w for w in lines[li] if _in(w, px, hi)]
                copy = copy or any(_COPY.search(w["text"]) for w in ws)
                if any(_ID.match(w["text"]) for w in ws):
                    head, hl = ws, li
                    break
            ref = lambda w, li: SourceRef(fname, page=pno, row=li + 1, cell=f"p{pno} {li + 1}줄", raw_text=w["text"])  # noqa: E731
            card = {"id": None, "name": None, "dept": None, "copy": copy, "pay": [], "ded": [], "tot": {},
                    "src": f"p{pno} {i}줄"}
            for w in head:
                t = w["text"]
                if _ID.match(t) and not card["id"]:
                    card["id"] = Cell(t, ref(w, hl))
                elif _NAME.match(t) and not card["name"] and not _COPY.search(t) and t not in ("원본",):
                    card["name"] = Cell(t, ref(w, hl))
                elif _DEPT.search(t) and not card["dept"]:
                    card["dept"] = Cell(t, ref(w, hl))
                if _COPY.search(t):
                    card["copy"] = True
            last_seen = None
            for li in range(i + 1, stop):
                ws = [w for w in lines[li] if _in(w, px, hi)]
                j = 0
                while j < len(ws):
                    w = ws[j]
                    if _AMT.match(w["text"]) or j + 1 >= len(ws) or not _AMT.match(ws[j + 1]["text"]):
                        j += 1
                        continue
                    lab, val = w["text"], ws[j + 1]
                    cell = Cell(val["text"], SourceRef(fname, page=pno, row=li + 1, cell=f"p{pno} {li + 1}줄 '{lab}'",
                                                       raw_text=val["text"]))
                    if lab in ("지급총액", "공제총액", "차인지급액", "실지급액", "실수령액"):
                        card["tot"][lab] = cell
                    else:
                        (card["pay"] if w["x0"] < dx - 4 else card["ded"]).append((lab, cell))
                    last_seen = lab
                    j += 2
                if last_seen in ("차인지급액", "실지급액", "실수령액"):
                    break
            if card["name"] and (card["pay"] or card["ded"]):
                cards.append(card)
    return cards


def build(fname, pages_lines):
    """여러 쪽의 카드 → 한 격자 (제목 줄 + 2단 머리글 + 한 사람 한 줄). 반환: (격자, 메모) 또는 (None, [])."""
    cards, title = [], []
    for pno, lines in enumerate(pages_lines, 1):
        cs = _cards_on_page(fname, pno, lines)
        if pno == 1 and cs:
            first = _sections(lines)[0][0] - 1
            for li in range(max(first, 0)):
                t = " ".join(w["text"] for w in lines[li])
                title.append(Cell(t, SourceRef(fname, page=1, row=li + 1, col=1, raw_text=t)))
        cards += cs
    if len(cards) < 2:
        return None, []
    notes, kept, seen = [], [], {}
    sig = lambda c: (tuple((l, x.value) for l, x in c["pay"]), tuple((l, x.value) for l, x in c["ded"]),  # noqa: E731
                     tuple(sorted((k, v.value) for k, v in c["tot"].items())))
    for c in cards:
        key = c["id"].value if c["id"] else None
        if c["copy"] and key in seen:
            if sig(seen[key]) == sig(c):
                notes.append(f"{c['name'].value}({key}) 재출력 카드({c['src']})는 원본과 금액이 모두 같아 한 번만 읽음")
                continue
            notes.append(f"{c['name'].value}({key}) 재출력 카드({c['src']})의 금액이 원본과 다름 — 둘 다 남김")
        if key:
            seen.setdefault(key, c)
        kept.append(c)

    pay_items, ded_items = [], []
    for c in kept:
        for lab, _ in c["pay"]:
            if lab not in pay_items:
                pay_items.append(lab)
        for lab, _ in c["ded"]:
            if lab not in ded_items:
                ded_items.append(lab)
    tots = [t for t in ("지급총액", "공제총액", "차인지급액", "실지급액", "실수령액") if any(t in c["tot"] for c in kept)]
    ids = ["사번", "성명", "부서"]
    cols = ids + pay_items + ded_items + tots
    g = Grid(fname, f"카드 {len(cards)}장 → 직원별", kind="pdf")
    r = 0
    for t in title:
        r += 1
        g.cells[(r, 1)] = t
    hdr_ref = lambda t: SourceRef(fname, page=1, cell="카드 라벨", raw_text=t)  # noqa: E731
    gr, hr = r + 1, r + 2
    g.cells[(gr, len(ids) + 1)] = Cell("지급", hdr_ref("지급 내역"))
    g.cells[(gr, len(ids) + len(pay_items) + 1)] = Cell("공제", hdr_ref("공제 내역"))
    for j, nm in enumerate(cols, 1):
        g.cells[(hr, j)] = Cell(nm, hdr_ref(nm))
    for i, c in enumerate(kept):
        row = hr + 1 + i
        for j, k in enumerate(("id", "name", "dept"), 1):
            if c[k] is not None:
                g.cells[(row, j)] = c[k]
        vals = dict(c["pay"]) | {f"공제:{l}": x for l, x in c["ded"]} | c["tot"]
        for j, nm in enumerate(cols[len(ids):], len(ids) + 1):
            key = f"공제:{nm}" if nm in ded_items and nm not in dict(c["pay"]) and j > len(ids) + len(pay_items) else nm
            if key in vals:
                g.cells[(row, j)] = vals[key]
    g.nrows, g.ncols = hr + len(kept), len(cols)
    notes.insert(0, f"PDF 개인별 명세서 카드 {len(cards)}장을 직원별 표로 펼쳐 읽음 (금액은 PDF 글자 그대로)")
    g.notes = notes
    return g, notes
