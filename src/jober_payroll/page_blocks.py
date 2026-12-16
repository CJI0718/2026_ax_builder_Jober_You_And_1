"""같은 모양의 다단 헤더와 직원 블록을 원본 위에서 대조한다. 빈 줄의 길이는 고정하지 않는다."""
from __future__ import annotations

from .normalize import parse_amount

PARTIAL = "여러 줄 급여대장에서 일부 줄만 읽었어요."


def mark_partial(g, records):
    """일부 제목이 우연히 한 줄짜리 표처럼 읽혀도 미완성인 채 통과시키지 않는다."""
    if not records:
        return
    from .llm.titles import IDS, VOCAB
    parts = title_structure(g, IDS, VOCAB)
    if not parts:
        return
    height, rows, labels = parts
    col = next(c for label, (_, c) in labels.items() if IDS.get(label) == "성명")
    expected = set(rows)
    if not all(r.row_source and r.row_source.col == col and r.row_source.row in expected for r in records):
        return
    money = [(dr, c) for label, (dr, c) in labels.items() if label not in IDS]

    def complete(rec):
        amounts = [rec.gross, rec.deduction_total, rec.net, *(item.amount for item in rec.items)]
        found = {(a.source.row, a.source.col) for a in amounts if a and a.source and a.value is not None}
        return found == {(rec.row_source.row + dr, c) for dr, c in money}
    if len(rows) == len(records) and all(complete(r) for r in records):
        return
    for rec in records:
        rec.questions.append(f"{PARTIAL} 직원 한 명당 {height}행의 지급·공제 항목과 합계를 확인해 주세요.")


def starts(g, top, height, name_col, *, strict=False):
    """모든 줄이 헤더·직원·공백으로 설명되어야 한다. 다음 쪽이 다르면 배치를 돌려쓰지 않는다."""
    from .extract import _is_name
    if (g.uncached and (strict or len(g.uncached) != 1)) or top + height * 3 - 1 > g.nrows:
        return
    head = [g.row_values(i) for i in range(top, top+height)]
    columns = [[c for c, _ in row] for row in head]
    if not all(head) or any(c in g.hidden_cols for row in columns for c in row):
        return
    if strict and (g.hidden_rows or g.hidden_cols):
        return
    r = top
    found = []
    need_person = False
    while r <= g.nrows:
        first = g.row_values(r)
        if not first:
            r += 1
            continue
        if first == head[0]:
            if need_person:
                return
            for dr, line in enumerate(head):
                if r + dr in g.hidden_rows or g.row_values(r + dr) != line:
                    return
                if any(g.cell(r+dr, c).strike or g.cell(r+dr, c).formula for c, _ in line):
                    return
            need_person = True
        else:
            if not _is_name(g.get(r, name_col)):
                return
            for dr, expected in enumerate(columns):
                line = g.row_values(r+dr)
                # 엑셀에 식만 저장된 한 칸도 자리가 있다는 근거다. 계산하거나 0으로 간주하지 않는다.
                actual = {c for c, _ in line} | {c for rr, c in g.uncached if rr == r+dr}
                if actual != set(expected):
                    return
                if strict and any(g.cell(r+dr, c).strike or g.cell(r+dr, c).formula for c in expected):
                    return
            found.append(r)
            need_person = False
        r += height
    if len(found) >= 2 and not need_person:
        return found


def title_structure(g, ids, vocab):
    """어휘가 허용된 다단 표만 분리한다. 개인 정보와 원본 행·열 위치는 요청에 포함하지 않는다."""
    from .extract import _norm_birth
    from .normalize import valid_birth
    if g.kind not in ("xlsx", "xls", "csv") or g.ncols > 256 or g.nrows < 6:
        return
    for top in range(1, min(30, g.nrows) + 1):
        row = g.row_values(top)
        identity = {ids[v]: c for c, v in row if isinstance(v, str) and v in ids}
        if set(identity) != {"성명", "생년월일"}:
            continue
        labels = {}
        for dr in range(5):
            line = g.row_values(top+dr)
            if not line or any(not isinstance(v, str) or (v not in vocab and (dr or v not in ids)) for c, v in line):
                break
            for c, v in line:
                if v in labels:
                    return
                labels[v] = (dr, c)
        else:
            dr = 5
        if dr < 2 or not 7 <= len(labels) <= 18 or sum(v in ids for v in labels) != 2:
            return
        if any(parse_amount(v).value is not None for r in range(1, top) for _, v in g.row_values(r)):
            return
        rows = starts(g, top, dr, identity["성명"], strict=True)
        if not rows:
            return
        for r in rows:
            if not valid_birth(_norm_birth(g.get(r, identity["생년월일"])) or ""):
                return
            if any(parse_amount(g.get(r+i, c), dash_is_zero=True).value is None
                   for v, (i, c) in labels.items() if v not in ids):
                return
        return dr, rows, labels
