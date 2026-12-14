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


def find_period(texts: list[tuple[str, str]], default_year=DEFAULT_YEAR):
    """texts: (출처 라벨, 문자열) 목록, 우선순위 높은 것 먼저.

    반환: (YYYY-MM | None, 근거 문장, 연도 추정 여부)
    """
    year_hint = None
    for label, t in texts:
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
    for label, t in texts:
        # 귀속월을 못 찾았을 때 '지급일 2027년 1월 5일'이 귀속 1월로 들어가지 않게 한다.
        period_text = re.sub(r"(?:지급일(?:자)?|급여일)\s*[:：]?\s*20\d{2}\s*년\s*\d{1,2}\s*월"
                             r"(?:\s*\d{1,2}\s*일)?", "", t)
        period_text = re.sub(r"20\d{2}\s*년\s*\d{1,2}\s*월\s*\d{1,2}\s*일\s*지급", "", period_text)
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


def find_pay_date(texts, default_year=DEFAULT_YEAR):
    pats = [r"(?:임금)?지급일\s*[:：]?\s*([^\]\|]+)", r"급여일\s*([^\]\|]+)", r"\(([^)]*지급[^)]*)\)",
            r"\((20\d{2}\.\s*\d{1,2}\.\s*\d{1,2}[^)]*)"]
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


def find_workplace(texts, fname):
    for label, t in texts:
        m = re.search(r"(?:회사명|사업장명|상호)\s*[:：]\s*([^\]\|:：]+?)(?:\s+(?:귀속|임금|지급|작성|\[)|$)", t)
        if m and m.group(1).strip():
            return m.group(1).strip(), f"{label}: '{_clip(t)}'"
    for label, t in texts:
        m = re.match(r"^\s*([^\d\s(\[]{2,}(?:\s[^\d\s(\[]{1,6}점)?)\s+(?:20\d{2}|\d{1,2}월|급여)", t)
        if m and not re.search(r"급여|임금|명세", m.group(1)):
            return m.group(1).strip(), f"{label}: '{_clip(t)}'"
    stem = os.path.splitext(fname)[0]
    stem = re.sub(r"\(.*?\)|20\d{2}[년.\-_]?\d*월?|\d{1,2}월|급여지급명세서|급여대장|급여및강사료|지급내역|임금대장|"
                  r"급여|최종|수정\d*|_|-|\d+", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip()
    if stem and re.search(r"[가-힣]", stem):
        return stem.split(" ")[0], f"파일명 '{fname}'"
    return "(사업장명 없음)", None


def _clip(t, n=40):
    t = str(t).replace("\n", " ")
    return t if len(t) <= n else t[:n] + "…"
