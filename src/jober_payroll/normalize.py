"""숫자 정규화.

정책: 표기마다 결과를 따로 돌려주고, 애매하면 None + 사유. 빈칸·대시를 조용히 0으로 바꾸지 않는다.
"""
from __future__ import annotations

import datetime as dt
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

DASHES = {"-", "–", "—", "−"}
EXEMPT = {"면제", "제외", "해당없음", "비대상", "미가입"}   # 금액 칸에 글로 적은 "금액 없음"
NEG_MARKS = ("△", "▲")   # 회계 서식의 음수 표시 (예: △12,000 = -12,000)
FLOAT_NOISE = Decimal("0.000001")  # 엑셀 수식 결과의 부동소수 잡음 (199999.99999999997 등)
_NUM_RE = re.compile(r"^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$|^[+-]?\d+(\.\d+)?$")


@dataclass(frozen=True)
class Parsed:
    value: Decimal | None
    kind: str  # number | blank | dash | text | invalid
    note: str = ""


def parse_amount(raw, *, dash_is_zero: bool = False, unit_multiplier: int = 1) -> Parsed:
    """원본 셀 값 → Decimal.

    - dash_is_zero: 표/범례에서 '-'가 0임을 확인했을 때만 True
    - unit_multiplier: 천원 단위면 1000 (제목·각주 근거가 있을 때만)
    """
    if raw is None:
        return Parsed(None, "blank", "빈칸")
    if isinstance(raw, bool):
        return Parsed(None, "invalid", "불리언")
    if isinstance(raw, (int, float, Decimal)):
        d = Decimal(str(raw))
        if not d.is_finite():
            return Parsed(None, "invalid", "유한한 금액이 아님")
        if d and d.adjusted() + len(str(unit_multiplier)) > 24:
            return Parsed(None, "invalid", "금액 자릿수 확인 필요")
        if isinstance(raw, float) and d.adjusted() < 27:
            q = d.quantize(Decimal(1))
            if q != d and abs(q - d) < FLOAT_NOISE:
                return Parsed(_scale(q, unit_multiplier), "number", f"부동소수 오차 보정 {d}→{q}")
        return Parsed(_scale(d, unit_multiplier), "number")

    s = re.sub(r"[\u200b\u200e\u200f\u2060\ufeff]", "", str(raw)).strip()
    if s == "":
        return Parsed(None, "blank", "빈칸")
    if s in DASHES:
        if dash_is_zero:
            return Parsed(Decimal(0), "dash", "'-' → 0 (정책 근거 필요)")
        return Parsed(None, "dash", "'-' 의미 미확정")

    if re.sub(r"\s", "", s) in EXEMPT:        # 금액 칸에 글로 적은 '없음' — 0으로 만들지 않고 항목 없음으로 (합계 검산은 그대로)
        return Parsed(None, "exempt", f"'{s}' → 금액 없음")

    note = []
    neg = False
    t = unicodedata.normalize("NFKC", s)
    if t != s:                      # 전각 숫자·쉼표·원화 기호 (１２，０００ → 12,000)
        note.append("전각 문자 정리")
        s = t
    s = s.replace("−", "-")
    if s[:1] in NEG_MARKS:
        note.append(f"'{s[0]}' 음수 표시")
        neg, s = True, s[1:].strip()
    if s.startswith("(") and s.endswith(")"):
        if neg:
            return Parsed(None, "invalid", "음수 표시가 겹침")
        neg, s = True, s[1:-1].strip()
        note.append("괄호 음수")
    m = re.fullmatch(r"([△▲\-]?\s*[\d,]+\s*원?)\s*\(([^()]*[가-힣][^()]*)\)", s)
    if m:                           # '200,000(비과세)' — 괄호 안이 글이면 설명으로 보고 앞 숫자만
        annotation = re.sub(r"\s", "", m[2])
        included = re.fullmatch(r"정산[+-]?(?:\d+|\d{1,3}(?:,\d{3})+)원?포함", annotation)
        if not included and re.search(r"[\d+\-△▲]|추가|보류|미확정|미지급|예정|제외|취소|확인|변경|차감|미정", annotation):
            return Parsed(None, "invalid", "금액 또는 적용 여부가 적힌 괄호 확인 필요")
        s = m.group(1).strip()
        note.append(f"괄호 설명 '({m.group(2)})' 떼고 읽음")
    if s.endswith("원"):
        s = s[:-1].strip()
        note.append("'원' 제거")
    if s.startswith("₩"):
        s = s[1:].strip()
        note.append("'₩' 제거")
    elif re.search(r"(?<=\d)\s*₩$", s):
        s = s[:-1].strip()
        note.append("'₩' 제거")
    elif re.match(r"^KRW\s*(?=[+\-\d])", s, re.I):
        s = s[3:].strip()
        note.append("'KRW' 제거")
    elif re.search(r"(?<=\d)\s*KRW$", s, re.I):
        s = s[:-3].strip()
        note.append("'KRW' 제거")
    if neg and s.startswith(("-", "+")):
        return Parsed(None, "invalid", "부호가 겹침")
    if " " in s and re.fullmatch(r"[+-]?[\d., ]+", s):
        s = re.sub(r"^([+-]) +", r"\1", s)
        s = re.sub(r" *, *", ",", s)
        if " " in s:
            if not re.fullmatch(r"[+-]?\d{1,3}(?: +\d{3})+(?:\.\d+)?", s):
                return Parsed(None, "invalid", "금액 안의 공백 위치 확인 필요")
            s = s.replace(" ", "")

    if not _NUM_RE.match(s):
        return Parsed(None, "text", f"숫자 아님: {raw!r}")
    try:
        d = Decimal(s.replace(",", ""))
    except InvalidOperation:
        return Parsed(None, "invalid", f"변환 실패: {raw!r}")
    if d and d.adjusted() + len(str(unit_multiplier)) > 24:
        return Parsed(None, "invalid", "금액 자릿수 확인 필요")
    if neg:
        if d < 0:
            return Parsed(None, "invalid", f"음수 표시가 겹침: {raw!r}")
        d = -d
    return Parsed(_scale(d, unit_multiplier), "number", ", ".join(note))


def _scale(d: Decimal, m: int) -> Decimal:
    return d * m if m != 1 else d


def parse_hours(raw, *, days: bool | None = None) -> Parsed:
    """단위가 붙은 근태와 엑셀의 시간·누적시간. days=None은 단위가 정해지지 않은 호출용."""
    if raw is None or str(raw).strip() == "":
        return Parsed(None, "blank", "빈칸")
    if isinstance(raw, bool):
        return Parsed(None, "invalid", "불리언")
    if isinstance(raw, (int, float, Decimal)):
        parsed = parse_amount(raw)
        if parsed.value is None or parsed.value < 0:
            return Parsed(None, "invalid", "근태는 0 이상의 숫자여야 함")
        return parsed

    def elapsed(seconds, label):
        if days or seconds < 0:
            return Parsed(None, "invalid", "일수와 시간 구분 필요")
        return Parsed(Decimal(seconds) / 3600, "number", label)

    if isinstance(raw, dt.timedelta):
        if raw.microseconds:
            return Parsed(None, "invalid", "1초 미만 단위 확인 필요")
        return elapsed(raw.days * 86400 + raw.seconds, "엑셀 누적시간")
    if isinstance(raw, dt.time):
        if raw.microsecond or raw.tzinfo:
            return Parsed(None, "invalid", "시간 형식 확인 필요")
        return elapsed(raw.hour * 3600 + raw.minute * 60 + raw.second, "엑셀 시간")

    s = unicodedata.normalize("NFKC", str(raw))
    s = re.sub(r"[\u200b\u2060\ufeff]", "", s).strip()
    if s in DASHES:
        return Parsed(None, "dash", "근태 대시")
    if m := re.fullmatch(r"([0-9]{1,4}):([0-5][0-9])(?::([0-5][0-9]))?", s):
        return elapsed(int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3] or 0), "시간:분" + (":초" if m[3] else ""))
    if m := re.fullmatch(r"([0-9]{1,4})\s*(?:시간|h)\s*([0-5]?[0-9])\s*(?:분|m)", s, re.I):
        return elapsed((int(m[1]) * 60 + int(m[2])) * 60, "시간·분")
    if m := re.fullmatch(r"([0-9]{1,6})\s*분", s):
        return elapsed(int(m[1]) * 60, "분을 시간으로 환산")
    if m := re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(시간|h|일)?", s, re.I):
        if not m[2] or days is None or (m[2] == "일") == days:
            return Parsed(Decimal(m[1]), "number")
    return Parsed(None, "invalid", "일수와 시간의 단위 또는 분·초 범위 확인")


def calendar_date(value: str, *, birth=False) -> bool:
    """표준 날짜 문자열의 연도 범위와 실제 달력의 날짜를 함께 확인한다."""
    if not re.fullmatch(r"(?:19|20)\d{2}-\d{2}-\d{2}", value or ""):
        return False
    try:
        day = dt.date.fromisoformat(value)
    except ValueError:
        return False
    return birth or day.year >= 2000


def valid_birth(value: str, period: str | None = None) -> bool:
    return calendar_date(value, birth=True) and (not period or value[:7] <= period)
