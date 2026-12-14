"""전표·원장형 급여 자료 (한 줄 = 한 사람의 한 항목) → 한 줄에 한 사람인 표로 펼친다.

예 (팀원 시험 2차 02 여울공방):
    전표,상태,개인코드,성명,소속,분류,항목,금액,내역
    BL-001,확정,W0059,임재현,영업팀,지급,기본급,2640000,
    BL-022,확정,W0059,임재현,영업팀,공제,사회보험,345400,

원칙
- 금액은 원본 칸을 그대로 옮긴다 (출처 = 원래 칸). 같은 사람·같은 항목이 여러 줄이면 더하고,
  출처에 줄마다 원래 값을 남긴다 (예: "BL-013 32100 + BL-014 66500").
- '상태' 열이 있으면 확정(또는 빈칸)인 줄만 쓴다. 취소·임시·보류 줄은 빼고 몇 줄 뺐는지 남긴다.
- 지급/공제는 '분류' 열이 있으면 그 값으로, 없으면 항목 이름 사전으로 정한다. 둘 다 모르면 펼치지 않는다.
- 펼친 표 위에 '지급'·'공제' 묶음 줄을 두어 기존 2단 헤더 규칙(extract._coldef)으로 읽게 한다.
  원본 제목 줄(회사·귀속·지급일)은 그대로 위에 둔다.
"""
from __future__ import annotations

from decimal import Decimal

from . import headers as H
from .grid import Cell, Grid
from .normalize import parse_amount
from .schema import SourceRef

ITEM_HEADS = {"항목", "항목명", "급여항목", "지급공제항목", "계정", "계정과목", "수당공제항목", "내역항목"}
AMOUNT_HEADS = {"금액", "금액원", "지급공제액", "발생금액", "금액(원)"}
CLASS_HEADS = {"분류", "구분", "지급공제", "지급/공제", "유형", "지급공제구분"}
STATUS_HEADS = {"상태", "전표상태", "처리상태", "결재상태"}
OK_STATUS = {"확정", "완료", "승인", "마감", "정상"}
PAY_WORDS = {"지급", "수당", "급여", "지급항목"}
DED_WORDS = {"공제", "공제항목"}


def _n(v):
    return H.norm(v) if isinstance(v, str) else ""


def find(g: Grid):
    """원장형이면 (머리글 행, {역할: 열}) — 아니면 None."""
    if g.transposed:
        return None
    for r in range(1, min(g.nrows, 12) + 1):
        cols = {}
        for c, v in g.row_values(r):
            t = _n(v)
            hit = H.lookup(v) if isinstance(v, str) else None
            if hit and hit[1] == "성명" and "name" not in cols:
                cols["name"] = c
            elif hit and hit[0] == H.ID and hit[1] in ("사번", "부서", "생년월일") and hit[1] not in cols:
                cols[hit[1]] = c
            elif t in ITEM_HEADS:
                cols["item"] = c
            elif t in AMOUNT_HEADS:
                cols["amount"] = c
            elif t in CLASS_HEADS:
                cols["class"] = c
            elif t in STATUS_HEADS:
                cols["status"] = c
        if not {"name", "item", "amount"} <= set(cols):
            continue
        names = [g.get(x, cols["name"]) for x in range(r + 1, g.nrows + 1) if isinstance(g.get(x, cols["name"]), str)]
        if len(names) >= 4 and len(set(names)) * 2 <= len(names):       # 같은 사람이 여러 줄 — 원장형
            return r, cols
    return None


def pivot(g: Grid, h: int, cols: dict) -> tuple[Grid, list[str]]:
    """원장 → 한 사람 한 줄 격자. 반환: (새 격자, 메모 목록)."""
    notes, dropped = [], []
    people, items = {}, {}          # 사람 키 → {열 이름: [(Cell, 원본 행)]}, 항목 → 지급/공제
    order_p, order_i = [], []
    controls = {}                   # 역할 → (Cell, 행, 원본 글자)
    for r in range(h + 1, g.nrows + 1):
        name = g.get(r, cols["name"])
        item = g.get(r, cols["item"])
        amt = g.cell(r, cols["amount"])
        if (not isinstance(name, str) or not name.strip()) and isinstance(item, str) and amt is not None:
            role = _control_role(item)
            if role and parse_amount(amt.value).value is not None:
                controls[role] = (amt, r, item)         # 원장 끝 대조값 (예: '차인지급계 21636500')
            continue
        if not isinstance(name, str) or not name.strip() or not isinstance(item, str) or amt is None:
            continue
        if "status" in cols:
            st = _n(g.get(r, cols["status"]))
            if st and st not in OK_STATUS:
                dropped.append(f"{r}행({g.get(r, cols['status'])})")
                continue
        cls = _n(g.get(r, cols["class"])) if "class" in cols else ""
        kind = H.PAY if cls in PAY_WORDS else H.DED if cls in DED_WORDS else None
        if kind is None:
            hit = H.lookup(item)
            kind = hit[0] if hit and hit[0] in (H.PAY, H.DED) else None
        if kind is None:
            return None, [f"{r}행 항목 '{item}'이 지급인지 공제인지 몰라 원장으로 펼치지 않음"]
        key = (g.get(r, cols["사번"]) if "사번" in cols else None) or name.strip()
        if key not in people:
            people[key] = {"_id": {k: g.cell(r, cols[k]) for k in ("사번", "name", "부서", "생년월일") if k in cols}}
            order_p.append(key)
        it = item.strip()
        if it not in items:
            items[it] = kind
            order_i.append(it)
        elif items[it] != kind:
            return None, [f"항목 '{it}'이 지급과 공제에 다 나와 원장으로 펼치지 않음"]
        people[key].setdefault(it, []).append((amt, r))
    if not people:
        return None, []
    if dropped:
        notes.append(f"확정이 아닌 전표 {len(dropped)}줄은 읽지 않음: " + ", ".join(dropped[:6]))

    pay = [i for i in order_i if items[i] == H.PAY]
    ded = [i for i in order_i if items[i] == H.DED]
    idk = [k for k in ("사번", "name", "부서", "생년월일") if k in cols]
    out = Grid(g.file, f"{g.sheet or ''} (전표 {sum(len(v) for p in people.values() for k, v in p.items() if k != '_id')}줄 → 직원별)".strip(),
               kind=g.kind, hidden_rows=set())
    for (r, c), cell in g.cells.items():           # 원본 제목 줄은 그대로
        if r < h:
            out.cells[(r, c)] = cell
    gr, hr = h, h + 1
    head = [g.cell(h, cols[k]) for k in idk] + [None] * (len(pay) + len(ded))
    for j, cell in enumerate(head, 1):
        if cell is not None:
            out.cells[(hr, j)] = cell
    base = len(idk)
    ref = lambda t: SourceRef(g.file, sheet=g.sheet, cell=f"{h}행 (원장 머리글)", row=h, raw_text=t)  # noqa: E731
    if pay:
        out.cells[(gr, base + 1)] = Cell("지급", ref("분류=지급"))
    if ded:
        out.cells[(gr, base + len(pay) + 1)] = Cell("공제", ref("분류=공제"))
    for j, it in enumerate(pay + ded, base + 1):
        out.cells[(hr, j)] = Cell(it, ref(f"항목={it}"))
    for i, key in enumerate(order_p):
        row = hr + 1 + i
        p = people[key]
        for j, k in enumerate(idk, 1):
            if p["_id"].get(k) is not None:
                out.cells[(row, j)] = p["_id"][k]
        for j, it in enumerate(pay + ded, base + 1):
            lines = p.get(it)
            if not lines:
                continue
            if len(lines) == 1:
                out.cells[(row, j)] = lines[0][0]
                continue
            vals = [parse_amount(c.value).value for c, _ in lines]
            if any(v is None for v in vals):
                out.cells[(row, j)] = lines[0][0]
                notes.append(f"{key} '{it}' 여러 줄 중 읽지 못한 금액이 있어 첫 줄만 씀")
                continue
            tot = sum(vals, Decimal(0))
            first = lines[0][0].ref
            raw = " + ".join(f"{r}행 {c.value}" for c, r in lines)
            out.cells[(row, j)] = Cell(str(tot), SourceRef(first.file, sheet=first.sheet, cell=" + ".join(f"{r}행" for _, r in lines),
                                                          row=first.row, col=first.col, raw_text=raw))
    out.nrows = hr + len(order_p)
    out.ncols = max(g.ncols, base + len(pay) + len(ded))
    _add_totals(g, out, people, order_p, pay, ded, base, hr, controls, notes)
    return out, notes


def _control_role(text):
    """원장 끝 대조 줄의 이름 → 역할. '차인지급계'·'실지급 합계'처럼 합계 낱말이 붙은 것도."""
    hit = H.lookup(text)
    if hit and hit[0] in (H.GROSS, H.DEDTOT, H.NET):
        return hit[0]
    t = H.norm(text)
    for suf in ("합계", "총계", "계"):
        if t.endswith(suf) and len(t) > len(suf):
            hit = H.lookup(t[: -len(suf)])
            if hit and hit[0] in (H.GROSS, H.DEDTOT, H.NET):
                return hit[0]
            if hit and hit[0] == H.NET or t[: -len(suf)] in ("차인지급", "실지급", "실수령"):
                return H.NET
    return None


def _sum(p, its):
    tot = Decimal(0)
    for it in its:
        for c, _ in p.get(it, []):
            v = parse_amount(c.value).value
            if v is None:
                return None
            tot += v
    return tot


def _add_totals(g, out, people, order_p, pay, ded, base, hr, controls, notes):
    """원장에 총액 열이 없을 때: 사람마다 항목을 더해 지급총액·공제총액·실지급액 열을 만든다.
    원장 끝 대조값(차인지급계 등)이 있고 모든 사람 합이 그 값과 같을 때만 — 없거나 다르면 만들지 않는다(엔진이 보류)."""
    if not controls:
        notes.append("원장에 총액·대조값이 없어 지급총액을 만들지 않음")
        return
    sums = {}
    for key in order_p:
        a, b = _sum(people[key], pay), _sum(people[key], ded)
        if a is None or b is None:
            return
        sums[key] = (a, b, a - b)
    col = {H.GROSS: 0, H.DEDTOT: 1, H.NET: 2}
    for role, (cell, r, text) in controls.items():
        want = parse_amount(cell.value).value
        got = sum(x[col[role]] for x in sums.values())
        if got != want:
            notes.append(f"원장 대조값 '{text}' {want:,.0f}원과 사람별 합 {got:,.0f}원이 달라 총액을 만들지 않음")
            return
    cut = base + len(pay) + len(ded)
    names = ("지급총액", "공제총액", "실지급액")
    checked = ", ".join(f"{t} {parse_amount(c.value).value:,.0f}원" for c, _, t in controls.values())
    for j, nm in enumerate(names, cut + 1):
        out.cells[(hr, j)] = Cell(nm, SourceRef(g.file, sheet=g.sheet, cell="원장 합산", raw_text=f"{nm} (코드 합산)"))
    for i, key in enumerate(order_p):
        row = hr + 1 + i
        for j, v in enumerate(sums[key]):
            out.cells[(row, cut + 1 + j)] = Cell(str(v), SourceRef(
                g.file, sheet=g.sheet, cell=f"{key} 항목 합산", raw_text=f"{names[j]} = 원장 줄 합산 (대조: {checked} 일치)"))
    tr = hr + 1 + len(order_p)                     # 합계 줄: 원장 끝 대조값 원본 칸 그대로
    out.cells[(tr, 1)] = Cell("합계", SourceRef(g.file, sheet=g.sheet, cell="원장 끝 대조 줄", raw_text="합계"))
    for role, (cell, r, text) in controls.items():
        out.cells[(tr, cut + 1 + col[role])] = cell
    out.nrows = tr
    out.ncols = max(out.ncols, cut + 3)
    notes.append(f"총액은 원장 줄을 사람별로 더해 만들었고, 원장 끝 대조값({checked})과 맞음")
