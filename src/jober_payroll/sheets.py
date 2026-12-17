"""다른 시트를 이어 읽을 근거와 빠진 시트를 구분한다. PDF의 여러 보기는 대상이 아니다."""
from __future__ import annotations

from collections import Counter
import re

from . import headers as H
from .context import find_pay_date, find_period, find_unit, find_workplace
from .normalize import parse_amount

EXCEL = ("xlsx", "xls", "xlsm")
MISSING = "금액이 있는 직원 표를 읽지 않은 시트"
_PENDING = re.compile(r"미반영|미배정|귀속미정|대상자미정|정산보류|추후정산|별도정산예정|추가지급예정")


def pending_note(values):
    """직원과 연결되지 않은 정산 메모. 항목 합이 맞아도 이 숫자를 무시하거나 직전 사람에게 더하지 않는다."""
    if len(values) == 1 and isinstance(values[0][1], str):
        # PDF에서 표 다음에 놓인 안내 문장은 칸이 나뉘지 않는 경우가 많다.
        text = values[0][1].strip()
        if not _PENDING.search(re.sub(r"\s+", "", text)):
            return False
        m = re.search(r"(?:^|[\s:：])([+-]?\d[\d,]*\s*원?)$", text)
        return bool(m and parse_amount(m[1]).value not in (None, 0))
    if not 2 <= len(values) <= 4:
        return False
    if not any(isinstance(v, str) and _PENDING.search(re.sub(r"\s+", "", v)) for _, v in values):
        return False
    return any(parse_amount(v).value not in (None, 0) for _, v in values)


def check_pending(res, grids):
    for g in grids:
        if g.hidden_sheet:
            continue
        rows = sorted({r for (r, _), cell in g.cells.items() if isinstance(cell.value, str)
                       and _PENDING.search(re.sub(r"\s+", "", cell.value))})
        pending = [r for r in rows if pending_note(g.row_values(r))]
        if not pending:
            continue
        where = ", ".join(f"{r}행" for r in pending[:5])
        note = f"'{g.sheet}' {where}에 정산 대기 금액이 있어요. 어느 직원의 어느 달 급여에 포함할지 확인해 주세요."
        res.skipped.append(note)
        for rec in res.records:
            if g.kind in ("csv", "pdf", "ocr", "docx", "hwpx", "hwp") or (rec.row_source and rec.row_source.sheet == g.sheet):
                rec.questions.append(note)


def _titles(g, end):
    return [(f"{g.sheet} {r}행", str(v)) for r in range(1, min(g.nrows + 1, end))
            for _, v in g.row_values(r) if isinstance(v, str)]


def possible_rows(g):
    """제목과 지급·공제 내역으로 보이는 행이 함께 있을 때만 다른 급여 시트일 가능성을 알린다."""
    from .extract import _is_name
    if g.kind not in EXCEL or g.hidden_sheet or g.nrows < 2:
        return []
    top = _titles(g, 32)
    hits = {kind[0] for _, v in top if (kind := H.lookup(v))}
    payroll = any(re.search(r"급여|임금|급상여|지급일|귀속|payroll", v, re.I) for _, v in top)
    if not payroll and len(hits & {H.NET, H.GROSS, H.DEDTOT}) < 2:
        return []
    unit, _ = find_unit(top)
    rows = []
    for r in range(1, g.nrows + 1):
        if r in g.hidden_rows:
            continue
        values = [v for c, v in g.row_values(r) if c not in g.hidden_cols]
        if len(values) < 5 or not any(_is_name(v) for v in values):
            continue
        amounts = [parse_amount(v, unit_multiplier=unit).value for v in values]
        if sum(a is not None for a in amounts) >= 4 and sum(abs(a or 0) >= 1000 for a in amounts) >= 2:
            rows.append(r)
    return rows


def _header(g, row):
    values = g.row_values(row)
    if not values or not all(isinstance(v, str) for c, v in values):
        return {}
    # 기호와 숫자가 달라지면 다른 코드다. 공백만 양 끝에서 제거한다.
    names = {c: v.strip() for c, v in values}
    if len(set(names.values())) != len(names) or any(c in g.hidden_cols for c in names):
        return {}
    return names


def _company(g, before):
    texts = _titles(g, before)
    wp, source = find_workplace(texts, "")
    period, _, assumed = find_period(texts)
    date, _ = find_pay_date(texts)
    return wp if source and period and not assumed and date else None


def adjacent(spec, source, other, vid):
    """동일 회사와 일대일 대응되는 실제 열 이름이 모두 있어야 열 순서·시작 행을 옮길 수 있다."""
    if (spec.get("start_rows") or spec.get("block_height") != 1 or other.kind not in EXCEL or
            source.kind not in EXCEL or other.hidden_sheet or source.hidden_sheet):
        return None
    header = spec["first_data_row"] - 1
    labels = _header(source, header)
    fields = spec["fields"]
    if (header < 2 or not labels or any(f["c"] not in labels or f.get("part") is not None for f in fields)
            or not {"id", "gross", "dedtot", "net", "pay", "ded"}.issubset(f["role"] for f in fields)):
        return None
    rows = [r for r in range(2, min(other.nrows, 41)) if r not in other.hidden_rows
            and set(_header(other, r).values()) == set(labels.values())]
    if len(rows) != 1:
        return None
    row = rows[0]
    company = _company(source, header)
    if not company or _company(other, row) != company:
        return None
    from .patterns import legend
    if legend(source) != legend(other):
        return None
    target = {name: c for c, name in _header(other, row).items()}
    remapped = []
    for field in fields:
        item = {k: v for k, v in field.items() if k != "_label"}
        item["c"] = target[labels[field["c"]]]
        remapped.append(item)
    return {"views": [vid], "block_height": 1, "first_data_row": row + 1, "fields": remapped}


def complete(parsed, g, rows):
    """대조된 시트도 자체 지급·공제·실지급 합계와 원본 행이 일치할 때만 채택한다."""
    from .verify import run_checks
    if not parsed.records or parsed.errors or parsed.unread:
        return False
    positions = Counter(r.row_source.row for r in parsed.records if r.row_source and r.row_source.sheet == g.sheet)
    if positions != Counter(rows) or len(rows) != len(parsed.records):
        return False
    for rec in parsed.records:
        if not rec.period or not rec.workplace_source or not rec.pay_date:
            return False
        if any(a is None or a.value is None for a in (rec.gross, rec.deduction_total, rec.net)):
            return False
        run_checks(rec)
        if len(rec.checks) < 3 or not all(x.ok for x in rec.checks):
            return False
        rec.checks.clear()
    return True


def warn(records, skipped, sheet, rows):
    text = f"{MISSING} '{sheet}' ({len(rows)}행) — 해당 시트를 별도 파일로 올려 전체 인원을 대조해 주세요."
    if text not in skipped:
        skipped.append(text)
    for rec in records:
        if text not in rec.questions:
            rec.questions.append(text)


def check_coverage(res, grids):
    """일반 규칙으로 일부 시트만 읽고 끝나도 누락 가능성이 있는 표를 알린다."""
    from . import references
    if len(grids) < 2 or not res.records:
        return
    seen = {r.row_source.sheet for r in res.records if r.row_source}
    seen.update(x["sheet"] for x in res.aux)
    for g in grids:
        if g.sheet in seen:
            continue
        if aux := references.auxiliary(g, res.records):
            res.skipped[:] = [s for s in res.skipped if not s.startswith(f"'{g.sheet}': 직원 표 헤더")]
            references.describe(g, aux, res.skipped)
        elif rows := possible_rows(g):
            warn(res.records, res.skipped, g.sheet, rows)
