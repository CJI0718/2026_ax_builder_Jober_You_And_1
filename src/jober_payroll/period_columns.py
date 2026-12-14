"""급여표 한 행의 당월 금액과 비교용 금액을 원본 머리글로 구분한다."""
from __future__ import annotations

from collections import defaultdict
import re

from . import headers as H

_MONEY = {H.PAY, H.DED, H.GROSS, H.DEDTOT, H.NET}
_REFERENCE = (r"직?전월(?:대비증감|대비|참고용?|비교|지급분|분)?|지난달|전년도?|연간누계|연누계|누계|누적|참고용?|"
              r"증감(?:액)?|previousmonth|priormonth|lastmonth|yeartodate|ytd")
_CURRENT = r"당월(?:지급분|분)?|금월(?:분)?|이번달|currentmonth"
_ADJUST = re.compile(r"소급|정산|추가|환급|누락|조정|차액|미지급|과오납|이월|추징|반환|재지급|retro|adjust")
_CODE = re.compile(r"[a-z]+[\w.-]*\d[\w.-]*")
_START = re.compile(f"^({_REFERENCE}|{_CURRENT})(.+)")
_END = re.compile(f"(.+?)({_REFERENCE}|{_CURRENT})$")
_MARKER = re.compile(f"(?:{_REFERENCE}|{_CURRENT})")
_TAG = re.compile(f"(?:{_REFERENCE})")
_SEPARATORS = re.compile(r"[\s:：·/()\[\]（）【】\u200b\u2060\ufeff]")
_UNIT = re.compile(r"[(（\[]\s*(?:원|KRW|₩)\s*[)）\]]", re.IGNORECASE)


def _compact(text):
    if not isinstance(text, str):
        return ""
    return _SEPARATORS.sub("", _UNIT.sub("", text)).casefold()


def split(raw):
    """지급 항목에 붙은 시점만 분리한다. 소급분은 이번 달 지급에 포함될 수 있다."""
    text = _compact(raw)
    if _ADJUST.search(text):
        return "", text
    if match := _START.fullmatch(text):
        return match[1], match[2].strip("-_")
    if match := _END.fullmatch(text):
        return match[2], match[1].strip("-_")
    return "", text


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
    if not (any(_TAG.search(_compact(v)) for _, v in raw) or any(_TAG.fullmatch(t) for t in above.values())):
        return {}
    group = ""
    groups = {}
    for col in range(1, g.ncols+1):
        if col in above:
            group = above[col] if _MARKER.fullmatch(above[col]) else ""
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
        if _TAG.fullmatch(tag) or _TAG.fullmatch(group):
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
