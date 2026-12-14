"""원본에 적힌 코드 범례와 반복 명세서 라벨을 이용하는 보조 규칙.

표가 분명할 때만 셀 위치를 만드는 단계다. 급여 금액은 Grid에서만 읽는다.
코드 해석이 유일하지 않거나, 카드 라벨이 직원마다 달라지면 추측하지 않는다.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from . import headers as H
from .normalize import parse_amount

_ROLES = {H.ID, H.GROSS, H.DEDTOT, H.NET, H.PAY, H.DED}
_TOTALS = {H.GROSS, H.DEDTOT, H.NET}


@dataclass
class Pattern:
    label: str
    spec: dict
    starts: list[int]
    note: str
    header_row: int


def legend(g):
    """같은 코드가 두 번 등장하거나 뜻이 한글이 아니면 자동 연결하지 않는다."""
    out, dup = {}, set()
    for r in range(1, g.nrows + 1):
        vals = g.row_values(r)
        if len(vals) == 2 and all(isinstance(v, str) for _, v in vals):
            code, meaning = (v.strip() for _, v in vals)
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9_\-]{1,15}", code) and re.search(r"[가-힣]", meaning) and len(meaning) <= 20:
                if code in out:
                    dup.add(code)
                out[code] = meaning
    return {k: v for k, v in out.items() if k not in dup}


def _field(label, dr, col, hit):
    role, std = hit
    return {"label": str(label), "dr": dr, "c": col, "role": role,
            "std": None if role in _TOTALS else std}


def _complete(fields, require_id=True):
    """인적사항과 지급·공제 내역, 세 합계 모두를 원본에서 유일하게 가리켜야 한다."""
    keys = [(f["role"], f["std"]) for f in fields]
    return (len(keys) == len(set(keys)) and {f["role"] for f in fields} == _ROLES
            and (H.ID, "성명") in keys and (not require_id or any((H.ID, s) in keys for s in ("생년월일", "사번"))))


def _covered(g, used, top):
    """알아보지 못한 금액이나 계산되지 않은 셀이 하나라도 있으면 이 규칙으로 확정하지 않는다."""
    if g.uncached:
        return False
    for (r, c), cell in g.cells.items():
        if r >= top and (r, c) not in used and parse_amount(cell.value).value is not None:
            return False
    return True


def _codes(g, vid):
    codes = legend(g)
    if len(codes) < 7:
        return
    for h in range(1, min(30, g.nrows) + 1):
        names = [(c, str(v).strip()) for c, v in g.row_values(h)]
        if len(names) < 7 or not all(label in codes for _, label in names):
            continue
        fields = []
        for c, label in names:
            hit = H.lookup(codes[label])
            if not hit or hit[0] not in _ROLES or (hit[0] != H.ID and H.how(codes[label]) != "사전"):
                return
            fields.append(_field(label, 0, c, hit))
        if not _complete(fields):
            return
        name_col = next(f["c"] for f in fields if f["std"] == "성명")
        starts = []
        for r in range(h + 1, g.nrows + 1):
            if not g.get(r, name_col) or not any(
                    parse_amount(g.get(r, f["c"])).value is not None for f in fields if f["role"] in _TOTALS):
                break
            starts.append(r)
        used = {(r, f["c"]) for r in starts for f in fields}
        if len(starts) < 2 or not _covered(g, used, h + 1):
            return
        spec = {"views": [vid], "first_data_row": starts[0], "block_height": 1, "fields": fields}
        return Pattern("코드 범례", spec, starts,
                       f"원본 {g.sheet} {h}행의 코드 {len(fields)}개를 같은 시트의 범례와 대조함", h)


_START = re.compile(r"^[■●◆▶□\s]*(?:직원|성명|직원명|근로자명|사원명)\s*[:：]?$")


def _cards(g, vid):
    if g.ncols > 12:
        return
    starts = [(r, c) for (r, c), cell in sorted(g.cells.items())
              if isinstance(cell.value, str) and _START.fullmatch(cell.value.strip())
              and isinstance(g.get(r, c + 1), str)]
    if len(starts) < 2 or len({c for r, c in starts}) != 1:
        return
    left = starts[0][1]
    starts = [r for r, _ in starts]
    height = min(b - a for a, b in zip(starts, starts[1:]))
    if not 7 <= height <= 30:
        return
    fields = []
    first = starts[0]
    for dr in range(height):
        vals = [g.get(r + dr, left) for r in starts]
        if not any(vals):
            continue
        if not isinstance(vals[0], str) or any(v != vals[0] for v in vals):
            return
        hit = (H.ID, "성명") if dr == 0 else H.lookup(vals[0])
        if not hit or hit[0] not in _ROLES or (dr and H.how(vals[0]) != "사전"):
            return
        fields.append(_field(vals[0], dr, left + 1, hit))
    if not _complete(fields):
        return
    used = {(r + f["dr"], f["c"]) for r in starts for f in fields}
    if not _covered(g, used, first):
        return
    spec = {"views": [vid], "first_data_row": first, "start_rows": starts,
            "block_height": height, "fields": fields}
    return Pattern("세로 명세", spec, starts, f"원본 {g.sheet}에서 {len(fields)}개 라벨이 같은 순서로 반복되는 직원 카드 {len(starts)}개를 확인함", first)


def _stacked(g, vid):
    """여러 줄 헤더와 직원 블록이 같은 모양으로 쌓인 표. 하나라도 어긋나면 포기한다."""
    from .extract import _is_name
    for h in range(1, min(30, g.nrows) + 1):
        header = g.row_values(h)
        if not any(H.lookup(v) and H.lookup(v)[0] in (H.PAY, H.DED) for _, v in header):
            continue
        for height in range(2, 6):
            first = h + height
            fields = []
            for dr in range(height):
                row = g.row_values(h + dr)
                if not row or not all(isinstance(v, str) and H.how(v) == "사전" and H.lookup(v)[0] in _ROLES
                                      for _, v in row):
                    break
                fields.extend(_field(v, dr, c, H.lookup(v)) for c, v in row)
            else:
                # 이름이 그룹 제목에 있고, 아래 여러 줄에서 그 열의 헤더를 병합한 양식.
                if not any(f["std"] == "성명" for f in fields) and h > 1:
                    for c, v in g.row_values(h - 1):
                        if H.lookup(v) == (H.ID, "성명") and not any(f["c"] == c for f in fields):
                            fields.append(_field(v, 0, c, (H.ID, "성명")))
                if not _complete(fields, require_id=False):
                    continue
                name = next(f for f in fields if f["std"] == "성명")
                if name["dr"] != 0:
                    continue
                starts = list(range(first, g.nrows + 1, height))
                if len(starts) < 2 or not all(_is_name(g.get(r, name["c"])) for r in starts):
                    continue
                used = {(r + f["dr"], f["c"]) for r in starts for f in fields}
                if not _covered(g, used, first):
                    continue
                spec = {"views": [vid], "first_data_row": first, "block_height": height, "fields": fields}
                return Pattern("다단 급여대장", spec, starts, f"원본 {g.sheet} {h}~{first - 1}행의 항목과 "
                               f"직원별 {height}행 블록이 같은 배치로 반복됨", h)


def identify(g, vid):
    if g.kind not in ("xlsx", "csv", "xls") or g.ncols > 256 or g.nrows < 4:
        return
    return _codes(g, vid) or _cards(g, vid)


def _printed_headers(g, spec):
    """검산으로는 구분할 수 없는 지급끼리·공제끼리의 뒤바뀜을 원본 헤더로 대조한다."""
    first = spec.get("first_data_row")
    if spec.get("start_rows") or spec["block_height"] != 1 or not first or first <= 1:
        return spec, None
    raw = {c: v for c, v in g.row_values(first - 1) if isinstance(v, str)}
    known = {c: H.lookup(v) for c, v in raw.items()}
    # 실제 제목 행이 명확한 가로표에만 적용한다. 방향이 다른 열·중복 항목은 임의로 고치지 않는다.
    headers = {f["role"] for f in spec["fields"] if f["role"] in _TOTALS
               and known.get(f["c"]) and known[f["c"]][0] == f["role"]}
    if len(headers) < 2:
        return spec, None
    occurrences = Counter(known.values())
    fields, changes = [], []
    for f in spec["fields"]:
        c, role = f["c"], f["role"]
        actual = known.get(c)
        if (role in (H.PAY, H.DED) and actual and actual[0] == role and occurrences[actual] == 1
                and H.how(raw[c]) == "사전" and H.norm(raw[c]) == H.norm(actual[1])
                and not any(mark in raw[c] for mark in ("(", ")", "정산", "소급", "누계"))
                and (f.get("std") != actual[1] or f["label"] != raw[c])):
            changes.append(f"{c}열 {actual[1]}")
            f = {**f, "label": raw[c], "std": actual[1]}
        fields.append(f)
    if not changes:
        return spec, None
    return {**spec, "fields": fields}, f"원본 '{g.sheet}' {first - 1}행에서 확인한 항목명 · " + ", ".join(changes)


def refine(spec, views):
    """구조가 일치할 때 표 자체에서 찾은 뜻과 카드 시작 행으로 모델의 누락을 보완한다."""
    if len(spec["views"]) != 1:
        return spec, None
    vid = spec["views"][0]
    g = views[vid]
    if g.kind not in ("xlsx", "csv", "xls"):
        return spec, None
    fields = spec["fields"]
    proposal = next(f for f in fields if f.get("std") == "성명" and f["role"] == H.ID)
    if proposal["dr"] or any(f.get("part") is not None for f in fields):
        return spec, None
    pat = identify(g, vid)
    if not pat or pat.starts[0] != spec.get("first_data_row"):
        return _printed_headers(g, spec)
    actual = next(f for f in pat.spec["fields"] if f.get("std") == "성명")
    if proposal["c"] != actual["c"]:
        return spec, None
    if pat.label == "코드 범례" and spec["block_height"] != 1:
        return spec, None
    return pat.spec, pat.note


def recover(path, res):
    """일반 표 인식이 0명이거나 여러 줄에 걸친 급여를 빠뜨렸을 때만 사용한다."""
    if res.errors or res.kind not in ("xlsx", "xlsm", "csv", "xls"):
        return False
    from .grid import source_grids
    from .extract import FileResult
    grids = source_grids(path)
    changed = False
    for g in grids:
        if g.hidden_sheet or g.ncols > 256 or g.nrows < 4:
            continue
        current = list(res.records) if len(grids) == 1 else [
            r for r in res.records if r.row_source and r.row_source.sheet == g.sheet]
        partial = FileResult(res.file, res.kind, records=current[:])
        if not _recover_one(g, partial):
            continue
        if current:
            existing = {id(r) for r in current}
            pos = next(i for i, r in enumerate(res.records) if id(r) in existing)
            res.records[:] = [r for r in res.records if id(r) not in existing]
            res.records[pos:pos] = partial.records
        else:
            res.records.extend(partial.records)
        res.tables[:] = [t for t in res.tables if t.sheet != g.sheet] + partial.tables
        res.skipped[:] = [s for s in res.skipped if not s.startswith(f"'{g.sheet}':")] + partial.skipped
        changed = True
    return changed


def _recover_one(g, res):
    if res.records and not all(any(q.startswith(("직원 한 명이 2줄보다 긴 블록", "둘째 줄의 금액 항목"))
                                   for q in r.questions) for r in res.records):
        return False
    from .llm import layout
    from .extract import TableInfo
    from .verify import run_checks
    vid = "grid:" + g.sheet
    pat = identify(g, vid) or _stacked(g, vid)
    if not pat:
        return False
    try:
        parsed = layout.apply(pat.spec, {vid: g}, rule=pat.label)
    except layout.SpecError:
        return False
    records = parsed.records
    if (parsed.errors or parsed.unread or len(records) != len(pat.starts)
            or [r.row_source.row for r in records] != pat.starts):
        return False
    if res.records and [(r.row_source, r.employee.name) for r in res.records] != [(r.row_source, r.employee.name) for r in records]:
        return False
    for r in records:
        if not (r.period and r.workplace_source and r.pay_date):
            return False
        if any(a is None or a.value is None for a in (r.gross, r.deduction_total, r.net)):
            return False
        run_checks(r)
        if not r.checks or not all(c.ok for c in r.checks):
            return False
        r.checks.clear()
        r.notes.append(pat.note)
        if pat.label == "다단 급여대장":
            r.questions.append(f"여러 줄 급여대장 배치 확인 — {pat.note}. 지급·공제와 합계가 같은 직원의 값인지 확인")
        if not (r.employee.birth or r.employee.emp_no):
            r.questions.append("새 양식에서 생년월일·사번을 읽지 못함 — 동명이인 여부와 식별 정보 확인")
    res.records[:] = records
    res.skipped[:] = parsed.skipped
    res.tables[:] = [TableInfo(g.sheet, pat.label, pat.header_row, len(records), records[0].period, pat.note)]
    return True
