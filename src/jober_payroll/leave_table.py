"""급여 표에 인접한 독립적인 연차 현황표를 구분한다. 원본 좌표는 이동하지 않는다."""
from __future__ import annotations

from dataclasses import replace
from decimal import Decimal, InvalidOperation
import re

from . import headers as H

_CAPTIONS = (
    {"성명", "이름", "직원명", "사원명"},
    {"총연차", "발생연차", "연차발생일수", "부여연차"},
    {"사용", "사용일수", "사용연차", "사용연차일수"},
    {"잔여", "잔여일수", "잔여연차", "잔여연차일수"},
)
_TITLE = re.compile(r"(?:\[?참고용?\]?)?(?:잔여)?연차(?:사용|잔여)?(?:현황표?|관리표|일수|내역)")


def _compact(s):
    return re.sub(r"[\s\u200b\ufeff]+", "", s) if isinstance(s, str) else ""


def _days(raw):
    text = str(raw).strip()
    if isinstance(raw, bool) or not re.fullmatch(r"\d{1,3}(?:\.\d{1,3})?", text):
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        return None
    return value if 0 <= value <= 366 else None


def _rows_match(g, h, first, active):
    rows = set()
    for r, c in active:
        if not first <= c <= first + 3:
            continue
        if r == h - 1 and not _TITLE.fullmatch(_compact(g.get(r, c))):
            return False
        if r > h:
            rows.add(r)
    if len(rows) < 2:
        return False
    for r in rows:
        if r in g.hidden_rows or not _compact(g.get(r, first)):
            return False
        total, used, left = (_days(g.get(r, first + d)) for d in (1, 2, 3))
        if None in (total, used, left) or used + left != total:
            return False
    return True


def payroll_grid(g):
    """급여 합계 3열과 성명, 빈 열, 연차표 제목과 열 이름, 모든 행의 일수 관계가 맞아야 한다."""
    if g.transposed or g.hidden_sheet or g.kind not in {"xlsx", "xls", "csv"} or g.ncols < 9:
        return g
    candidates = [(r, c - 1) for (r, c), x in g.cells.items()
                  if isinstance(x.value, str) and "연차" in x.value and _compact(x.value) in _CAPTIONS[1]]
    if len(candidates) != 1:
        return g
    h, first = candidates[0]
    if first < 1 or h <= 1 or {h, h - 1} & g.hidden_rows:
        return g
    if not all(_compact(g.get(h, first + d)) in targets for d, targets in enumerate(_CAPTIONS)):
        return g
    if not _TITLE.fullmatch(_compact(g.get(h - 1, first))):
        return g
    side = set(range(first, first + 4))
    if side & g.hidden_cols or any(c in side for _, c in g.uncached):
        return g
    active = {(r, c) for (r, c), x in g.cells.items() if x.formula or x.value not in ("", None)}
    other = {c for _, c in active | set(g.uncached) if c not in side}
    if not other or not (min(other) > first + 4 or max(other) < first - 1):
        return g
    labels = [H.lookup(v) for c, v in g.row_values(h) if c in other and c not in g.hidden_cols]
    if labels.count((H.ID, "성명")) != 1 or not {H.GROSS, H.DEDTOT, H.NET} <= {x[0] for x in labels if x}:
        return g
    if not _rows_match(g, h, first, active):
        return g
    start = g.empty_ref(h - 1, first).cell or f"{first}열"
    end = g.empty_ref(h, first + 3).cell or f"{first + 3}열"
    note = f"'{g.sheet}' {start}~{end} 제목의 연차 현황표는 급여와 별도입니다. 이름과 일수를 급여 내역에 합치지 않았어요."
    # 왼쪽 연차표 위 A1에 시트 전체의 회사명·귀속월이 있을 수 있다.
    cells = {rc: x for rc, x in g.cells.items() if rc[1] not in side or rc[0] < h - 1}
    return replace(g, cells=cells, ncols=max(max(other), max(c for _, c in cells)), separate_table=note)
