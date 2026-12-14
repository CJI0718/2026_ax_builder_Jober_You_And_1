"""급여표 한 행의 당월 금액과 비교용 금액을 원본 머리글로 구분한다."""
from __future__ import annotations

from collections import defaultdict
import re

from . import headers as H
from .context import find_period, title_fields

_MONEY = {H.PAY, H.DED, H.GROSS, H.DEDTOT, H.NET}
_REFERENCE = (r"직?전월(?:대비증감|대비|참고용?|비교|지급분|분)?|지난달|전년도?|연간누계|연누계|누계|누적|참고용?|"
              r"증감(?:액)?|previousmonth|priormonth|lastmonth|yeartodate|ytd")
_CURRENT = r"당월(?:지급분|분)?|금월(?:분)?|이번달|currentmonth"
_ADJUST = re.compile(r"소급|정산|추가|환급|누락|조정|차액|미지급|과오납|이월|추징|반환|재지급|retro|adjust")
_CODE = re.compile(r"[a-z]+[\w.-]*\d[\w.-]*")
_START = re.compile(f"^({_REFERENCE}|{_CURRENT})(.+)")
_END = re.compile(f"(.+?)({_REFERENCE}|{_CURRENT})$")
# 00월·13월 등 오기도 표식으로 인식하되 실제 귀속월에는 일치할 수 없다.
_CALENDAR = r"(?:20\d{2}[-./년]\d{1,2}월?|\d{1,2}월)(?:분)?"
_DATE = re.compile(_CALENDAR)
_LEFT_DATE = re.compile(rf"^[(\[（【]?({_CALENDAR})(?!\d)[)\]）】]?(.+)$")
_RIGHT_DATE = re.compile(rf"^(.+?)[(\[（【]?(?<!\d)({_CALENDAR})[)\]）】]?$")
_INNER_DATE = re.compile(rf"[(\[（【]({_CALENDAR})[)\]）】]")
_MARKER = re.compile(f"(?:{_REFERENCE}|{_CURRENT}|{_CALENDAR})")
_TAG = re.compile(f"(?:{_REFERENCE})")
_SEPARATORS = re.compile(r"[\s:：·/()\[\]（）【】\u200b\u2060\ufeff]")
_UNIT = re.compile(r"[(（\[]\s*(?:원|KRW|₩)\s*[)）\]]", re.IGNORECASE)


def _compact(text):
    if not isinstance(text, str):
        return ""
    if "/" in text:
        text = re.sub(r"(?<=\d)/(?=\d)", "-", text)
    return _SEPARATORS.sub("", _UNIT.sub("", text)).casefold()


def split(raw):
    """지급 항목에 붙은 시점만 분리한다. 소급분은 이번 달 지급에 포함될 수 있다."""
    text = _compact(raw)
    if _ADJUST.search(text):
        return "", text
    if _DATE.search(text):
        # P21(1월)에서 코드 끝 1과 월 표시 1을 합쳐 11월로 읽지 않는다.
        value = re.sub(r"\s+", "", _UNIT.sub("", raw))
        if match := _LEFT_DATE.fullmatch(value):
            return match[1], _compact(match[2]).strip("-_")
        if match := _RIGHT_DATE.fullmatch(value):
            return match[2], _compact(match[1]).strip("-_")
        if match := _INNER_DATE.search(value):
            return match[1], _compact(value[:match.start()] + value[match.end():])
    if match := _START.fullmatch(text):
        return match[1], match[2].strip("-_")
    if match := _END.fullmatch(text):
        return match[2], match[1].strip("-_")
    return "", text


def dated_money(raw):
    """날짜가 앞이나 대괄호 안에 붙어 있어도 금액 열의 종류를 찾는다."""
    if not isinstance(raw, str) or ("월" not in raw and "20" not in raw):
        return None
    tag, base = split(raw)
    if _DATE.fullmatch(tag):
        hit = H.lookup(base)
        if hit and hit[0] in _MONEY:
            return hit


def _attribution(g, h):
    """금액 위의 월 표시 자체나 다음 달 지급일을 귀속월의 근거로 삼지 않는다."""
    texts = []
    for row in range(1, h):
        values = [v for _, v in g.row_values(row)]
        if not values:
            continue
        title = title_fields(values) or " ".join(map(str, values))
        if re.search(r"귀속|임금산정기간|Payroll\s+Month|Attribution", title, re.I):
            texts.append((str(row), title))
    period, _, assumed = find_period(texts)
    return None if assumed else period


def _reference(tag, period):
    if not _DATE.fullmatch(tag):
        return bool(_TAG.fullmatch(tag))
    if not period:
        return True
    parts = re.findall(r"\d+", tag)
    return int(parts[-1]) != int(period[-2:]) or (len(parts) == 2 and parts[0] != period[:4])


def _key(label):
    hit = H.lookup(label)
    if hit and hit[0] in _MONEY:
        return hit
    if _CODE.fullmatch(label):
        return "code", label


def references(g, h):
    """비교용 열 → 단 하나의 현재 열. 같은 표에 대응하는 열이 없거나 여럿이면 None."""
    if h < 1 or g.kind not in ("xlsx", "xls", "xlsm", "csv"):
        return {}
    raw = [(c, v) for c, v in g.row_values(h) if isinstance(v, str)]
    above = {c: _compact(v) for c, v in g.row_values(h-1)} if h > 1 and not g.transposed else {}
    dated = any(_DATE.search(_compact(v)) for _, v in raw) or any(_DATE.fullmatch(t) for t in above.values())
    if not dated and not (any(_TAG.search(_compact(v)) for _, v in raw) or any(_TAG.fullmatch(t) for t in above.values())):
        return {}
    period = _attribution(g, h) if dated else None
    group = ""
    groups = {}
    labels = dict(raw)
    for col in range(1, g.ncols+1):
        if col in above:
            group = above[col] if _MARKER.fullmatch(above[col]) else ""
            # 표 전체 제목이 성명·사번 위에 걸쳐 있으면 금액 열의 비교 그룹이 아니다.
            if _DATE.fullmatch(group) and (H.lookup(labels.get(col)) or (None,))[0] == H.ID:
                group = ""
        groups[col] = group
    refs, current = {}, defaultdict(list)
    for c, value in raw:
        tag, base = split(value)
        group = groups[c]
        if _ADJUST.search(base):
            continue
        key = _key(base)
        if key is None:
            hit = H.lookup(value)
            if hit and hit[0] in _MONEY:
                # 세부 조건이 붙은 금액은 같은 원문에만 연결한다. 과세와 비과세는 별도다.
                key = ("raw", base)
        if key is None:
            continue
        if _reference(tag, period) or _reference(group, period):
            refs[c] = key
        elif c not in g.hidden_cols:
            current[key].append(c)
    return {c: current[k][0] if len(current[k]) == 1 else None for c, k in refs.items()}


def retarget(g, first, fields):
    """배치표가 비교용 열을 골랐으면 같은 항목의 유일한 현재 열만 허용한다."""
    refs = references(g, first-1)
    if not refs:
        return fields, None
    selected = [f for f in fields if f["role"] in _MONEY and f["c"] in refs]
    if not selected:
        return fields, None
    changed = []
    targets = {refs[f["c"]] for f in selected}
    if (None in targets or len(targets) != len(selected)
            or any(f["c"] in targets and f["role"] not in ("info", "ignore") for f in fields)):
        raise ValueError("전월·누계 등 비교용 금액을 당월 급여로 쓸 수 없음. 당월 항목의 열을 확인하세요.")
    result = []
    for f in fields:
        c = f["c"]
        if c in targets:
            continue
        if c in refs and f["role"] in _MONEY:
            current = refs[c]
            changed.append(f"{c}→{current}열")
            f = {**f, "c": current, "label": str(g.get(first-1, current)).strip()}
        result.append(f)
    return result, "비교용 금액 대신 당월 머리글을 확인한 열 · " + ", ".join(changed)
