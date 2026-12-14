"""저장된 금액을 다시 계산하지 않고, 단순 수식이 다른 직원의 금액을 가리키는지 본다."""
from __future__ import annotations

from collections import defaultdict
import re

from openpyxl.formula.tokenizer import Tokenizer, TokenizerError
from openpyxl.utils.cell import range_boundaries

_ADDRESS = re.compile(r"\$?[A-Z]{1,3}\$?[1-9][0-9]{0,6}(?::\$?[A-Z]{1,3}\$?[1-9][0-9]{0,6})?", re.I)
_FUNCTIONS = {"SUM(", "ROUND(", "ROUNDDOWN(", "ROUNDUP(", "TRUNC(", "INT(", "ABS("}


def arithmetic_refs(formula, sheet):
    """A1 직접 참조·작은 사각 범위만 본다. 조회표 전체나 문자열 속 좌표를 직원 참조로 보지 않는다."""
    if not formula or len(formula) > 2048 or not formula.startswith("="):
        return set()
    refs = set()
    try:
        for token in Tokenizer(formula).items:
            if token.type == "FUNC" and token.subtype == "OPEN" and token.value.upper() not in _FUNCTIONS:
                return set()
            if token.type != "OPERAND" or token.subtype == "NUMBER":
                continue
            if token.subtype != "RANGE":
                return set()
            tab, sep, cells = token.value.rpartition("!")
            if not _ADDRESS.fullmatch(cells):
                return set()
            if sep:
                if tab.startswith("'") and tab.endswith("'"):
                    tab = tab[1:-1].replace("''", "'")
                if "[" in tab or ":" in tab:
                    return set()
            else:
                tab = sheet
            c1, r1, c2, r2 = range_boundaries(cells.upper())
            if c2 < c1 or r2 < r1 or (r2 - r1 + 1) * (c2 - c1 + 1) + len(refs) > 512:
                return set()
            name = tab.casefold()
            refs.update((name, r, c) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1))
    except (TokenizerError, ValueError, IndexError):
        return set()
    return refs


def _amounts(rec):
    for item in rec.items:
        yield item.name_std or item.name_raw, item.amount
    yield "지급총액", rec.gross
    yield "공제총액", rec.deduction_total
    yield "실지급액", rec.net


def check_formula_links(records, grids):
    """패턴 복원·AI가 선택한 최종 원본 위치로 대조한다. 확인 전 원본 값과 위치는 바꾸지 않는다."""
    formulas = {(g.sheet.casefold(), row, col): cell.formula
                for g in grids if g.kind == "xlsx" and g.sheet
                for (row, col), cell in g.cells.items() if cell.formula}
    if not formulas or len(records) < 2:
        return
    owners = defaultdict(set)
    sources = {}
    targets = []
    for i, rec in enumerate(records):
        for label, value in _amounts(rec):
            if not value or value.value is None or not value.source:
                continue
            ref = value.source
            if not (ref.sheet and ref.row and ref.col and ref.cell):
                continue
            key = (ref.sheet.casefold(), ref.row, ref.col)
            owners[key].add(i)
            sources[key] = ref
            if key in formulas:
                targets.append((i, key, label))
    for i, key, label in targets:
        rec = records[i]
        ref = sources[key]
        for address in sorted(arithmetic_refs(formulas[key], ref.sheet)):
            matches = owners.get(address)
            if not matches or len(matches) != 1 or i in matches:
                continue
            other = records[next(iter(matches))]
            if rec.period != other.period:
                continue
            if (rec.workplace == other.workplace and rec.employee.name == other.employee.name
                    and (rec.employee.birth or rec.employee.emp_no)
                    and rec.employee.key(rec.workplace) == other.employee.key(other.workplace)):
                continue
            src = sources[address]
            loc = src.short() if src.sheet == ref.sheet else f"다른 시트 {src.short()}"
            question = (f"{label} {ref.short()} 수식이 다른 직원의 금액 칸({loc})을 참조해요. "
                        "작성처에 이 직원에게 적용할 금액과 참조 위치를 확인해 주세요.")
            if question not in rec.questions:
                rec.questions.append(question)
            break
