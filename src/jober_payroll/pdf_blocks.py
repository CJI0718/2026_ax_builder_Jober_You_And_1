"""선으로 구분된 PDF 표에서 '기본급 3,000,000'처럼 각 값 옆에 항목명이 붙은 대장을 읽는다.

열 번호나 한 칸 안의 줄 순서를 다음 직원에게 재사용하지 않는다. 항목명, 금액과 원본 좌표를
한 쌍으로 유지한 채 행마다 재배열한다. 표 밖의 글은 페이지별 제목과 누락 검사에만 쓴다.
"""
from __future__ import annotations

from dataclasses import replace
import re

from . import headers as H
from .context import DEFAULT_YEAR, find_unit, missing_workplace
from .extract import FileResult, TableInfo, _extract_grid, _is_name
from .grid import Cell, Grid
from .normalize import parse_amount

LABEL = "PDF 항목별 금액"
TOTALS = {H.GROSS: "gross", H.DEDTOT: "deduction_total", H.NET: "net"}
TOTAL_NAMES = {H.GROSS: "지급총액", H.DEDTOT: "공제총액", H.NET: "실지급액"}
_PAGE = re.compile(r"\bPage\s*(\d{1,4})\s*/\s*(\d{1,4})\b", re.I)
_ITEM = re.compile(r"([가-힣][가-힣 ·()]{0,26}?)\s+([▲△₩−-]?\s*\d[\d,]*\s*원?)")
_COUNT = re.compile(r"(?:전체\s*)?(?:총계|합계)\s*(?:\(\s*총?\s*(\d{1,6})\s*명(?:\s*합산)?\s*\))?")
_NOTE = re.compile(r"(?:비고\s*[:：]|입사일\s*[:：]|4대보험\s*계\s*[:：])")
_NAME = re.compile(r"(?:사번|사원번호|사원코드)/(?:성명|사원명|직원명|이름)(?:부서(?:직급|직위))?")


class Unclear(ValueError):
    """표 형태는 알려져 있지만 일부를 생략하거나 추측해야만 읽을 수 있음."""


def _head(g):
    return next((c for c, s in g.row_values(1) if _NAME.fullmatch(H.norm(s))), None)


def _employee(cell):
    parts = [t.strip() for t in re.split(r"[/\n]", cell.value)]
    if (len(parts) not in (2, 4) or not all(parts) or not _is_name(parts[1])
            or not re.fullmatch(r"(?=.*\d)[A-Za-z0-9_-]{2,32}", parts[0])):
        raise Unclear("사번과 성명을 구분할 수 없음")
    return {(H.ID, k): (k, replace(cell, value=v))
            for k, v in zip(("사번", "성명", "부서", "직위"), parts)}


def named_amount(piece):
    """방향과 표준명이 사전에 있는 원본 한 줄만 인정한다."""
    m = _ITEM.fullmatch(piece.strip())
    if not m or parse_amount(m[2]).value is None:
        return
    label = m[1].strip()
    hit = H.lookup(label) if H.how(label) == "사전" else None
    if label in ("정기상여", "정기상여금"):
        hit = H.PAY, "상여금"
    if hit and hit[0] in (H.PAY, H.DED):
        return hit, label, m[2].strip()


def _row(g, r, person, totals):
    original = g.cell(r, person)
    if not original:
        raise Unclear(f"{r}행의 직원 정보가 비어 있음")
    out = _employee(original)
    for c in range(1, g.ncols + 1):
        if c == person:
            continue
        cell, title = g.cell(r, c), g.get(1, c)
        if not cell or not title:
            raise Unclear(f"{r}행 {c}열이 비어 있음")
        parts = [t.strip() for t in re.split(r"[/\n]", cell.value)]
        if c in totals:
            hit = totals[c]
            if len(parts) == 2 and H.lookup(parts[0]) == hit:
                parts = parts[1:]
            if len(parts) != 1 or parse_amount(parts[0]).value is None:
                raise Unclear(f"{r}행 {hit[1]} 금액 확인 필요")
            out[hit] = (title, replace(cell, value=parts[0]))
            continue
        side = H.PAY if title.startswith("지급") else H.DED if title.startswith("공제") else None
        for part in parts:
            parsed = named_amount(part)
            if not parsed or parsed[0][0] != side or parsed[0] in out:
                raise Unclear(f"{r}행 {c}열의 항목명과 금액 순서 확인 필요")
            hit, label, value = parsed
            out[hit] = (label, replace(cell, value=value))
    if not {H.PAY, H.DED}.issubset(k[0] for k in out):
        raise Unclear(f"{r}행의 지급·공제 항목 확인 필요")
    return out


def _footer(g, r, totals, person, count):
    if any(c != person and c not in totals and parse_amount(v).value is not None for c, v in g.row_values(r)):
        raise Unclear("전체 합계의 금액 열 확인 필요")
    unit, note = find_unit([("제목", t) for t in g.context])
    if unit == 1 and note:
        raise Unclear("금액 단위 확인 필요")
    amounts = {hit[0]: parse_amount(g.get(r, c), unit_multiplier=unit).value for c, hit in totals.items()}
    if None in amounts.values():
        raise Unclear("전체 합계의 세 금액 중 일부를 읽지 못함")
    return int(count) if count else None, amounts


def _page(g, last):
    from .llm.layout import header_overrides
    person = _head(g)
    totals = {c: hit for c, v in g.row_values(1) if (hit := H.lookup(v)) and hit[0] in TOTALS}
    if not person or len(totals) != 3 or {hit[0] for hit in totals.values()} != TOTALS.keys():
        raise Unclear("직원과 지급총액·공제총액·실지급액의 열을 구분할 수 없음")
    rows, notes, footer, headers = {}, {}, None, {}
    for r in range(2, g.nrows + 1):
        values = g.row_values(r)
        if values and all(_NOTE.match(v) for _, v in values):
            if not rows:
                raise Unclear("직원 정보보다 앞에 보조 행이 있음")
            notes[next(reversed(rows))].extend(v for _, v in values)
        elif m := _COUNT.fullmatch(g.get(r, person) or ""):
            if not last or r != g.nrows:
                raise Unclear(f"{r}행 합계 뒤에 다른 자료가 있음")
            footer = _footer(g, r, totals, person, m[1])
        else:
            row = _row(g, r, person, totals)
            if rows and {k: v[0] for k, v in row.items()} != headers:
                raise Unclear(f"{r}행에서 지급·공제 항목 구성이 달라짐")
            headers = {k: v[0] for k, v in row.items()}
            rows[r], notes[r] = row, [v for _, v in values]
    if not rows:
        raise Unclear("직원 내역이 비어 있음")
    flat = Grid(g.file, g.sheet, kind=g.kind)
    for i, text in enumerate(g.context, 1):
        flat.cells[i, 1] = Cell(text, replace(g.cell(1, person).ref, row=None, col=None, raw_text=text))
    head = len(g.context) + 1
    first = next(iter(rows.values()))
    for c, (key, title) in enumerate(headers.items(), 1):
        flat.cells[head, c] = Cell(title, g.cell(1, first[key][1].ref.col).ref)
    for i, (r, row) in enumerate(rows.items(), head + 1):
        flat.row_texts[i] = notes[r]
        for c, key in enumerate(headers, 1):
            flat.cells[i, c] = row[key][1]
    flat.nrows, flat.ncols = head + len(rows), len(headers)
    result = FileResult(g.file, "pdf")
    with header_overrides({v: k for k, v in headers.items()}):
        _extract_grid(flat, result, DEFAULT_YEAR, [])
    if result.errors or [r.row_source.row for r in result.records] != list(rows):
        raise Unclear("원본의 모든 직원을 연결할 수 없음")
    return result.records, footer


def _check(records, footer):
    if len({r.employee.emp_no for r in records}) != len(records):
        raise Unclear("여러 줄에 같은 사번이 있음")
    if len({(r.workplace, r.period, r.pay_date) for r in records}) != 1:
        raise Unclear("페이지별 사업장·귀속월·지급일이 다름")
    if any(not r.period or not r.pay_date or missing_workplace(r.workplace)
           or not r.workplace_source or r.workplace_source.startswith("파일명")
           for r in records):
        raise Unclear("각 페이지의 사업장·귀속월·지급일 근거 확인 필요")
    if not footer:
        return []
    n, amounts = footer
    if n is not None and n != len(records):
        raise Unclear(f"원본의 총 {n}명과 읽은 {len(records)}명이 다름")
    bad = []
    for role, name in TOTALS.items():
        values = [getattr(r, name) for r in records]
        if not all(v is not None and v.value is not None for v in values):
            raise Unclear("직원별 합계 금액 일부가 비어 있음")
        total = sum(v.value for v in values)
        if total != amounts[role]:
            bad.append(f"{TOTAL_NAMES[role]} {amounts[role]:,}원 · 직원 합 {total:,}원")
    return bad


def _decode(v):
    tables = [g for k, g in v.items() if k.startswith("pdftable:")]
    if not tables or not any(_head(g) for g in tables):
        return None
    pages = sum(k.startswith("grid:") for k in v) or len(tables)
    if len(tables) != pages:
        raise Unclear("페이지마다 급여 표가 하나씩 있는지 확인 필요")
    records, infos = [], []
    for p, g in enumerate(tables, 1):
        if not g.sheet.startswith(f"p{p}표") or any(
                (int(a), int(b)) != (p, pages) for text in g.context for a, b in _PAGE.findall(text)):
            raise Unclear("PDF에 적힌 쪽 번호와 파일의 실제 페이지가 다름")
        try:
            group, footer = _page(g, p == pages)
        except Unclear as exc:
            raise Unclear(f"{p}쪽 {exc}") from exc
        note = f"{p}쪽 표에서 {len(group)}명의 금액 앞에 적힌 지급·공제 항목명을 각각 확인함"
        infos.append(TableInfo(g.sheet, LABEL, 1, len(group), group[0].period, note))
        for rec in group:
            rec.layout = LABEL
            rec.notes.append(note)
            rec.questions.append("여러 줄 급여대장 배치 확인 — PDF 원본에서 이름 옆의 사번과 항목별 금액을 대조")
        records.extend(group)
    mismatch = _check(records, footer)
    if mismatch:
        for rec in records:
            rec.questions.append("합계 행(PDF 마지막 쪽)과 직원 금액 합이 다름 — " + ", ".join(mismatch))
    return records, infos


def recover(path, res):
    """페이지마다 하나씩, 빠짐없이 적힌 표만 받고 최종 승인은 담당자에게 맡긴다."""
    from .llm.views import views
    if res.records or res.errors:
        return False
    try:
        decoded = _decode(views(path))
    except Unclear as exc:
        res.skipped.append("PDF 급여 표 확인 필요 — " + str(exc))
        return False
    except Exception as exc:
        # 보조 규칙에 실패해도 다른 PDF 판독 경로와 원래의 진단은 유지한다.
        res.skipped.append(f"PDF 표 대조를 마치지 못함 ({type(exc).__name__}) — 원본 확인 필요")
        return False
    if not decoded:
        return False
    res.records[:], res.tables[:] = decoded
    res.skipped.clear()
    return True


def _match_model(out, expected):
    """모델이 연결한 직원·원본 칸을 먼저 검사한다. 한 칸 안에서 순서만 다르면 인쇄된 이름을 우선한다."""
    actual = {r.row_source: r for r in out.records}
    if len(actual) != len(out.records) or actual.keys() != {r.row_source for r in expected}:
        missing = [r for r in expected if r.row_source not in actual]
        if missing:
            out.money_blocks += len(missing)
            where = ", ".join(r.row_source.short() for r in missing[:4])
            raise Unclear(f"전체 {len(expected)}명 중 {len(missing)}명의 원본 행이 빠짐 ({where})")
        raise Unclear("직원 행이 중복되거나 원본과 일치하지 않음")
    fixes = []
    for ref in expected:
        rec = actual[ref.row_source]
        if (rec.employee.name, rec.employee.emp_no) != (ref.employee.name, ref.employee.emp_no):
            raise Unclear(f"{ref.row_source.short()} 사번과 성명이 원본과 다름")
        for name in TOTALS.values():
            a, b = getattr(rec, name), getattr(ref, name)
            if not a or not b or a.source != b.source or a.value != b.value:
                raise Unclear(f"{ref.row_source.short()} 합계의 원본 위치나 금액이 다름")
        origin = {(i.name_std, i.kind, i.amount.source): i for i in ref.items}
        keys = [(i.name_std, i.kind, i.amount.source) for i in rec.items]
        if len(keys) != len(origin) or set(keys) != set(origin):
            raise Unclear(f"{ref.row_source.short()} 항목명과 금액이 있는 칸을 확인해야 함")
        for item, key in zip(rec.items, keys):
            if item.amount.value != origin[key].amount.value or item.name_raw != origin[key].name_raw:
                fixes.append((rec, item, origin[key]))
        for q in ref.questions:
            if q.startswith("합계 행(") and q not in rec.questions:
                rec.questions.append(q)
    for rec, item, original in fixes:
        item.amount, item.name_raw = original.amount, original.name_raw
        note = "PDF 원본 칸에서 금액 앞에 적힌 항목명에 따라 읽는 순서를 바로잡음"
        if note not in rec.notes:
            rec.notes.append(note)


def check_model(out, views):
    """여러 페이지 중 일부만 선택한 배치는 검산 성공이나 캐시 대상으로 보지 않는다."""
    try:
        decoded = _decode(views)
        if decoded:
            _match_model(out, decoded[0])
    except Unclear as exc:
        msg = f"PDF 급여 표의 원본 범위 확인 필요 — {exc}"
        out.skipped.append(msg)
        out.unread.append(msg)
        for rec in out.records:
            rec.questions.append(msg)
