"""독립 급여대장이 아닌 부서 요약과 고지 대조표의 명시된 열만 구별한다."""
from __future__ import annotations

from collections import defaultdict
import re

from . import headers as H
from .context import find_period, find_unit, find_workplace
from .normalize import parse_amount

SUMMARY = "부서별 인원·금액 요약"
INSURANCE = "공단 고지 대조표"
_PAIRS = re.compile(r"(급여대장|공단고지)[_-]?(국민연금|연금|건보|건강보험|장기요양|고용보험)")
_LABELS = {"건보": "건강보험", "연금": "국민연금", "장기요양": "장기요양보험"}


def _summary(labels, head, data):
    if not re.search("부서별|부문별", head) or not re.search("요약|집계", head):
        return
    group = [c for c, v in labels.items() if v in ("구분", "부서", "부서명", "부문")]
    count = [c for c, v in labels.items() if v in ("인원", "인원수", "대상인원", "대상인원수")]
    totals = {hit[0]: c for c, v in labels.items() if (hit := H.lookup(v)) and hit[0] in (H.GROSS, H.DEDTOT, H.NET)}
    if len(group) != 1 or len(count) != 1 or len(totals) != 3:
        return
    if any(v not in ("메모", "비고") for c, v in labels.items() if c not in group + count + list(totals.values())):
        return
    n = 0
    for _, values in data:
        name = values.get(group[0])
        if not name:
            return
        if re.search(r"(?:소|총|합)\s*계", str(name)):
            continue
        people = parse_amount(values.get(count[0])).value
        if people is None or people != people.to_integral_value() or people < 0:
            return
        if any(parse_amount(values.get(c)).value is None for c in totals.values()):
            return
        n += 1
    if n:
        return SUMMARY, n


def _insurance(labels, head, data, title, records):
    if not ("공단" in head and "고지" in head and "대조" in head):
        return
    ids, pairs = {}, defaultdict(dict)
    for c, v in labels.items():
        if (hit := H.lookup(v)) and hit[0] == H.ID and hit[1] in ("사번", "성명", "부서"):
            if hit[1] in ids:
                return
            ids[hit[1]] = c
        elif m := _PAIRS.fullmatch(v):
            pair = pairs[_LABELS.get(m[2], m[2])]
            if m[1] in pair:
                return
            pair[m[1]] = c
        elif v not in ("비고", "메모", "대조결과", "판정결과", "대조_판정결과"):
            return
    if (not {"사번", "성명"}.issubset(ids) or not pairs or any(len(pair) != 2 for pair in pairs.values())
            or not data or not records):
        return
    month, _, assumed = find_period(title)
    unit, evidence = find_unit(title)
    if not month or assumed or (unit == 1 and evidence):
        return
    company, source = find_workplace(title, "")
    if len({r.workplace for r in records}) != 1 or (source and records[0].workplace != company):
        return
    staff = defaultdict(list)
    for rec in records:
        if rec.period == month and rec.employee.emp_no:
            staff[rec.employee.emp_no, rec.employee.name].append(rec)
    seen, diffs = set(), []
    for r, values in data:
        key = tuple(str(values.get(ids[k], "")).strip() for k in ("사번", "성명"))
        if key in seen or len(staff[key]) != 1:
            return
        seen.add(key)
        rec = staff[key][0]
        for label, pair in pairs.items():
            a, b = (parse_amount(values.get(pair[k]), unit_multiplier=unit).value for k in ("급여대장", "공단고지"))
            if a is None or b is None:
                return
            actual = [i.amount.value for i in rec.deduction_items() if i.name_std == label]
            if len(actual) > 1 or (actual and actual[0] != a) or (not actual and a != 0):
                return
            if a != b:
                diffs.append((rec, r, label, pair, a, b))
    return INSURANCE, diffs


def auxiliary(g, records):
    """표 제목만으로 제외하지 않는다. 열 구성이 바뀌거나 다른 직원이 나타나면 일반 누락 검사로 보낸다."""
    from .sheets import _titles
    if g.hidden_sheet or g.ncols > 64 or g.hidden_cols or g.hidden_rows:
        return
    for h in range(2, min(g.nrows, 30)):
        labels = {c: H.norm(v) for c, v in g.row_values(h)}
        if not any(v in ("대상인원", "인원수", "대상인원수", "인원") or _PAIRS.fullmatch(v) for v in labels.values()):
            continue
        if any(sum(parse_amount(v).value is not None for _, v in g.row_values(rr)) >= 2 for rr in range(1, h)):
            return
        title = _titles(g, h)
        head = "".join(v.replace(" ", "") for _, v in title)
        data = [(r, dict(vals)) for r in range(h + 1, g.nrows + 1) if (vals := g.row_values(r))]
        if any(values.keys() - labels.keys() for _, values in data):
            return
        if summary := _summary(labels, head, data):
            # 요약표 합계 수식 결과는 직원의 급여 계산에 사용하지 않는다.
            if not g.uncached or all(r == g.nrows and c in labels and re.search(
                    r"(?:합|총)\s*계", str(g.get(r, min(labels)))) for r, c in g.uncached):
                return summary
        if not g.uncached:
            return _insurance(labels, head, data, title, records)


def describe(g, aux, skipped):
    kind, detail = aux
    if kind == SUMMARY:
        skipped.append(f"'{g.sheet}' · {kind} {detail}행이라 직원으로 세지 않았어요."
                       + (" 합계 수식에 저장된 결과가 없어 대조하지 않았어요." if g.uncached else ""))
        return
    count = len({r for _, r, *_ in detail})
    skipped.append(f"'{g.sheet}' · {kind}에서 급여대장과 금액이 다른 직원 {count}명 · {len(detail)}개 항목을 확인했어요. "
                   "참고용이며 발송 상태에는 영향이 없어요.")
    for rec, r, label, pair, a, b in detail:
        left, right = (g.cell(r, pair[k]).ref.short() for k in ("급여대장", "공단고지"))
        q = (f"공단 고지 대조표와 공제액이 다름 — {label} · '{g.sheet}' 급여대장 {left} {a:,}원, "
             f"공단 고지 {right} {b:,}원 · 차이 {abs(a-b):,}원")
        if q not in rec.notes:
            rec.notes.append(q)
            rec.notice_diffs.append({"sheet": g.sheet, "row": r, "label": label, "left": left, "right": right,
                                     "payroll": a, "notice": b, "difference": b - a})
