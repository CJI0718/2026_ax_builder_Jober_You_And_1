"""표 바깥 글자(제목·메타·블록 제목·각주·시트명·파일명)에서 맥락을 뽑는다.

귀속월은 명시 근거에서만 뽑는다. 지급일로 귀속월을 추정하지 않는다.
연도가 없으면 작업 기준 연도를 쓰되, 그 사실을 근거 문장에 남긴다.
"""
from __future__ import annotations

import datetime as dt
import os
import re

DEFAULT_YEAR = 2026
_WD = "월화수목금토일"


def _ym(y, m):
    y, m = int(y), int(m)
    if 1 <= m <= 12 and 2000 <= y <= 2100:
        return f"{y:04d}-{m:02d}"
    return None


_PERIOD_BEFORE = re.compile(r"귀속\s*(?:연월|년월|월)?\s*[:：]?\s*(20\d{2})(?:\s*[-./년]\s*|(?=\d{2}(?!\d)))(\d{1,2})(?!\d)")
_PERIOD_AFTER = re.compile(r"(?<!\d)(20\d{2})\s*[-./년]\s*(\d{1,2})(?!\d)\s*월?\s*(?:분\s*)?귀속(?!\s*(?:년월|연월|월)?\s*(?:[:：]|20\d{2}))")
_WORKPLACE = re.compile(r"(?:회사명|사업장명|(?<![가-힣])사업장|상호)\s*[:：]\s*([^\]\|:：]+?)"
                        r"(?=\s*(?:\]|\||$)|\s+(?:귀속|급여\s*귀속|임금|지급|작성|사업장명?|회사명|상호|\[))")
_REGISTRATION = re.compile(r"\s*\(\s*\d{3}-\d{2}-\d{5}\s*\)$")
_FULL_DATE = r"20\d{2}(?:\d{4}|\s*[.\-/년]\s*\d{1,2}\s*[.\-/월]\s*\d{1,2})(?!\d)\s*일?"
_PAY_BEFORE = re.compile(r"(?:임금\s*지급일자?|지급일자?|급여일)\s*[:：]?\s*(" + _FULL_DATE + r")")
_PAY_AFTER = re.compile(r"(?<!\d)(" + _FULL_DATE + r")\.?\s*지급(?![일액]|\s*완료)")
_PAY_LABEL = re.compile(r"(?<![가-힣])지급\s+(" + _FULL_DATE + r")")   # '지급 2026-11-10' (팀원 시험 2차 02 제목 줄)
_NON_PERIOD = re.compile(
    r"(?:지급일자?|급여일|작성일자?|출력일자?)\s*[:：]?\s*(?:" + _FULL_DATE + r"|20\d{2}\s*년\s*\d{1,2}\s*월)"
    r"|(?<!\d)(?:" + _FULL_DATE + r"|20\d{2}\s*년\s*\d{1,2}\s*월)\s*(?:지급(?![일액대])|작성|출력)")
_FIELD = re.compile(r"(?:사업장명?|회사명|상호|(?:급여\s*)?귀속(?:연월|년월|월)?|(?:임금)?지급일자?|급여일|(?:금액\s*)?단위"
                    r"|(?:Legal\s+)?Entity|Attribution|Payroll\s+Month|Pay(?:ment)?\s+Date|Currency)\s*[:：]?", re.I)
_ERP_PERIOD = re.compile(r"(?:^|[|\n])\s*(?:Attribution|Payroll\s+Month)\s*[:：]\s*(20\d{2})[./-]?(\d{1,2})(?!\d)", re.I)
_ERP_PAY = re.compile(r"(?:^|[|\n])\s*Pay(?:ment)?\s+Date\s*[:：]\s*(" + _FULL_DATE + r")", re.I)
_ERP_ENTITY = re.compile(r"(?:^|[|\n])\s*(?:Legal\s+)?Entity\s*[:：]\s*([^|:：\n]+)(?=\||$|\n)", re.I)
_ERP_CURRENCY = re.compile(r"(?:^|[|\n])\s*Currency\s*[:：]\s*([^|\n]+)", re.I)


def title_fields(values):
    """엑셀에서 이름 칸과 값 칸을 나란히 놓은 제목만 묶는다. 직원행과 열 헤더는 제외한다."""
    if not 2 <= len(values) <= 14:
        return None
    parts = [v.strftime("%Y-%m-%d") if isinstance(v, dt.date) else str(v).strip() for v in values]
    pairs = []
    pos = 0
    while pos < len(parts):
        key = parts[pos]
        if _FIELD.fullmatch(key) and pos + 1 < len(parts) and not _FIELD.fullmatch(parts[pos + 1]):
            pairs.append(key.rstrip(":： ") + ": " + parts[pos + 1])
            pos += 2
        elif (m := re.match(r"^([^:：]+)[:：]\s*\S", key)) and _FIELD.fullmatch(m.group(1).strip()):
            pairs.append(key)
            pos += 1
        else:
            return None
    return " | ".join(pairs)


def _conflict(kind, matches):
    return f"{kind} 근거가 서로 다름 — " + " / ".join(
        f"{value} ({location})" for value, location in list(matches.items())[:3])


def find_period(texts: list[tuple[str, str]], default_year=DEFAULT_YEAR):
    """texts: (출처 라벨, 문자열) 목록, 우선순위 높은 것 먼저.

    반환: (YYYY-MM | None, 근거 문장, 연도 추정 여부)
    """
    # 명시된 귀속 정보를 먼저 모은다. 작성일이나 '다음 달 지급' 시트명이 앞서도 뒤집지 않는다.
    explicit = {}
    for label, t in texts:
        if label == "파일명":
            continue
        for pat in (_PERIOD_BEFORE, _PERIOD_AFTER, _ERP_PERIOD):
            for m in pat.finditer(t):
                ym = _ym(*m.groups())
                if not ym:
                    return None, f"귀속월 근거 확인 필요 — {label}: '{_clip(t)}'", False
                explicit.setdefault(ym, f"{label}: '{_clip(t)}'")
    if len(explicit) > 1:
        return None, _conflict("귀속월", explicit), False
    if explicit:
        ym, loc = next(iter(explicit.items()))
        return ym, loc, False
    # '12월분 (2027. 1. 5 지급)'에서 2027년을 귀속연도로 빌려오지 않는다.
    stripped = [(label, t, _NON_PERIOD.sub("", _ERP_PAY.sub("", t))) for label, t in texts]
    year_hint = None
    for label, _, t in stripped:
        m = re.search(r"(20\d{2})\s*년", t) or re.search(r"(?<!\d)(20\d{2})(?!\d)", t)
        if m and year_hint is None:
            year_hint = (m.group(1), label)
    pats = [
        (r"귀속\s*(?:연월|년월|월)?\s*[:：]?\s*(20\d{2})\s*[-./년]\s*(\d{1,2})(?!\d)", "귀속"),
        (r"귀속\s*(?:연월|년월|월)?\s*[:：]?\s*(20\d{2})(\d{2})(?!\d)", "귀속"),
        (r"임금산정기간\s*[:：]?\s*(20\d{2})\s*[.\-]\s*(\d{1,2})\s*[.\-]\s*\d{1,2}", "임금산정기간"),
        (r"(20\d{2})\s*년(?:도)?\s*(\d{1,2})\s*월", "연월"),
        (r"^(20\d{2})[./\-](\d{1,2})$", "연월"),
    ]
    for label, t, period_text in stripped:
        for p, kind in pats:
            m = re.search(p, period_text)
            if m:
                ym = _ym(m.group(1), m.group(2))
                if ym:
                    return ym, f"{label}: '{_clip(t)}'", False
        m = re.search(r"(?<!\d)(\d{1,2})\s*월\s*(?:분|급여)", period_text)
        if m:
            if year_hint:
                ym = _ym(year_hint[0], m.group(1))
                if ym:
                    return ym, f"{label}: '{_clip(t)}' + 연도 {year_hint[0]}({year_hint[1]})", False
            ym = _ym(default_year, m.group(1))
            if ym:
                return ym, f"{label}: '{_clip(t)}' + 연도 없음 → 작업 기준 연도 {default_year}", True
    return None, None, False


def parse_date(text, default_year=DEFAULT_YEAR):
    """여러 표기의 날짜 → (YYYY-MM-DD | None, 연도추정 여부, 요일 메모)."""
    if text is None:
        return None, False, ""
    if isinstance(text, (dt.date, dt.datetime)):
        return text.strftime("%Y-%m-%d"), False, ""
    s = str(text)
    m = re.search(r"(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)", s)
    if m:
        return _ymd(*m.groups()), False, ""
    m = re.search(r"(20\d{2})\s*[.\-/년]\s*(\d{1,2})\s*[.\-/월]\s*(\d{1,2})", s)
    if m:
        return _ymd(m.group(1), m.group(2), m.group(3)), False, ""
    m = re.search(r"(\d{1,2})/(\d{1,2})/(20\d{2})", s)
    if m:
        return _ymd(m.group(3), m.group(1), m.group(2)), False, ""
    m = re.search(r"(\d{1,2})\s*/\s*(\d{1,2})\s*(?:\((.)\))?", s)
    if m:
        d = _ymd(default_year, m.group(1), m.group(2))
        memo = ""
        if d and m.group(3):
            wd = _WD[dt.date.fromisoformat(d).weekday()]
            memo = f"요일({m.group(3)}) {'일치' if wd == m.group(3) else '불일치(' + wd + ')'}"
        return d, True, memo
    return None, False, ""


def _ymd(y, m, d):
    try:
        return dt.date(int(y), int(m), int(d)).isoformat()
    except ValueError:
        return None


def _row_value(kind, value):
    """열 머리말이 명시한 범위의 값만 읽는다. 달력 날짜와 연월, 상호는 서로 대체하지 않는다."""
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    raw = str(value).strip()
    if kind == "사업장명":
        if isinstance(value, str) and re.search(r"[가-힣A-Za-z]", raw) and raw not in ("미정", "확인중", "없음", "해당없음"):
            return raw
        return None
    if kind == "귀속기간":
        if isinstance(value, dt.date):
            return _ym(value.year, value.month)
        m = re.fullmatch(r"(20\d{2})(?:\s*[년./-]\s*(\d{1,2})\s*월?|(\d{2}))", raw)
        return _ym(m[1], m[2] or m[3]) if m else None
    if isinstance(value, dt.date) or re.fullmatch(_FULL_DATE + r"\.?|\d{1,2}/\d{1,2}/20\d{2}", raw):
        return parse_date(value)[0]
    return None


def row_field(kind, cells, prior, source):
    """행의 이름·값·원본 위치를 검증한다. 제목과 다르거나 셀이 비면 담당자가 지정한다."""
    label = {"귀속기간": "귀속월", "지급일": "임금지급일", "사업장명": "사업장명"}[kind]
    empty = "(사업장명 확인 필요)" if kind == "사업장명" else None
    evidence = {}
    for raw, cell, loc, hidden in cells:
        if hidden:
            return empty, f"{label} 근거 확인 필요 — 행의 '{raw}' 열이 숨겨져 있음 ({loc})"
        value = _row_value(kind, cell.value if cell else None)
        if value is None:
            return empty, f"{label} 근거 확인 필요 — 행의 '{raw}' 값이 비었거나 형식을 확인할 수 없음 ({loc})"
        shown = f" {cell.value}" if kind == "귀속기간" else ""
        evidence.setdefault(value, f"행의 '{raw}' 값{shown} ({loc})")
    source = source or ""
    if source.startswith(label + " 근거"):
        return empty, source
    # 파일명에서 추정한 회사명 등의 우선순위는 행의 명시값보다 낮다.
    inferred_company = kind == "사업장명" and source.startswith("시트명")
    if prior and source and not source.startswith("파일명") and not inferred_company and "연도 없음" not in source:
        evidence.setdefault(prior, source)
    if len(evidence) > 1:
        return empty, _conflict(label, evidence)
    return next(iter(evidence.items()))


def find_pay_date(texts, default_year=DEFAULT_YEAR):
    # 앞뒤의 명시된 지급일이 서로 다르면 먼저 나온 날짜로 발급하지 않는다.
    explicit = {}
    for label, t in texts:
        for pat in (_PAY_BEFORE, _PAY_AFTER, _PAY_LABEL, _ERP_PAY):
            for m in pat.finditer(t):
                date, _, _ = parse_date(m.group(1), default_year)
                if not date:
                    return None, f"임금지급일 근거 확인 필요 — {label}: '{_clip(t)}'"
                explicit.setdefault(date, f"{label}: '{_clip(t)}'")
    if len(explicit) > 1:
        return None, _conflict("임금지급일", explicit)
    if explicit:
        return next(iter(explicit.items()))
    # 연도가 생략된 월/일만 별도로 읽는다. '지급일 미정 작성일 2026.12.01'은 지급일이 없다.
    slash = r"\d{1,2}\s*/\s*\d{1,2}(?!\d)(?:\s*/\s*20\d{2}|\s*\(.\))?"
    pats = [r"(?:지급일자?|급여일)\s*[:：]?\s*\(?(" + slash + r")",
            r"(?<![\d/])(" + slash + r")\s*지급(?![일액])",
            r"\((20\d{2}\.\s*\d{1,2}\.\s*\d{1,2})\s*\)"]
    for label, t in texts:
        for p in pats:
            m = re.search(p, t)
            if m:
                d, assumed, memo = parse_date(m.group(1), default_year)
                if d:
                    src = f"{label}: '{_clip(t)}'"
                    if assumed:
                        src += f" + 연도 없음 → {default_year}" + (f", {memo}" if memo else "")
                    return d, src
    return None, None


_UNIT_RE = re.compile(r"(?:단위\s*[:：]?\s*|(?<=[(\[]))"
                      r"(10,?000|1,?000|일?\s*[천만])?\s*원(?![가-힣])"
                      r"|(?<![가-힣\d])([천만])\s*원\s*단위")
_OTHER_UNIT = re.compile(r"단위\s*[:：]?\s*(?:백만\s*원|억\s*원|USD\b|EUR\b|JPY\b|달러|엔화|유로)"
                         r"|(?:백만\s*원|억\s*원|달러|엔화|유로)\s*단위", re.I)
UNIT_LABELS = {1: "원", 1000: "천원", 10000: "만원"}


def find_unit(texts):
    """표시된 단위만 사용한다. 서로 다르면 배율을 적용하지 않고 사람이 확인한다."""
    evidence = {}
    for label, t in texts:
        for m in _ERP_CURRENCY.finditer(t):
            if not re.fullmatch(r"(?:KRW(?:\s*\(₩\))?|₩|원)", m.group(1).strip(), re.I):
                return 1, f"지원하지 않는 금액 단위 — {label}: '{_clip(t)}'"
            evidence.setdefault(1, f"{label}: '{_clip(t)}'")
        if _OTHER_UNIT.search(t):
            return 1, f"지원하지 않는 금액 단위 — {label}: '{_clip(t)}'"
        for m in _UNIT_RE.finditer(t):
            raw = (m.group(1) or m.group(2) or "").replace(",", "").strip()
            unit = 10000 if raw.endswith("만") or raw == "10000" else 1000 if raw else 1
            evidence.setdefault(unit, f"{label}: '{_clip(t)}'")
    if len(evidence) > 1:
        return 1, "금액 단위 표기가 서로 다름 — " + " / ".join(evidence.values())
    for unit in (1000, 10000):
        if unit in evidence:
            return unit, evidence[unit]
    return 1, None


def missing_workplace(name):
    """회사 이름 앞의 법인 표기 (주), (유) 등과 빈칸을 나타내는 괄호 문구를 구별한다."""
    return not name or bool(re.fullmatch(r"\([^()]*\)", name.strip()))


def find_workplace(texts, fname):
    explicit = {}
    for label, t in texts:
        for pat in (_WORKPLACE, _ERP_ENTITY):
            for m in pat.finditer(t):
                if m.group(1).strip():
                    explicit.setdefault(m.group(1).strip(), f"{label}: '{_clip(t)}'")
    if len(explicit) > 1:
        return "(사업장명 확인 필요)", _conflict("사업장명", explicit)
    if explicit:
        name, location = next(iter(explicit.items()))
        return _REGISTRATION.sub("", name).strip() or "(사업장명 확인 필요)", location
    for label, t in texts:
        m = re.match(r"^\s*([^\d\s(\[]{2,}(?:\s[^\d\s(\[]{1,6}점)?)\s+(?:20\d{2}|\d{1,2}월|급여)", t)
        if m and not re.search(r"급여|임금|명세", m.group(1)):
            return m.group(1).strip(), f"{label}: '{_clip(t)}'"
    stem = os.path.splitext(fname)[0]
    stem = re.sub(r"\(.*?\)|20\d{2}[년.\-_]?\d*월?|\d{1,2}월|급여지급명세서|급여대장|급여및강사료|지급내역|임금대장|"
                  r"급여|최종|수정\d*|_|-|\d+", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip()
    if stem and re.search(r"[가-힣]", stem) and stem.split(" ")[0] not in {"중소기업", "소상공인", "경리자체엑셀"}:
        return stem.split(" ")[0], f"파일명 '{fname}'"
    return "(사업장명 없음)", None


def _clip(t, n=40):
    t = str(t).replace("\n", " ")
    return t if len(t) <= n else t[:n] + "…"
