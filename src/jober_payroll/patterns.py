"""원본에 적힌 코드 범례와 반복 명세서 라벨을 이용하는 보조 규칙.

표가 분명할 때만 셀 위치를 만드는 단계다. 급여 금액은 Grid에서만 읽는다.
코드 해석이 유일하지 않거나, 카드 라벨이 직원마다 달라지면 추측하지 않는다.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, replace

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


_CODE = r"[A-Za-z][A-Za-z0-9_\-]{1,15}"
_DEFINITION = re.compile(
    rf"(?:(?:항목|코드)\s+)?({_CODE})\s*(?:[:：=]\s*(.{{1,20}}?)|"
    r"(?:은|는)\s+(.{1,20}?)(?:을|를)\s+(?:나타냅니다|의미합니다))\.?"
)
_MENTION = re.compile(rf"(?:(?:항목|코드)\s+)?({_CODE})\s*(?=[:：=]|은|는)")


def _literal(meaning):
    return H.how(meaning) == "사전" or meaning.replace(" ", "") in ("사원이름", "직원이름", "근로자이름")


def legend(g):
    """같은 시트의 두 칸 범례 또는 완결된 정의문. 취소·숨김·중복 설명은 근거에서 뺀다."""
    out, counts = {}, Counter()
    for r in range(1, g.nrows + 1):
        vals = g.row_values(r)
        if len(vals) == 1 and isinstance(vals[0][1], str):
            text = vals[0][1].strip()
            match = _DEFINITION.fullmatch(text)
            if not match:
                # "F01은 식대가 아닙니다"처럼 확정할 수 없는 주석도 중복 여부에 포함한다.
                if mention := _MENTION.match(text):
                    counts[mention[1].casefold()] += 1
                continue
            code, meaning = match[1], (match[2] or match[3]).strip()
        elif len(vals) == 2 and all(isinstance(v, str) for _, v in vals):
            code, meaning = (v.strip() for _, v in vals)
            if not re.fullmatch(_CODE, code):
                continue
        else:
            continue
        counts[code.casefold()] += 1
        if (r in g.hidden_rows or any(c in g.hidden_cols or g.cell(r, c).strike
                                     or g.cell(r, c).formula for c, _ in vals)):
            continue
        # 일반 헤더 사전은 괄호 내용을 지운다. '기본급(이전)'을 현행 범례로 쓰지 않는다.
        if re.fullmatch(r"[가-힣][가-힣0-9 ]{0,19}", meaning) and _literal(meaning):
            out[code] = meaning
    return {k: v for k, v in out.items() if counts[k.casefold()] == 1}


def _field(label, dr, col, hit):
    role, std = hit
    return {"label": str(label), "dr": dr, "c": col, "role": role,
            "std": None if role in _TOTALS else std}


def _complete(fields, require_id=True):
    """인적사항과 지급·공제 내역, 세 합계 모두를 원본에서 유일하게 가리켜야 한다."""
    keys = [(f["role"], f["std"]) for f in fields]
    return (len(keys) == len(set(keys)) and {f["role"] for f in fields} == _ROLES
            and (H.ID, "성명") in keys and (not require_id or any((H.ID, s) in keys for s in ("생년월일", "사번"))))


def _covered(g, used, top, *, allow_formula=False):
    """알아보지 못한 금액이나 계산되지 않은 셀이 하나라도 있으면 이 규칙으로 확정하지 않는다."""
    if g.uncached and not allow_formula:
        return False
    for (r, c), cell in g.cells.items():
        if r >= top and (r, c) not in used and parse_amount(cell.value).value is not None:
            return False
    return True


def _codes(g, vid):
    from .period_columns import references
    codes = legend(g)
    if len(codes) < 5:
        return
    for h in range(1, min(30, g.nrows) + 1):
        names = [(c, str(v).strip()) for c, v in g.row_values(h)]
        if len(names) < 7 or sum(label in codes for _, label in names) < 5:
            continue
        if h in g.hidden_rows or any(g.cell(h, c).strike or g.cell(h, c).formula for c, _ in names):
            return
        refs = references(g, h)
        raw = dict(names)
        # 동일 코드의 유일한 현재 열과 명시적인 전월·누계 접미어가 모두 있어야 한다.
        for c, current in refs.items():
            if (c in g.hidden_cols or current is None or raw.get(current) not in codes
                    or not re.fullmatch(re.escape(raw[current]) + r"\s*[(（](?:전월|직전월|누계)[)）]", raw[c])):
                return
        fields = []
        for c, label in names:
            if c in refs:
                continue
            meaning = codes.get(label, label)
            hit = H.lookup(meaning)
            if (not hit or hit[0] not in _ROLES or not _literal(meaning)
                    or (label not in codes and hit[0] != H.ID)
                    or (label in codes and H.lookup(label) not in (None, hit))):
                return
            fields.append(_field(label, 0, c, hit))
        if not _complete(fields) or not set(refs.values()) <= {f["c"] for f in fields if f["role"] != H.ID}:
            return
        name_col = next(f["c"] for f in fields if f["std"] == "성명")
        starts = []
        for r in range(h + 1, g.nrows + 1):
            if not g.get(r, name_col) or not any(
                    parse_amount(g.get(r, f["c"])).value is not None for f in fields if f["role"] in _TOTALS):
                break
            starts.append(r)
        used = {(r, f["c"]) for r in starts for f in fields}
        used.update((r, c) for r in starts for c in refs)
        if len(starts) < 2 or not _covered(g, used, h + 1):
            return
        spec = {"views": [vid], "first_data_row": starts[0], "block_height": 1, "fields": fields}
        n = sum(f["label"] in codes for f in fields)
        note = f"원본 {g.sheet} {h}행의 코드 {n}개를 같은 시트의 범례와 대조함"
        if refs:
            note += f" · 전월·누계 비교 열 {len(refs)}개 제외"
        return Pattern("코드 범례", spec, starts, note, h)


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
    from . import page_blocks
    for h in range(1, min(30, g.nrows) + 1):
        header = g.row_values(h)
        # 첫 줄에는 세 합계만, 뒤의 줄들에 세부 항목을 배치한 인쇄형도 있다.
        if not any((hit := H.lookup(v)) and hit[0] in (H.PAY, H.DED, H.GROSS, H.DEDTOT, H.NET)
                   for _, v in header):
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
                pages = page_blocks.starts(g, h, height, name["c"])
                starts = pages or list(range(first, g.nrows + 1, height))
                if len(starts) < 2 or not all(_is_name(g.get(r, name["c"])) for r in starts):
                    continue
                used = {(r + f["dr"], f["c"]) for r in starts for f in fields}
                details = {(r + f["dr"], f["c"]) for r in starts for f in fields if f["role"] in (H.PAY, H.DED)}
                gap = bool(pages and len(pages) >= 3 and len(g.uncached) == 1 and set(g.uncached) <= details)
                if not _covered(g, used, first, allow_formula=gap):
                    continue
                spec = {"views": [vid], "first_data_row": first, "block_height": height, "fields": fields}
                if pages:
                    spec["start_rows"] = pages
                offset = g.cell(1, 1).ref.row - 1 if g.kind == "pdf" and g.section_title else 0
                return Pattern("다단 급여대장", spec, starts, f"원본 {g.sheet} {h+offset}~{first-1+offset}행의 항목과 "
                               f"직원별 {height}행 블록이 같은 배치로 반복됨", h)


_BLOCK_META = {"주민앞자리", "지급은행", "계좌번호", "부양가족", "정산내역", "확인"}
_BLOCK_TERMS = {"입사일자": (H.ID, "입사일"), "직무수당": (H.PAY, "직책수당"),
                "차량보조": (H.PAY, "자가운전보조금")}


def _block_fields(g, h, height):
    """헤더의 각 줄을 같은 순서의 직원 행과 연결한다. 계좌와 주민번호는 옮기지 않는다."""
    from .llm.layout import tokens
    fields, meta = [], set()
    for dr in range(height):
        row = g.row_values(h + dr)
        if not row:
            return
        for c, v in row:
            if not isinstance(v, str) or c in g.hidden_cols:
                return
            if H.norm(v) in _BLOCK_META:
                meta.add((dr, c))
                continue
            parts = tokens(v)
            if len(parts) > 4:
                return
            side = None
            for i, label in enumerate(parts):
                hit = _BLOCK_TERMS.get(H.norm(label))
                if hit is None and H.how(label) == "사전":
                    hit = H.lookup(label)
                if not hit or hit[0] not in _ROLES:
                    return
                f = _field(label, dr, c, hit)
                if len(parts) > 1:
                    if hit[0] not in (H.PAY, H.DED) or (side and side != hit[0]):
                        return
                    side = hit[0]
                    f["part"] = i
                fields.append(f)
    if any("part" in f for f in fields) and _complete(fields):
        return fields, meta


def _paired(g, vid):
    """같은 칸 안의 순서는 합계로 확인할 수 없으므로 인쇄된 헤더와 값의 개수를 모두 대조한다."""
    from .extract import _is_name
    from .llm.layout import tokens
    if g.uncached or g.hidden_rows or g.ncols > 256:
        return
    for h in range(1, min(30, g.nrows) + 1):
        if not any(H.lookup(v) == (H.ID, "성명") for _, v in g.row_values(h)):
            continue
        for height in range(2, 6):
            result = _block_fields(g, h, height)
            if not result:
                continue
            fields, meta = result
            name = next(f for f in fields if f["std"] == "성명")
            keys = [f for f in fields if f["std"] in ("사번", "생년월일")]
            shared = Counter((f["dr"], f["c"]) for f in fields if "part" in f)
            used = {(f["dr"], f["c"]) for f in fields} | meta
            first = h + height
            starts, seen = [], set()
            for top in range(first, g.nrows + 1, height):
                if not _is_name(g.get(top, name["c"])):
                    break
                key = tuple(g.get(top + f["dr"], f["c"]) for f in keys)
                if not all(key) or key in seen:
                    break
                seen.add(key)
                if any((dr, c) not in used for dr in range(height) for c, _ in g.row_values(top + dr)):
                    break
                for (dr, c), n in shared.items():
                    pieces = tokens(g.get(top + dr, c))
                    if len(pieces) != n or any(parse_amount(t, dash_is_zero=True).value is None for t in pieces):
                        break
                else:
                    starts.append(top)
                    continue
                break
            if len(starts) < 2:
                continue
            end = starts[-1] + height
            if end <= g.nrows:
                # 합계 블록 하나만 허용한다. 세 합계 외의 숫자나 다른 직원이 있으면 중단한다.
                if (end + height <= g.nrows or not any(re.fullmatch(r"(?:총|합)\s*계\s*(?:\(\s*총?\s*\d+\s*명\s*\))?",
                        str(v).strip()) for _, v in g.row_values(end))):
                    continue
                coords = {(end + f["dr"], f["c"]) for f in fields if f["role"] in _TOTALS}
                if any((r, c) not in coords and not re.fullmatch(r".*(?:합\s*계|총\s*계).*", str(v))
                       for r in range(end, g.nrows + 1) for c, v in g.row_values(r)):
                    continue
                if any(parse_amount(g.get(r, c)).value is None for r, c in coords):
                    continue
            spec = {"views": [vid], "first_data_row": first, "block_height": height, "fields": fields}
            return Pattern("한 칸 여러 금액", spec, starts, f"원본 {g.sheet} {h}~{first - 1}행의 항목 순서대로 "
                           f"직원별 {height}행에서 {len(shared)}개 칸의 금액을 나누어 읽음", h)


def _printed_parts(g, spec, vid):
    """모델이 같은 셀의 순서를 뒤집었을 때만 인쇄 순서를 복원한다. 직원 범위는 바꾸지 않는다."""
    pat = _paired(g, vid)
    if not pat or pat.spec["block_height"] != spec["block_height"]:
        return spec, None
    starts = spec.get("start_rows")
    if isinstance(starts, dict):
        starts = starts[vid]
    if (starts and starts != pat.starts) or (not starts and spec["first_data_row"] != pat.starts[0]):
        return spec, None

    def key(f):
        return f["dr"], f["c"], f["role"], f.get("std")

    order = {key(f): f for f in pat.spec["fields"] if "part" in f}
    shared = [f for f in spec["fields"] if f.get("part") is not None]
    if len(shared) != len(order) or set(map(key, shared)) != set(order):
        return spec, None
    if all(order[key(f)]["part"] == f["part"] and order[key(f)]["label"] == f["label"] for f in shared):
        return spec, None
    fields = [order[key(f)] if f.get("part") is not None else f for f in spec["fields"]]
    return {**spec, "fields": fields}, pat.note + " · 원본 헤더에 따라 같은 칸의 항목 순서를 바로잡음"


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
    if proposal["dr"]:
        return spec, None
    if any(f.get("part") is not None for f in fields):
        return _printed_parts(g, spec, vid)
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
    if res.kind == "pdf" and not res.records and not res.errors:
        from . import pdf_blocks
        return pdf_blocks.recover(path, res)
    if res.errors or res.kind not in ("xlsx", "xlsm", "csv", "xls", "docx", "hwpx", "hwp"):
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
            if len(grids) == 1 and current:
                from .page_blocks import mark_partial
                mark_partial(g, current)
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
    from .llm import layout
    from .extract import TableInfo
    from .verify import run_checks
    vid = "grid:" + g.sheet
    incomplete = all(any(q.startswith(("직원 한 명이 2줄보다 긴 블록", "둘째 줄의 금액 항목"))
                         for q in r.questions) for r in res.records)
    if g.kind in ("docx", "hwpx", "hwp", "pdf"):
        if not incomplete:
            return False
        pat = _stacked(g, vid)
    elif incomplete:
        pat = identify(g, vid) or _paired(g, vid) or _stacked(g, vid)
    elif all(any(a is None or a.value is None for a in (r.gross, r.deduction_total, r.net))
             for r in res.records):
        pat = _paired(g, vid)
    else:
        return False
    if incomplete and (not pat or pat.label == "다단 급여대장"):
        # 명시적으로 반영을 보류한 마지막 정산 메모는 직원 행이 아니다.
        # 원본은 그대로 두며, pipeline의 check_pending이 해당 시트에 별도의 경고를 붙인다.
        from .sheets import pending_note
        last = g.row_values(g.nrows)
        if len(last) <= 2 and pending_note(last) and g.nrows not in g.hidden_rows:
            trimmed = replace(g, nrows=g.nrows-1, cells={k: v for k, v in g.cells.items() if k[0] < g.nrows})
            # 마지막 쪽만 일정한 간격으로 보일 때도 첫 쪽부터 모두 대조한 후보를 우선한다.
            candidate = _stacked(trimmed, vid)
            if candidate and candidate.spec.get("start_rows"):
                g, pat = trimmed, candidate
    if g.kind in ("docx", "hwpx", "hwp", "pdf") and (not pat or not pat.spec.get("start_rows")):
        return False
    if not pat:
        from . import numbered
        return numbered.recover(g, vid, res)
    try:
        parsed = layout.apply(pat.spec, {vid: g}, rule=pat.label)
    except layout.SpecError:
        return False
    records = parsed.records
    if parsed.errors or parsed.unread or len(records) != len(pat.starts):
        return False
    if g.pdf_people:
        if [(r.row_source.page, r.row_source.row) for r in records] != list(g.pdf_people):
            return False
    elif g.kind == "pdf" and g.section_title:
        # 구역 안의 행과 원본 쪽에서의 행이 다르므로 실제 직원 칸의 주소로 비교한다.
        for rec, start in zip(records, pat.starts):
            cell = g.cell(start, rec.row_source.col)
            if not cell or cell.ref != rec.row_source:
                return False
    elif [r.row_source.row for r in records] != pat.starts:
        return False
    if res.records and [(r.row_source, r.employee.name) for r in res.records] != [(r.row_source, r.employee.name) for r in records]:
        return False
    failed = []
    for r in records:
        # 인쇄된 두 줄 표는 지급일이 비어도 직원 내역을 보존한다. 지급일 누락은 검산에서 보류한다.
        printed_rows = pat.label == "다단 급여대장" and (g.print_layout == "stacked" or g.section_title)
        if not (r.period and r.workplace_source and (r.pay_date or printed_rows)):
            return False
        if any(a is None or a.value is None for a in (r.gross, r.deduction_total, r.net)):
            return False
        # 합계 불일치 질문은 실제 검증에서 한 번만 붙인다. 담당자가 나중에 고친 금액도 재검산한다.
        probe = replace(r, questions=[], checks=[])
        run_checks(probe)
        if len(probe.checks) != 3 or any(c.ok is None for c in probe.checks):
            return False
        if not all(c.ok for c in probe.checks):
            failed.append(r)
    if failed:
        # 손상된 원본에서 추정한 배치를 확정하지 않는다. 원문이 유일하고 나머지 직원이 같은 배치를
        # 뒷받침할 때만 '확인용'으로 복원한다. 한 칸 안에서 금액을 나누는 경우는 적용하지 않는다.
        # 쪽 단위 PDF는 2명만 있어도 표제와 두 줄의 실제 열 위치를 모두 대조한 경우에만 보류로 표시한다.
        min_rows = 2 if g.print_layout == "stacked" and pat.spec.get("start_rows") else 3
        if (len(failed) != 1 or len(records) < min_rows or pat.label not in ("다단 급여대장", "코드 범례", "세로 명세")
                or any("part" in field for field in pat.spec["fields"])):
            return False
        res.skipped.append(f"'{g.sheet}': {failed[0].row_source.short()}에서 시작하는 직원의 검산 불일치로 "
                           "이 표의 모든 직원은 원본 대조가 필요합니다.")
    for r in records:
        r.notes.append(pat.note)
        if failed:
            r.questions.append("반복 양식의 합계 오류로 배치 대조 필요 — 한 직원의 검산이 맞지 않아 "
                               "원본의 항목 위치와 금액을 대조한 뒤 확인해 주세요.")
        if pat.label in ("다단 급여대장", "한 칸 여러 금액"):
            r.questions.append(f"여러 줄 급여대장 배치 확인 — {pat.note}. 지급·공제와 합계가 같은 직원의 값인지 확인")
        if not (r.employee.birth or r.employee.emp_no):
            r.questions.append("새 양식에서 생년월일·사번을 읽지 못함 — 동명이인 여부와 식별 정보 확인")
    res.records[:] = records
    res.skipped.extend(parsed.skipped)
    res.tables[:] = [TableInfo(g.sheet, pat.label, pat.header_row, len(records), records[0].period, pat.note)]
    return True
