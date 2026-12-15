"""PDF 급여대장이 '지급표'와 '공제·이체표'로 나뉜 경우 (같은 쪽 위아래 또는 다음 쪽, 줄 순서가 다를 수 있음)
→ 사번으로 이어 한 사람 한 줄 표로 만든다. 별지 성과급표가 있으면 같은 사람 줄에 더한다.

예 (온기제과점 3·8·10·12월):
    사번 성명 기본급 식대 직책수당 연장수당 지급총액
    OB-01 류은서 3,350,000 180,000 250,000 81,380 3,861,380
    ...
    사번 성명 국민연금 건강보험 ... 공제총액 실지급액
    OB-01 류은서 176,220 133,370 ... 536,980 3,324,400

원칙
- 칸 값은 PDF 글자 그대로 옮긴다 (출처 = 쪽·줄·글자). 열은 머리글 글자 위치에 가장 가까운 것으로 정한다.
- 잇는 열쇠는 사번. 두 표의 사번 묶음이 같고, 같은 사번의 성명도 같을 때만 잇는다 (아니면 이 방식 포기 → 원래 읽기).
- '전월'로 시작하는 참고 열은 읽지 않는다 (이번 달 계산에 안 씀).
- 별지 성과급표: 성과급은 지급 항목, 그 표의 공제는 '성과급 ○○' 공제 항목으로 더하고,
  지급총액·공제총액·실지급액은 정기분 + 성과급분을 코드가 더한다 (출처에 두 칸 원래 값을 함께 남김).
"""
from __future__ import annotations

import re
from decimal import Decimal

from . import headers as H
from .grid import Cell, Grid
from .normalize import parse_amount
from .schema import SourceRef

_ID = re.compile(r"^[A-Za-z]{1,3}-?\d{2,6}$")
_NUM = re.compile(r"^\(?-?[\d,]+\)?$|^-$")


def _phrases(ws, gap=4.5):
    out = []
    for w in ws:
        if out and w["x0"] - out[-1]["x1"] <= gap:
            out[-1] = dict(out[-1], text=out[-1]["text"] + " " + w["text"], x1=w["x1"])
        else:
            out.append(dict(w))
    return out


def _is_header(ws):
    t = [w["text"] for w in ws]
    return ("사번" in t and ("성명" in t or "이름" in t) and len(t) >= 4
            and not any(_NUM.match(x) and x != "-" for x in t))


def _tables(fname, pages_lines):
    """[{page, title, heads:[(x중심, 글자)], rows:{사번: {글자: Cell}}, order:[사번], total:{글자: Cell}}]"""
    out = []
    for pno, lines in enumerate(pages_lines, 1):
        for i, ws in enumerate(lines):
            if not _is_header(ws):
                continue
            heads = [((p["x0"] + p["x1"]) / 2, p["text"]) for p in _phrases(ws)]
            title = " ".join(w["text"] for w in lines[i - 1]) if i else ""
            tb = {"page": pno, "line": i + 1, "title": title, "heads": [h for _, h in heads], "rows": {}, "order": [],
                  "names": {}, "total": {}}

            def put(li, row, store):
                for w in row:
                    cx = (w["x0"] + w["x1"]) / 2
                    k = min(range(len(heads)), key=lambda j: abs(heads[j][0] - cx))
                    lab = heads[k][1]
                    ref = SourceRef(fname, page=pno, row=li + 1, cell=f"p{pno} {li + 1}줄 '{lab}'", raw_text=w["text"])
                    if lab in store:                 # 같은 칸에 두 글자 (이름 띄어쓰기 등)
                        store[lab] = Cell(f"{store[lab].value} {w['text']}", store[lab].ref)
                    else:
                        store[lab] = Cell(w["text"], ref)

            for li in range(i + 1, len(lines)):
                row = lines[li]
                first = row[0]["text"]
                if _ID.match(first) and len(row) >= 3:
                    cells = {}
                    put(li, row, cells)
                    sid = first
                    if sid in tb["rows"]:
                        return None                  # 한 표에 같은 사번 두 줄 — 이 방식으로 읽지 않음
                    tb["rows"][sid] = cells
                    tb["order"].append(sid)
                    continue
                if H.TOTAL_ROW_RE.search(re.sub(r"\s", "", first)):
                    put(li, row, tb["total"])
                break
            if tb["rows"]:
                out.append(tb)
    return out


def _name(cells):
    c = cells.get("성명") or cells.get("이름")
    return str(c.value).strip() if c else None


def _kind(tb):
    roles = {(H.lookup(h) or (None,))[0] for h in tb["heads"]}
    if any(h in ("성과급", "상여", "상여금", "성과상여") for h in tb["heads"]) and H.GROSS not in roles:
        return "bonus"                               # 제목이 아니라 열 이름으로 판단 ('성과급 별지 참조' 같은 안내문에 속지 않게)
    if H.GROSS in roles and H.NET not in roles:
        return "pay"
    if H.NET in roles and H.GROSS not in roles:
        return "ded"
    return None


def build(fname, pages_lines):
    tabs = _tables(fname, pages_lines)
    if not tabs or len(tabs) < 2:
        return None, []
    kinds = [_kind(t) for t in tabs]
    if kinds.count("pay") != 1 or kinds.count("ded") != 1 or any(k is None for k in kinds):
        return None, []
    pay = tabs[kinds.index("pay")]
    ded = tabs[kinds.index("ded")]
    bonus = [t for t, k in zip(tabs, kinds) if k == "bonus"]
    if set(pay["rows"]) != set(ded["rows"]):
        return None, []
    for sid in pay["rows"]:
        if _name(pay["rows"][sid]) != _name(ded["rows"][sid]):
            return None, []
    for b in bonus:
        if not set(b["rows"]) <= set(pay["rows"]) or any(_name(b["rows"][s]) != _name(pay["rows"][s]) for s in b["rows"]):
            return None, []

    idl = ["사번", "성명"]
    skip = lambda h: h in idl or h == "이름" or h.startswith("전월")  # noqa: E731
    role = lambda h: (H.lookup(h) or (None,))[0]  # noqa: E731
    pay_items = [h for h in pay["heads"] if not skip(h) and role(h) not in (H.GROSS, H.DEDTOT, H.NET)]
    ded_items = [h for h in ded["heads"] if not skip(h) and role(h) not in (H.GROSS, H.DEDTOT, H.NET)]
    dropped = [h for t in (pay, ded) for h in t["heads"] if h.startswith("전월")]
    gross_h = next(h for h in pay["heads"] if role(h) == H.GROSS)
    dtot_h = next((h for h in ded["heads"] if role(h) == H.DEDTOT), None)
    net_h = next(h for h in ded["heads"] if role(h) == H.NET)
    b_pay, b_ded = [], []
    for b in bonus:
        for h in b["heads"]:
            if skip(h) or role(h) in (H.DEDTOT, H.NET):
                continue
            if h == "성과급" or "상여" in h or role(h) == H.PAY:
                b_pay.append((b, h, h))
            else:
                b_ded.append((b, h, f"성과급 {h}"))

    cols = idl + pay_items + [x[2] for x in b_pay] + ded_items + [x[2] for x in b_ded] + ["지급총액", "공제총액", "실지급액"]
    g = Grid(fname, f"지급표+공제표{'+성과급' if bonus else ''} → 직원별", kind="pdf")
    r = 0
    first_line = pay["line"] if pay["page"] == 1 else 1
    for li in range(first_line - 2):                 # 첫 표 머리글 위 글자 = 제목 (지급표 바로 위 표 제목 줄은 뺌)
        t = " ".join(w["text"] for w in pages_lines[0][li])
        r += 1
        g.cells[(r, 1)] = Cell(t, SourceRef(fname, page=1, row=li + 1, col=1, raw_text=t))
    hdr = lambda t: SourceRef(fname, page=pay["page"], cell="표 머리글", raw_text=t)  # noqa: E731
    gr, hr = r + 1, r + 2
    np_ = len(pay_items) + len(b_pay)
    g.cells[(gr, len(idl) + 1)] = Cell("지급", hdr("지급표"))
    g.cells[(gr, len(idl) + np_ + 1)] = Cell("공제", hdr("공제표"))
    g.cells[(gr, len(cols) - 2)] = Cell("합계", hdr("합계"))
    for j, c in enumerate(cols, 1):
        g.cells[(hr, j)] = Cell(c, hdr(c))

    def total(cells_list, label):
        """여러 칸을 더한 칸 (하나면 그 칸 그대로). 하나라도 못 읽으면 첫 칸만 (엔진이 검산에서 걸러냄)."""
        cl = [c for c in cells_list if c is not None]
        if len(cl) <= 1:
            return cl[0] if cl else None
        vals = [parse_amount(c.value).value for c in cl]
        if any(v is None for v in vals):
            return cl[0]
        raw = " + ".join(f"{c.ref.cell} {c.value}" for c in cl)
        return Cell(str(sum(vals, Decimal(0))), SourceRef(cl[0].ref.file, page=cl[0].ref.page, row=cl[0].ref.row,
                                                         cell=f"{label} 합산", raw_text=raw))

    notes = [f"PDF 지급표({pay['page']}쪽)와 공제표({ded['page']}쪽)를 사번으로 이어 읽음"]
    if bonus:
        notes.append("별지 성과급표를 같은 사번 줄에 더함 — 총액은 정기분 + 성과급분 (코드 합산, 출처에 두 칸)")
    if dropped:
        notes.append(f"참고용 열 {', '.join(dropped)}은(는) 읽지 않음")
    for i, sid in enumerate(pay["order"]):
        row = hr + 1 + i
        P, D = pay["rows"][sid], ded["rows"][sid]
        vals = {"사번": P.get("사번"), "성명": P.get("성명") or P.get("이름")}
        vals |= {h: P.get(h) for h in pay_items} | {h: D.get(h) for h in ded_items}
        bg, bd, bn = [], [], []
        for b, h, lab in b_pay:
            vals[lab] = b["rows"].get(sid, {}).get(h)
        for b, h, lab in b_ded:
            vals[lab] = b["rows"].get(sid, {}).get(h)
        for b in bonus:
            br = b["rows"].get(sid)
            if br:
                bg += [br.get(h) for _, h, _ in [x for x in b_pay if x[0] is b]]
                bd += [br.get(h) for h in b["heads"] if role(h) == H.DEDTOT]
                bn += [br.get(h) for h in b["heads"] if role(h) == H.NET]
        vals["지급총액"] = total([P.get(gross_h)] + bg, "지급총액")
        vals["공제총액"] = total([D.get(dtot_h) if dtot_h else None] + bd, "공제총액")
        vals["실지급액"] = total([D.get(net_h)] + bn, "실지급액")
        for j, c in enumerate(cols, 1):
            if vals.get(c) is not None:
                g.cells[(row, j)] = vals[c]
    g.nrows, g.ncols = hr + len(pay["order"]), len(cols)
    g.notes = notes
    return g, notes
