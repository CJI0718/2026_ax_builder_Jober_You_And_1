"""한영 2줄 헤더와 같은 달의 부서 요약표를 원본 위치로 대조한다."""
from __future__ import annotations

from collections import Counter
import re

from . import headers as H
from .context import find_pay_date, find_workplace, missing_workplace

# 영문 약어를 단독으로 표준화하지 않는다. 같은 열의 한글 명칭까지 일치할 때만 보완한다.
_PAIRS = {
    "emp_id": (H.ID, "사번"), "nps_ee": (H.DED, "국민연금"), "nhi_ee": (H.DED, "건강보험"),
    "ei_ee": (H.DED, "고용보험"), "ltc_ee": (H.DED, "장기요양보험"),
    "car_allowance": (H.PAY, "자가운전보조금"), "fixed_ot": (H.PAY, "연장근로수당"),
}
_TRANSLATIONS = {"고정연장수당": (H.PAY, "연장근로수당"), "인센티브": (H.PAY, "상여금")}
_ROLES = {H.PAY, H.DED, H.GROSS, H.NET, H.DEDTOT, H.ID}


def header(g, h):
    """영문/한글 순서는 무관. 반환값은 양쪽에서 의미가 일치하는 열과 충돌 안내문."""
    if g.transposed or g.kind not in ("xlsx", "xls", "xlsm") or h < 1 or h >= g.nrows:
        return {}, None
    top, lower = dict(g.row_values(h)), dict(g.row_values(h + 1))
    pair = [(c, a.strip(), b.strip()) for c, a in top.items()
            if isinstance(a, str) and isinstance(b := lower.get(c), str)]
    if len(pair) < 5 or h in g.hidden_rows or h + 1 in g.hidden_rows:
        return {}, None
    agreed, issues = {}, []
    for c, a, b in pair:
        en, ko = (a, b) if a.isascii() else (b, a)
        if not (en.isascii() and re.search(r"[A-Za-z]", en) and re.search(r"[가-힣]", ko)):
            continue
        x = _PAIRS.get(en.lower()) or H.lookup(en)
        y = _TRANSLATIONS.get(H.norm(ko)) or H.lookup(ko)
        if x and x == y and x[0] in _ROLES:
            agreed[c] = x
        elif ((x and y and x != y) or (H.other_person(en) and y == (H.ID, "성명"))
              or (H.other_person(ko) and x == (H.ID, "성명"))
              or (y and y[0] == H.DED and re.search(r"(?:_er$|employer)", en, re.I))):
            issues.append(f"{c}열 {a} / {b}")
    roles = {k for k, _ in agreed.values()}
    if len(agreed) < 5 or len(roles & {H.NET, H.GROSS, H.DEDTOT}) < 2:
        return {}, None
    if len(agreed) != len(set(agreed.values())):
        issues.append("같은 항목이 여러 열에 있음")
    warning = None
    if issues:
        warning = f"한영 열 제목이 맞지 않음 ({g.sheet} {h}~{h + 1}행) — " + ", ".join(issues[:3])
    return agreed, warning


def apply_fields(g, spec, fields):
    """AI가 서로 바꾼 항목은 양쪽 원문이 일치하는 곳만 바로잡는다. 금액 위치는 움직이지 않는다."""
    if (spec["block_height"] != 1 or spec.get("start_rows") or not spec.get("first_data_row")
            or any(f.get("part") is not None for f in fields)):
        return None, None
    agreed, warning = header(g, spec["first_data_row"] - 2)
    changes = []
    for f in fields:
        if f["c"] not in agreed or warning:
            continue
        role, std = agreed[f["c"]]
        if role not in (H.PAY, H.DED) or f["role"] != role or f.get("std") == std:
            continue
        f["std"] = std
        changes.append(f"{f['c']}열 {std}")
    return ("한영 열 제목으로 배치표 보완 — " + ", ".join(changes) if changes else None), warning


def _headcounts(g):
    """부서코드별 인원을 읽되 중복 코드와 잘못된 숫자는 쓰지 않는다."""
    for r in range(1, min(10, g.nrows + 1)):
        labels = {str(v).split("/")[0].strip().lower(): c for c, v in g.row_values(r)}
        cc, n = labels.get("cost_center"), labels.get("headcount")
        if not cc or not n or {cc, n} & g.hidden_cols or r in g.hidden_rows:
            continue
        counts = {}
        for row in range(r + 1, g.nrows + 1):
            val = str(g.get(row, cc) or "").strip()
            if not val or re.fullmatch(r"(?:grand )?total|합계|총계", val, re.I):
                continue
            code, num = val.split()[0], g.get(row, n)
            if (code in counts or not isinstance(num, (int, float)) or not 0 < num <= 1_000_000
                    or not float(num).is_integer() or row in g.hidden_rows):
                return {}
            counts[code] = int(num)
        return counts
    return {}


def _summary(g):
    top = [(f"{g.sheet} {r}행", str(v)) for r in range(1, min(5, g.nrows + 1))
           for c, v in g.row_values(r) if isinstance(v, str) and c not in g.hidden_cols and r not in g.hidden_rows]
    match = next((m for _, t in top if (m := re.search(
        r"PAYROLL\s+SUMMARY\s*\(\s*(20\d\d)[.-](\d\d)\s*\)", t, re.I))), None)
    if match:
        name, src = find_workplace(top, "")
        return name, src, "-".join(match.groups()), find_pay_date(top)[0], _headcounts(g)


def match_summary(grids, records):
    """요약표의 회사는 귀속·지급일·부서별 인원을 모두 맞춘 경우에만 후보로 쓴다."""
    if not records or any(not r.row_source or not r.row_source.row for r in records):
        return
    sheets = {r.row_source.sheet for r in records}
    if len(sheets) != 1:
        return
    visible = [g for g in grids if not g.hidden_sheet and g.kind in ("xlsx", "xls", "xlsm")]
    g = next((g for g in visible if g.sheet in sheets), None)
    if g is None:
        return
    first = min(r.row_source.row for r in records)
    if not any(re.search(r"PAYROLL\s+REGISTER\b", str(v), re.I)
               for n in range(1, min(5, first)) for _, v in g.row_values(n)):
        return
    if not header(g, first - 2)[0]:
        return
    summaries = [s for sheet in visible if sheet is not g and (s := _summary(sheet))]
    cols = [c for n in (first - 2, first - 1) for c, v in g.row_values(n) if str(v).lower() == "cost_center"]
    counts = Counter()
    if len(cols) == 1 and cols[0] not in g.hidden_cols:
        counts.update(str(g.get(r.row_source.row, cols[0]) or "").strip() for r in records)
    match, name, src = False, None, None
    if len(summaries) == 1:
        name, src, period, day, groups = summaries[0]
        match = bool(src and not missing_workplace(name) and day and counts and counts == groups
                     and all(r.period == period and r.pay_date == day for r in records))
    for r in records:
        inferred = not r.workplace_source or r.workplace_source.startswith("파일명")
        if summaries and (not match or (not inferred and name != r.workplace)):
            r.questions.append("급여대장과 부서 요약표 근거가 서로 다름 — 회사명·귀속월·지급일·부서 인원을 확인하세요")
        if not inferred:
            continue
        if match:
            r.workplace, r.workplace_source = name, src
            r.notes.append(f"요약표의 회사명 {name} — 귀속월·지급일과 {len(counts)}개 부서 인원 일치")
            r.questions.append(f"부서 요약표에서 가져온 회사명 '{name}'이 급여대장과 같은지 확인")
        else:
            r.workplace, r.workplace_source = "(사업장명 확인 필요)", None
