"""월 마감 묶음: 지급 원장 + (성명 없는) 공제 원장 + 추가 정산 전표 + 이체 목록 → 사번으로 잇기.

원칙
- 잇는 열쇠는 사번뿐. 이름으로 잇지 않는다. 한 사번이 직원 한 명과만 맞을 때만.
- 금액은 원본 칸·줄의 글자 그대로. 코드가 하는 셈은 '원지급액 + 승인 전표', '지급 − 공제'뿐이고 출처에 셈을 남긴다.
- 전표는 상태가 '승인'이고, 원본에 '승인 전표만 반영'·'전표 반영 전' 같은 근거가 있을 때만 더한다.
- 여기서 이은 직원은 모두 사람이 확인한다 (자동 확정하지 않음). 이체 목록은 대조에만 쓰고 금액을 바꾸지 않는다.
"""
from __future__ import annotations

import re
from decimal import Decimal

from . import headers as H
from .normalize import parse_amount
from .schema import Amount, ItemKind, LineItem, SourceRef

_ID = re.compile(r"^[A-Za-z]{1,3}-?\d{2,6}$")
_TOKEN = re.compile(r"^\(?-?\d[\d,]*(?:\.\d+)?\)?$")
_STATES = ("승인", "반려", "취소", "보류", "대기")
CHECK = "여러 쪽의 서류를 사번으로 이어 읽음"


def _num(v):
    return None if v is None else parse_amount(v).value


def _norm(t):
    return re.sub(r"\s", "", str(t or ""))


def _lines(g):
    return [(r, " ".join(str(v) for _, v in g.row_values(r))) for r in range(1, g.nrows + 1) if g.row_values(r)]


def _place(g, r):
    ref = next((g.cell(r, c).ref for c, _ in g.row_values(r)), None)
    return f"{ref.page}쪽 {ref.row}행" if ref and ref.page else f"'{g.sheet}' {r}행"


def _ledger(g):
    """성명 없는 공제 원장 → (머리글 행, 사번 열, [항목 열], 합계 열). 항목 열은 이름이 아니라 '더하면 합계'로 확인한다."""
    if g.transposed:
        return None
    for h in range(1, g.nrows + 1):
        head = {c: _norm(v) for c, v in g.row_values(h)}
        ids = [c for c, v in head.items() if (H.lookup(v) or ("", ""))[1] == "사번"]
        if len(ids) != 1 or any((H.lookup(v) or ("", ""))[1] == "성명" for v in head.values()):
            continue
        total = [c for c, v in head.items() if v in ("공제원액", "원공제액", "공제계") or (H.lookup(v) or (None,))[0] == H.DEDTOT]
        items = [c for c in head if len(total) == 1 and ids[0] < c < total[0]]
        rows = [r for r in range(h + 1, g.nrows + 1) if _ID.match(_norm(g.get(r, ids[0])))]
        if len(items) < 2 or not rows:
            continue
        good = sum(_row_ok(g, r, items, total[0]) for r in rows)
        if good * 5 >= len(rows) * 4:
            return h, ids[0], items, total[0], rows
    return None


def _row_ok(g, r, items, total):
    vals = [_num(g.get(r, c)) for c in items]
    want = _num(g.get(r, total))
    return want is not None and sum((v for v in vals if v is not None), Decimal(0)) == want


def _join_ledger(g, by_id):
    from .extract import _money
    found = _ledger(g)
    if not found:
        return []
    h, idc, items, total, rows = found
    ids = [_norm(g.get(r, idc)) for r in rows]
    if len(set(ids)) != len(ids) or any(len(by_id.get(i, [])) != 1 for i in ids):
        return []                                   # 같은 사번이 두 줄이거나 지급 원장에 없는 사번 → 잇지 않는다
    recs = [by_id[i][0] for i in ids]
    if any(r.net is not None or r.deduction_total is not None for r in recs):
        return []
    foot = next((r for r in range(rows[-1] + 1, g.nrows + 1) if _num(g.get(r, total)) is not None), None)
    off = [str(g.get(h, c)) for c in [*items, total] if foot and _num(g.get(foot, c)) is not None
           and sum((_num(g.get(r, c)) or Decimal(0) for r in rows), Decimal(0)) != _num(g.get(foot, c))]
    for r, rec in zip(rows, recs):
        rec.items = [i for i in rec.items if i.kind != ItemKind.DEDUCTION]
        for c in items:
            a = _money(g.cell(r, c), 1)
            if a is not None:
                raw = str(g.get(h, c))
                rec.items.append(LineItem(ItemKind.DEDUCTION, raw, (H.lookup(raw) or (None, None))[1], a))
        rec.deduction_total = _money(g.cell(r, total), 1)
        rec.questions = [q for q in rec.questions if not q.startswith("사번 표(")]
        rec.notes.append(f"공제는 {_place(g, r)}의 공제 원장에서 사번 {rec.employee.emp_no}로 이어 붙임 (이름으로 잇지 않음)")
        if not _row_ok(g, r, items, total):
            rec.questions.append(f"공제 원장 {_place(g, r)}: 공제 항목을 더해도 {g.get(h, total)}과 다름 — 원본 숫자 확인")
        if off:
            rec.questions.append(f"공제 원장의 합계 줄과 안 맞는 열: {', '.join(off)}")
    return recs


def _slips(g):
    """추가 정산 전표 → ([(줄, 사번, 상태, 계정, 금액글자)], 단위) 또는 None. 머리글에 사번·상태·계정·증감액이 모두 있어야 한다."""
    lines = _lines(g)
    for n, (_, text) in enumerate(lines):
        t = _norm(text)
        if not ("사번" in t or "사원번호" in t) or not re.search(r"결재|상태", t) or "계정" not in t or "증감" not in t:
            continue
        unit = 1000 if re.search(r"천원", t) or any(re.search(r"단위:?천원", _norm(x)) for _, x in lines[:n]) else 1
        out = []
        for r, row in lines[n + 1:]:
            ws = row.split()
            sid = [i for i, w in enumerate(ws) if _ID.match(w)]
            state = [i for i, w in enumerate(ws) if w in _STATES]
            if not sid or not state:
                break
            money = [i for i, w in enumerate(ws) if _TOKEN.match(w) and i > state[0]]
            if not money or money[0] - state[0] < 2:
                return None                          # 한 줄이라도 모양이 다르면 전표를 쓰지 않는다
            who = [i for i in sid if i < state[0]]
            out.append((r, ws[who[-1]], ws[state[0]], "".join(ws[state[0] + 1:money[0]]), ws[money[0]]))
        return (out, unit) if out else None
    return None


def _add(rec, kind, g, slip, unit):
    r, _, _, account, raw = slip
    p = parse_amount(raw, unit_multiplier=unit)
    ref = SourceRef(g.file, sheet=None, page=g.cell(r, 1).ref.page, row=g.cell(r, 1).ref.row, col=1, raw_text=raw)
    where = _place(g, r)
    rec.items.append(LineItem(kind, account, None, Amount(p.value, ref, note=f"승인 전표{' (천원×1000)' if unit != 1 else ''}")))
    base = rec.gross if kind == ItemKind.PAY else rec.deduction_total
    made = Amount(base.value + p.value, base.source, unit=base.unit,
                  note=f"원본 {base.value:,.0f} + 승인 전표 {p.value:,.0f} ({where})")
    if kind == ItemKind.PAY:
        rec.gross = made
    else:
        rec.deduction_total = made
    rec.questions.append(f"승인된 {account} 전표 {p.value:,.0f}원({where})을 더함 — 이번 달에 반영하는 게 맞는지 확인")


def _apply_slips(grids, by_id):
    """승인 전표를 더한다. 근거 문구가 없거나 읽지 못한 전표가 있으면 더하지 않고 묻는다."""
    text = _norm(" ".join(t for g in grids for _, t in _lines(g)))
    allowed = re.search(r"승인(?:된)?(?:전표|정정액|정산액)[^.]{0,12}(?:반영|합산)", text) and re.search(
        r"전표반영전|원지급액|원장에포함되지않", text)
    for g in grids:
        found = _slips(g)
        if not found:
            continue
        for slip in found[0]:
            hits = by_id.get(slip[1], [])
            if len(hits) != 1:
                for rec in {id(r): r for rs in by_id.values() for r in rs}.values():
                    rec.questions.append(f"정산 전표({_place(g, slip[0])})의 사번 {slip[1]}을 직원과 잇지 못함")
                continue
            rec, (_, _, state, account, raw) = hits[0], slip
            if state != "승인":
                rec.notes.append(f"{state} 전표는 더하지 않음: {account} {raw} ({_place(g, slip[0])})")
                continue
            kind = (ItemKind.DEDUCTION if "공제" in account else ItemKind.PAY if "지급" in account else
                    {H.PAY: ItemKind.PAY, H.DED: ItemKind.DEDUCTION}.get((H.lookup(account) or (None,))[0]))
            base = rec.gross if kind == ItemKind.PAY else rec.deduction_total
            if not allowed or kind is None or base is None or base.value is None or _num(raw) is None:
                rec.questions.append(f"승인 전표({_place(g, slip[0])} {account} {raw})를 이번 달 금액에 더해야 하는지 확인 — 아직 더하지 않음")
                continue
            _add(rec, kind, g, slip, found[1])


def _transfers(g):
    """이체 목록 → {사번: 금액 합} (대조용). 한 줄이라도 금액을 못 읽은 사번은 뺀다."""
    lines = _lines(g)
    for n, (_, text) in enumerate(lines):
        t = _norm(text)
        if "이체" not in t or not ("사번" in t or "사원번호" in t):
            continue
        out = {}
        for _, row in lines[n + 1:]:
            ws = row.split()
            sid = next((w for w in ws if _ID.match(w)), None)
            if sid is None:
                continue
            money = [w for w in ws[ws.index(sid) + 1:] if re.fullmatch(r"\d{1,3}(?:,\d{3})+|0", w)]
            out.setdefault(sid, []).append(_num(money[-1]) if money else None)
        return {k: sum(v) for k, v in out.items() if None not in v}
    return {}


def join(grids, res):
    by_id = {}
    for rec in res.records:
        if rec.employee.emp_no:
            by_id.setdefault(_norm(rec.employee.emp_no), []).append(rec)
    if not by_id:
        return
    joined = []
    for g in grids:
        joined = _join_ledger(g, by_id)
        if joined:
            res.joined_pages.add(g.sheet)
            break
    if not joined:
        return
    _apply_slips(grids, by_id)
    sent = {}
    for g in grids:
        if rows := _transfers(g):
            sent = rows
            res.joined_pages.add(g.sheet)
            break
    for rec in joined:
        sid = _norm(rec.employee.emp_no)
        rec.questions.append(f"{CHECK} — 지급·공제 금액이 이 직원의 것인지 원본과 대조")
        if rec.gross is None or rec.gross.value is None or rec.deduction_total is None or rec.deduction_total.value is None:
            continue
        net = rec.gross.value - rec.deduction_total.value
        rec.net = Amount(net, rec.deduction_total.source,
                         note=f"원본에 실지급액 열이 없어 코드가 계산: {rec.gross.value:,.0f} − {rec.deduction_total.value:,.0f}")
        if sid in sent and sent[sid] != net:
            rec.questions.append(f"이체 목록의 금액 {sent[sid]:,.0f}원과 계산한 실지급액 {net:,.0f}원이 {abs(sent[sid] - net):,.0f}원 다름 — 어느 쪽이 맞는지 확인")
        elif sid in sent:
            rec.notes.append(f"이체 목록의 금액 {sent[sid]:,.0f}원과 같음 (대조만 함)")
        elif sent:
            rec.questions.append("이체 목록에서 이 사번을 읽지 못함 — 이체 금액을 원본과 대조")
