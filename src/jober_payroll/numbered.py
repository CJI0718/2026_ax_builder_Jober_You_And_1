"""① 성명 / ② 주민앞자리처럼 헤더가 한 직원 안에서의 행 번호를 설명하는 엑셀 표."""
from __future__ import annotations

from collections import Counter
import re

from . import headers as H
from .context import missing_workplace
from .extract import TableInfo, _is_name, _is_total
from .normalize import calendar_date, parse_amount
from .patterns import _field, _TOTALS

LABEL = "번호가 있는 직원 블록"
_NUM = "①②③④⑤"
_PART = re.compile(r"([①②③④⑤])\s*([^①②③④⑤]+)")
_IGNORE = {"주민앞자리", "입퇴사일", "지급은행", "계좌번호", "부양가족", "신고상태", "근태요약", "세무구분", "고용구분"}
_PAY = {"연장": "연장근로수당", "야간": "야간근로수당", "휴일": "휴일근로수당", "차량": "자가운전보조금",
        "정기상여": "상여금"}


def _lines(value):
    return [(_NUM.index(n), name.strip()) for n, name in _PART.findall(str(value))]


def _header(g):
    for h in range(2, min(35, g.nrows) + 1):
        if h in g.hidden_rows:
            continue
        cols = {c: _lines(v) for c, v in g.row_values(h) if c not in g.hidden_cols}
        first = {c: H.lookup(parts[0][1]) for c, parts in cols.items() if parts and not parts[0][0]}
        if not all(list(first.values()).count((H.ID, k)) == 1 for k in ("성명", "사번")):
            continue
        ids = {item[1]: c for c, item in first.items() if item and item[0] == H.ID}
        # 직원 인적사항 열에서 각 행의 실제 번호를 읽는다. 합계 칸에 쓰인 ①②③은 열 순번일 수 있다.
        second = _lines(g.get(h + 1, ids["성명"]))
        depth = 2 if second and second[0][0] >= 2 else 1
        if depth == 2:
            for c in cols:
                lower = g.get(h + 1, c)
                if lower and "공란" not in str(lower):
                    cols[c].extend(_lines(lower))
        name_lines = [i for i, _ in cols[ids["성명"]]]
        if (2 <= len(name_lines) <= 5 and name_lines == list(range(len(name_lines)))
                and name_lines == [i for i, _ in cols[ids["사번"]]]):
            return h, depth, len(name_lines), ids, cols


def _employees(g, first, height, ids):
    starts, seen = [], set()
    r = first
    while r <= g.nrows:
        if r in g.hidden_rows or not g.row_values(r):
            r += 1
            continue
        code, name = g.get(r, ids["사번"]), g.get(r, ids["성명"])
        if not name and (_is_total(code) or re.search(r"(?:소|합|총)\s*계(?:\]|\s|\(|$)", str(code))):
            r += 1
            continue
        if str(code).startswith("※") and "참고" in str(code):
            # 하단 참고표를 직원으로 읽지 않는다. 뒤에 직원 또는 직원과 유사한 금액 행이 있으면 중단한다.
            if any(_is_name(g.get(j, ids["성명"])) and sum(parse_amount(x).value is not None
                    for _, x in g.row_values(j)) >= 2 for j in range(r, g.nrows + 1)):
                return
            break
        if (not _is_name(name) or not re.fullmatch(r"(?=.*\d)[A-Za-z0-9_-]{2,36}", str(code))
                or str(code) in seen or r + height - 1 > g.nrows
                or any(j in g.hidden_rows for j in range(r, r + height))):
            return
        # 같은 블록 안에 다음 직원의 사번과 이름이 보이면 행 수가 잘못 매겨진 표다.
        if any(_is_name(g.get(j, ids["성명"])) and re.fullmatch(r"[A-Za-z]+[-_]\d+", str(g.get(j, ids["사번"])))
               for j in range(r + 1, r + height)):
            return
        starts.append(r)
        seen.add(str(code))
        r += height
    if len(starts) >= 2 and starts[0] == first:
        return starts


def _total_dr(g, starts, height, col):
    offsets = set()
    for top in starts:
        rows = [dr for dr in range(height) if g.get(top + dr, col) is not None]
        if len(rows) != 1 or parse_amount(g.get(top + rows[0], col)).value is None:
            return
        offsets.add(rows[0])
    return next(iter(offsets)) if len(offsets) == 1 else None


def _money_fields(g, starts, c, dr, text, side):
    names = [part.strip() for part in text.split("/")]
    if not all(names) or len(names) > 4:
        return
    if len(names) > 1:
        for top in starts:
            v = g.get(top + dr, c)
            pieces = str(v).split("/")
            if len(pieces) != len(names) or any(parse_amount(t, dash_is_zero=True).value is None for t in pieces):
                return
    fields = []
    for i, label in enumerate(names):
        known = H.lookup(label) if H.how(label) == "사전" else None
        if known and known[0] in (H.PAY, H.DED) and known[0] != side:
            return
        std = known[1] if known and known[0] == side else None
        if not std and side == H.PAY:
            std = _PAY.get(H.norm(label))
        if "정산" in label:
            std = None
        f = _field(label, dr, c, (side, std))
        if len(names) > 1:
            f["part"] = i
        fields.append(f)
    return fields


def proposal(g, vid):
    if g.kind not in ("xlsx", "xls") or g.uncached or g.ncols > 256:
        return
    head = _header(g)
    if not head:
        return
    h, depth, height, ids, cols = head
    starts = _employees(g, h + depth, height, ids)
    if not starts:
        return
    fields = []
    side = None
    for c in sorted(cols):
        heading = g.get(h - 1, c)
        if heading is not None:
            side = H.group_role(heading)
        parts = cols[c]
        if not parts:
            # 참고 합계, 비고는 금액이 아니다. 다른 열은 무시하지 않는다.
            if not re.search(r"참고|비고|메모", str(g.get(h, c))):
                return
            continue
        hit = H.lookup(parts[0][1])
        if hit and hit[0] in _TOTALS:
            dr = _total_dr(g, starts, height, c)
            if dr is None or len(parts) != 1:
                return
            fields.append(_field(parts[0][1], dr, c, hit))
            continue
        used = set()
        for dr, label in parts:
            if dr >= height or dr in used:
                return
            used.add(dr)
            if H.norm(label) in _IGNORE:
                continue
            if c in ids.values() and not dr:
                fields.append(_field(label, dr, c, hit))
            elif H.norm(label) in ("부서직급", "부서직위"):
                fields.extend({**_field(k, dr, c, (H.ID, k)), "part": i} for i, k in enumerate(("부서", "직위")))
            elif side in (H.PAY, H.DED):
                fs = _money_fields(g, starts, c, dr, label, side)
                if not fs:
                    return
                fields.extend(fs)
            else:
                return
        if any(g.get(top + dr, c) is not None for top in starts for dr in range(height) if dr not in used):
            return
    if any(c not in cols and c not in g.hidden_cols
           for top in starts for dr in range(height) for c, _ in g.row_values(top + dr)):
        return
    roles = Counter(f["role"] for f in fields)
    if not all(roles[k] == 1 for k in _TOTALS) or not roles[H.PAY] or not roles[H.DED]:
        return
    return dict(views=[vid], block_height=height, start_rows=starts, first_data_row=starts[0], fields=fields), h


def recover(g, vid, res):
    """원본의 불일치는 그대로 보여 준다. 원본에서 합계와 직원 행을 전부 읽은 경우만 검토 후보로 둔다."""
    from .llm import layout
    if res.records:
        return False
    match = proposal(g, vid)
    if not match:
        return False
    spec, h = match
    try:
        parsed = layout.apply(spec, {vid: g}, rule=LABEL)
    except layout.SpecError:
        return False
    starts, height = spec["start_rows"], spec["block_height"]
    if parsed.errors or parsed.unread or [r.row_source.row for r in parsed.records] != starts:
        return False
    info = f"원본 {h}행의 번호에 따라 직원당 {height}행을 묶고 소계와 숨긴 행을 제외했어요."
    _, _, _, _, columns = _header(g)
    spans = [(dr, c) for c, labels in columns.items() for dr, label in labels if H.norm(label) == "입퇴사일"]
    for r in parsed.records:
        if (not r.employee.emp_no or not r.period or not r.pay_date or missing_workplace(r.workplace)
                or any(a is None or a.value is None for a in (r.gross, r.deduction_total, r.net))):
            return False
        if len(spans) == 1:
            dr, c = spans[0]
            cell = g.cell(r.row_source.row + dr, c)
            if cell:
                span = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\s*[~～]\s*(재직|위촉|\d{4}-\d{2}-\d{2})", str(cell.value).strip())
                if span and calendar_date(span[1]) and (
                        span[2] in ("재직", "위촉") or (calendar_date(span[2]) and span[2] >= span[1])):
                    r.employee.join_date = span[1]
                    r.employee.leave_date = span[2] if span[2] not in ("재직", "위촉") else None
                    r.notes.append(f"입·퇴사일 근거 {cell.ref.label()} · {cell.value}")
        r.notes.append(info)
        r.questions.append("여러 줄 급여대장 배치 확인 — " + info + " 지급·공제 칸의 순서와 사번을 대조해 주세요.")
    res.records[:] = parsed.records
    res.skipped[:] = parsed.skipped
    res.tables[:] = [TableInfo(g.sheet, LABEL, h, len(starts), parsed.records[0].period, info)]
    return True
