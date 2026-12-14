"""공제 검산 (검증 층 L2) · 유형 신호 (L4 일부) · 달력 안내 — docs/20.

"이 공제액이 공단 계산과 맞는가"를 **확인**만 한다. 금액을 만들거나 고치지 않고, 확정/보류 판정도 바꾸지 않는다
(판정에 넣을지는 사람이 정한다 — docs/05 결정 대기). 결과는 `rec.audits`에 쌓인다.

상태 네 가지:
- 일치      : 요율표로 다시 계산한 값과 원 단위까지 같음
- 근사      : 10원 이내 차이 — 끝수 처리(절사 방식·노사 분담 순서) 차이로 보임. 오류 아님
- 참고      : 계산과 다르지만 제도상 정상일 수 있는 차이 (예: 보수월액 기준 공제라 이번 달 지급액과 다름)
- 확인 필요 : 위 어느 것으로도 설명되지 않음 → 사람이 볼 것

산식 근거: rates.py (값마다 출처·신뢰도), docs/research/급여_4대보험_노무_실무_리서치_20261209.md
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal as D, ROUND_FLOOR

from .rates import pending, pick
from .schema import IncomeType, PayrollRecord

OK, NEAR, INFO, CHECK = "일치", "근사", "참고", "확인 필요"
NEAR_WON = D(10)


@dataclass
class Audit:
    layer: str      # 공제검산 / 유형신호 / 달력 / 시점
    name: str       # 국민연금 / 건강보험 / ...
    state: str      # 일치 / 근사 / 참고 / 확인 필요
    detail: str
    basis: str = ""  # 요율·출처


def _month(rec) -> str | None:
    """귀속월이 YYYY-MM 형식일 때만 (요율표를 고를 수 있을 때만) 돌려준다."""
    m = rec.period
    return m if m and re.fullmatch(r"\d{4}-\d{2}", m) else None


def won(v) -> str:
    if v is None:
        return "—"
    v = D(v)
    return f"{int(v):,}" if v == v.to_integral_value() else f"{v:,.2f}"


def floor10(v: D) -> D:
    return (D(v) / 10).to_integral_value(rounding=ROUND_FLOOR) * 10


def _k(v: D) -> D:
    """역산한 보수를 천원 단위로 반올림 (화면 표시·비교용 — '약'으로만 쓴다)."""
    return (D(v) / 1000).quantize(D(1)) * 1000


def floor1000(v: D) -> D:
    return (D(v) / 1000).to_integral_value(rounding=ROUND_FLOOR) * 1000


def _val(rec, std):
    """표준 항목 금액. 항목이 없으면 None, 있으면 값(0 포함)."""
    for i in rec.items:
        if i.name_std == std and i.amount.value is not None:
            return i.amount.value
    return None


def _pos(v):
    return v is not None and v > 0


def _pct(r: D) -> str:
    return f"{(r * 100).normalize():f}%"


def taxable_estimates(rec: PayrollRecord) -> list[tuple[D, str]]:
    """이번 달 과세급여 추정 후보 [(금액, 설명)]. 비과세는 식대·자가운전보조금 한도까지만 뺀다 (추정)."""
    m = rec.period
    meal_cap = pick("nt_meal", m)
    car_cap = pick("nt_car", m)
    nt = D(0)
    parts = []
    meal, car = _val(rec, "식대"), _val(rec, "자가운전보조금")
    if _pos(meal) and meal_cap:
        x = min(meal, meal_cap.value)
        nt += x
        parts.append(f"식대 {won(x)}")
    if _pos(car) and car_cap:
        x = min(car, car_cap.value)
        nt += x
        parts.append(f"자가운전보조금 {won(x)}")
    sub = f" − 비과세 추정({', '.join(parts)})" if parts else ""
    out = []
    if rec.gross and rec.gross.value is not None:
        out.append((rec.gross.value - nt, f"지급총액 {won(rec.gross.value)}{sub}"))
    psum = sum((i.amount.value for i in rec.pay_items() if i.amount.value), D(0))
    if psum and (not out or psum - nt != out[0][0]):
        out.append((psum - nt, f"읽은 지급 항목 합 {won(psum)}{sub}"))
    return [(t, d) for t, d in out if t > 0]


# ───────────────────────── 보험별 검산

def _np_expected(base: D, m: str):
    r, lo, hi = pick("np_emp", m), pick("np_base_min", m), pick("np_base_max", m)
    k = floor1000(base)
    if lo and k < lo.value:
        k = lo.value
    if hi and k > hi.value:
        k = hi.value
    return floor10(k * r.value), k


def _hi_expected(base: D, m: str) -> set[D]:
    r = pick("hi_emp", m).value
    cands = {floor10(base * r), floor10(floor1000(base) * r),
             floor10(floor10(base * r * 2) / 2)}          # 전체 보험료를 먼저 절사한 뒤 반으로 나누는 방식
    cap = pick("hi_emp_cap", m)
    if cap:
        cands = {min(c, cap.value) for c in cands}
    return cands


def _lt_expected(hi: D, base: D | None, m: str) -> set[D]:
    rr = pick("lt_ratio", m)
    out = {floor10(hi * rr.value)}
    if m < "2026-11":
        # 비율 반올림 이전: 반올림하지 않은 비율, 그리고 전체 보험료 기준으로 계산 후 반으로 나눈 값
        out.add(floor10(floor10(hi * 2 * rr.value) / 2))
    return out


def _cmp(actual: D, expected: set[D] | D):
    exp = expected if isinstance(expected, set) else {expected}
    best = min(exp, key=lambda e: abs(actual - e))
    d = actual - best
    if d == 0:
        return OK, best
    if abs(d) <= NEAR_WON:
        return NEAR, best
    return None, best


def audit_insurance(rec: PayrollRecord) -> list[Audit]:
    m = _month(rec)
    out: list[Audit] = []
    if not m or rec.income_type == IncomeType.BUSINESS:
        return out
    np_, hi, lt, ei = (_val(rec, k) for k in ("국민연금", "건강보험", "장기요양보험", "고용보험"))
    tcands = taxable_estimates(rec)
    if not tcands:
        return out
    t0, t0d = tcands[0]
    rnp, rhi, rei = pick("np_emp", m), pick("hi_emp", m), pick("ei_emp", m)
    implied = {}

    # 국민연금 — 기준소득월액(천원 미만 절사, 상·하한) × 근로자 부담률, 10원 미만 절사
    if _pos(np_) and rnp:
        hit = None
        for t, td in tcands:
            e, k = _np_expected(t, m)
            st, _ = _cmp(np_, e)
            if st:
                hit = (st, e, k, td)
                break
        b = _k(np_ / rnp.value)
        implied["국민연금"] = b
        basis = f"근로자 {_pct(rnp.value)} ({rnp.source}, {rnp.confidence})"
        if hit:
            st, e, k, td = hit
            out.append(Audit("공제검산", "국민연금", st,
                             f"이번 달 과세급여({td}) → 기준소득월액 {won(k)}원 × {_pct(rnp.value)} = {won(e)}원"
                             + ("" if st == OK else f" / 원본 {won(np_)}원 (끝수 차이 {won(np_ - e)}원)"), basis))
        else:
            mx = pick("np_base_max", m)
            if mx and b > mx.value * D("1.001"):
                out.append(Audit("공제검산", "국민연금", CHECK,
                                 f"원본 {won(np_)}원은 기준소득월액 약 {won(b)}원에 해당 — 상한 {won(mx.value)}원({mx.start}~)을 넘음", basis))
            else:
                out.append(_base_diff("국민연금", np_, b, t0, t0d, basis))

    # 건강보험 — 보수월액 × 근로자 부담률, 10원 미만 절사 (근로자 상한 있음)
    if _pos(hi) and rhi:
        hit = None
        for t, td in tcands:
            st, e = _cmp(hi, _hi_expected(t, m))
            if st:
                hit = (st, e, td)
                break
        b = _k(hi / rhi.value)
        implied["건강보험"] = b
        basis = f"근로자 {_pct(rhi.value)} ({rhi.source}, {rhi.confidence})"
        if hit:
            st, e, td = hit
            out.append(Audit("공제검산", "건강보험", st,
                             f"이번 달 과세급여({td}) × {_pct(rhi.value)} = {won(e)}원"
                             + ("" if st == OK else f" / 원본 {won(hi)}원 (끝수 차이 {won(hi - e)}원)"), basis))
        else:
            out.append(_base_diff("건강보험", hi, b, t0, t0d, basis))

    # 두 보험이 같은 보수월액을 가리키나
    if "국민연금" in implied and "건강보험" in implied:
        a, b = implied["국민연금"], implied["건강보험"]
        mx = pick("np_base_max", m)
        capped = mx and b > mx.value          # 연금만 상한에 걸리면 서로 다른 게 정상
        tol = max(D(2000), b * D("0.002"))
        if capped:
            out.append(Audit("공제검산", "연금·건보 보수월액", INFO,
                             f"건강보험 기준 약 {won(b)}원 — 국민연금 상한 {won(mx.value)}원을 넘어 연금은 상한으로 계산(정상)", mx.source))
        elif abs(a - b) <= tol:
            out.append(Audit("공제검산", "연금·건보 보수월액", OK,
                             f"두 보험이 같은 보수월액(약 {won(b)}원)을 가리킴 (연금 역산 {won(a)} / 건보 역산 {won(b)})"))
        else:
            out.append(Audit("공제검산", "연금·건보 보수월액", CHECK,
                             f"국민연금은 약 {won(a)}원, 건강보험은 약 {won(b)}원 기준 — 같은 사람·같은 달인데 기준이 다름. "
                             "한쪽만 보수월액 변경이 반영됐거나 다른 달 값이 섞였는지 확인"))

    # 장기요양 — 건강보험료 × 비율, 10원 미만 절사
    rr = pick("lt_ratio", m)
    if _pos(lt) and rr:
        basis = f"건강보험료 × {rr.value:.4f} ({rr.source}, {rr.confidence})" + (f" — {rr.note}" if rr.note else "")
        if not _pos(hi):
            out.append(Audit("공제검산", "장기요양보험", CHECK,
                             f"장기요양 {won(lt)}원이 있는데 건강보험 공제가 없음 — 장기요양은 건강보험료에 붙어 걷힘", basis))
        else:
            st, e = _cmp(lt, _lt_expected(hi, implied.get("건강보험"), m))
            if st:
                out.append(Audit("공제검산", "장기요양보험", st,
                                 f"건강보험 {won(hi)}원 × {rr.value:.4f} = {won(e)}원"
                                 + ("" if st == OK else f" / 원본 {won(lt)}원 (끝수 차이 {won(lt - e)}원)"), basis))
            else:
                out.append(Audit("공제검산", "장기요양보험", CHECK,
                                 f"건강보험 {won(hi)}원 × {rr.value:.4f} = {won(e)}원인데 원본 {won(lt)}원 (차이 {won(lt - e)}원)"
                                 + (" — 다른 해 비율로 계산됐는지 확인" if abs(lt - e) > 50 else ""), basis))
    elif _pos(hi) and not _pos(lt):
        out.append(Audit("공제검산", "장기요양보험", CHECK,
                         f"건강보험 {won(hi)}원은 있는데 장기요양 공제가 없음 — 장기요양은 건강보험료와 함께 걷힘 (경감·면제 대상인지 확인)"))

    # 고용보험 — 보수 × 0.9%, 10원 미만 절사. 이번 달 과세급여 기준이면 일치, 보수월액 기준이면 참고
    if _pos(ei) and rei:
        basis = f"근로자 {_pct(rei.value)} ({rei.source}, {rei.confidence})"
        hit = None
        for t, td in tcands:
            st, e = _cmp(ei, {floor10(t * rei.value), floor10(floor1000(t) * rei.value)})
            if st:
                hit = (st, e, td)
                break
        if hit:
            st, e, td = hit
            out.append(Audit("공제검산", "고용보험", st,
                             f"이번 달 과세급여({td}) × {_pct(rei.value)} = {won(e)}원"
                             + ("" if st == OK else f" / 원본 {won(ei)}원 (끝수 차이 {won(ei - e)}원)"), basis))
        else:
            ref = implied.get("국민연금") or implied.get("건강보험")
            if ref and _cmp(ei, {floor10(ref * rei.value), floor10(floor1000(ref) * rei.value)})[0]:
                out.append(Audit("공제검산", "고용보험", INFO,
                                 f"원본 {won(ei)}원은 연금·건보와 같은 보수월액(약 {won(ref)}원) × {_pct(rei.value)} — "
                                 f"이번 달 과세급여({won(t0)}원)가 아니라 신고 보수 기준으로 뗌. 고용보험도 신고한 월평균보수로 매달 고지되고 "
                                 "다음 해 3월 보수총액신고로 정산되므로 정상일 수 있음", basis))
            else:
                b = _k(ei / rei.value)
                out.append(_base_diff("고용보험", ei, b, t0, t0d, basis))
        for p in pending("ei_emp", m):
            out.append(Audit("공제검산", "고용보험", INFO,
                             f"{p.start}부터 근로자 {_pct(p.value)}로 오를 수 있음 ({p.source}) — 확정 전이라 현재 요율로 검산", p.source))

    # 지방소득세 = 소득세 × 10%, 10원 미만 절사
    it, lit = _val(rec, "소득세"), _val(rec, "지방소득세")
    rl = pick("local_tax", m)
    if it is not None and lit is not None and rl and (_pos(it) or _pos(lit)):
        st, e = _cmp(lit, floor10(it * rl.value))
        basis = f"소득세 × 10% ({rl.source})"
        if st:
            out.append(Audit("공제검산", "지방소득세", st, f"소득세 {won(it)}원 × 10% = {won(e)}원"
                             + ("" if st == OK else f" / 원본 {won(lit)}원"), basis))
        else:
            out.append(Audit("공제검산", "지방소득세", CHECK,
                             f"소득세 {won(it)}원 × 10% = {won(e)}원인데 원본 {won(lit)}원", basis))
    return out


def _base_diff(name, actual, implied_base, t0, t0d, basis) -> Audit:
    """이번 달 과세급여로 재현 안 됨 → 신고 보수월액 기준일 수 있음(참고) / 너무 동떨어지면 확인 필요."""
    ratio = implied_base / t0 if t0 else D(0)
    msg = (f"원본 {won(actual)}원은 보수 약 {won(implied_base)}원에 해당 — 이번 달 과세급여({t0d} = {won(t0)}원)와 다름. ")
    if D("0.5") <= ratio <= D("2"):
        return Audit("공제검산", name, INFO, msg +
                     "4대보험은 지급액이 아니라 신고한 보수월액으로 매달 같은 금액을 떼는 게 원칙이라, 상여·연장근로로 "
                     "이번 달만 다르면 정상. 여러 달 계속 크게 다르면 보수월액 변경신고나 4월 정산 차액이 생길 수 있음", basis)
    return Audit("공제검산", name, CHECK, msg + "차이가 커서(절반 미만 또는 두 배 초과) 다른 직원·다른 달 값이 아닌지 확인", basis)


# ───────────────────────── L4 유형 신호 (근로자 정보로 설명되는지)

def _age(birth: str | None, month: str | None):
    if not birth or not month:
        return None
    s = "".join(ch for ch in str(birth) if ch.isdigit())
    if len(s) >= 8:
        y = int(s[:4])
    elif len(s) == 6:   # YYMMDD
        y = int(s[:2]) + (1900 if int(s[:2]) > int(month[2:4]) else 2000)
    else:
        return None
    return int(month[:4]) - y


def audit_signals(rec: PayrollRecord) -> list[Audit]:
    m = _month(rec)
    out: list[Audit] = []
    if not m:
        return out
    np_, hi, ei = _val(rec, "국민연금"), _val(rec, "건강보험"), _val(rec, "고용보험")
    if rec.income_type == IncomeType.DAILY:
        out.append(Audit("유형신호", "일용근로", INFO,
                         "일용근로자 — 국민연금·건강보험은 한 달 8일 이상 또는 60시간 이상 등 요건을 채울 때만 적용, "
                         "고용보험은 근로내용확인신고(다음 달 15일)로 신고. 소득세는 (일급 − 15만원) × 6% × 45%",
                         "리서치 §일용근로자 (국민연금 8일·60시간 요건의 and/or는 미확인)"))
        return out
    if rec.income_type == IncomeType.BUSINESS:
        ev = [f"{k} {won(a.value)}" for k, a in rec.attendance.items() if a.value]
        out.append(Audit("유형신호", "3.3% 사업소득", INFO,
                         "사업소득(3.3%)으로 처리 — 근로자인지는 계약 이름이 아니라 실제 일하는 방식으로 판단해요"
                         "(업무 지시·감독, 근무시간·장소 구속, 고정급 성격 등). 3.3%로 처리했다는 사실만으로 근로자가 아니라고 볼 수 없어요."
                         + (f" 원본에 시간 단위 기록이 있음({', '.join(ev)}) — 정해진 시간표에 따라 일하면 근로자 판단 요소가 될 수 있음" if ev else "")
                         + " 판단은 노무사·세무사에게 (2026-03 고용노동부 '가짜 3.3' 기획감독: 108곳 중 72곳에서 1,070명 적발)",
                         "대법원 2006.12.7. 선고 2004다29736, 고용노동부 보도자료 2026-03-19 (리서치 §근로자성)"))
        return out
    if rec.income_type != IncomeType.WAGE:
        return out
    if _pos(np_) or _pos(hi):
        if not _pos(np_) and _pos(hi):
            age = _age(rec.employee.birth, m)
            why = f"만 {age}세 — 국민연금은 60세 이상이면 가입 대상 아님(정상)" if age is not None and age >= 60 else \
                "국민연금만 없음 — 60세 이상·18세 미만·외국인 적용 제외 등 사유 확인"
            out.append(Audit("유형신호", "국민연금 없음", INFO if age and age >= 60 else CHECK, why))
        return out
    # 연금·건보가 둘 다 없음
    hours = None
    for k in ("근로시간", "총근로시간", "월근로시간"):
        a = rec.attendance.get(k)
        if a is not None and a.value:
            hours = a.value
            break
    mw = pick("min_wage", m)
    g = rec.gross.value if rec.gross and rec.gross.value is not None else None
    hint = ""
    if hours is not None:
        if hours < 60:
            out.append(Audit("유형신호", "연금·건보 없음", INFO,
                             f"이달 근로시간 {won(hours)}시간 — 월 60시간 미만 단시간근로자는 국민연금·건강보험 적용 제외(정상)",
                             "국민건강보험법 시행령 제9조, 리서치 §단시간근로자"))
            if _pos(ei):
                out.append(Audit("유형신호", "고용보험만 공제", INFO,
                                 "월 60시간 미만이어도 3개월 이상 계속 근로하면 고용보험은 적용 — 정상일 수 있음",
                                 "리서치 §단시간근로자"))
            return out
        hint = f"이달 근로시간 {won(hours)}시간(60시간 이상)인데"
    elif g is not None and mw and g < mw.value * 60:
        hint = (f"임금총액 {won(g)}원이 월 60시간 × 최저임금({won(mw.value * 60)}원)보다 적어 단시간근로일 가능성이 높음 — "
                "근로시간 기록으로 확인하면")
    else:
        hint = "근로시간 기록이 없어 단시간 여부를 알 수 없음 —"
    if _pos(ei):
        out.append(Audit("유형신호", "고용보험만 공제", CHECK,
                         f"{hint} 국민연금·건강보험 없이 고용보험만 공제됨. 월 60시간 미만이면 정상(고용보험은 3개월 이상 근로 시 적용), "
                         "아니라면 연금·건보 취득신고(입사 14일 이내) 누락 가능", "리서치 §단시간근로자·§취득신고"))
    else:
        out.append(Audit("유형신호", "4대보험 공제 없음", INFO if "가능성이 높음" in hint else CHECK,
                         f"{hint} 4대보험 공제가 하나도 없음. 월 60시간 미만(주 15시간 미만) 초단시간이면 정상, "
                         "아니라면 취득신고 누락 또는 3.3% 처리 대상인지 확인 (산재보험은 공제 항목이 없음 — 사업주 부담)",
                         "리서치 §단시간근로자"))
    return out


# ───────────────────────── 달력·시점 안내

_CAL = {
    "01": "1월 — 4대보험 요율이 바뀌는 달. 공제액이 전 직원 일괄로 달라지는 게 정상",
    "02": "2월 — 근로소득 연말정산 환급·추징이 2월 급여에 반영되는 달 (3/10 신고)",
    "03": "3월 — 고용·산재 보수총액신고(3/15)와 연말정산 지급명세서 제출(3/10) 마감",
    "04": "4월 — 건강보험 연말정산분이 4월분 보험료에 붙는 달. 추가 공제·환급(건강보험정산)이 보이면 정상, 분할납부는 4월분 납부기한까지 신청",
    "07": "7월 — 국민연금 기준소득월액 정기결정(전년도 소득) 및 상·하한 변경. 연금 공제액이 바뀌는 게 정상",
}


def audit_calendar(rec: PayrollRecord) -> list[Audit]:
    m = _month(rec)
    out: list[Audit] = []
    if not m:
        return out
    if m[5:] in _CAL:
        out.append(Audit("달력", f"{int(m[5:])}월", INFO, _CAL[m[5:]], "리서치 §연간 컴플라이언스 캘린더"))
    if m == "2026-11":
        out.append(Audit("달력", "장기요양 계산방식", INFO,
                         "2026-11 보험료부터 장기요양 = 건강보험료 × 0.1314 (비율 반올림). 10월 이전과 고소득 구간에서 10원 차이가 날 수 있음",
                         "법률 제21690호, 리서치 §장기요양"))
    e = rec.employee
    for label, d in (("입사", e.join_date), ("퇴사", e.leave_date)):
        if d and str(d)[:7] == m:
            msg = (f"{label}월 ({d}) — 보험마다 부과 시작·종료 규칙이 다름(건강보험은 1일 입사가 아니면 다음 달부터 등). "
                   "첫 달·마지막 달 공제가 0이거나 정산분이 붙을 수 있음") if label == "입사" else \
                  (f"퇴사월 ({d}) — 건강보험 퇴직정산, 고용보험 상실신고 시 보수총액 신고. 정산 차액이 마지막 급여에 붙을 수 있음")
            out.append(Audit("달력", f"{label}월", INFO, msg, "리서치 §입사월·퇴사월 (원문 확인 필요)"))
    # 시점: 귀속월과 지급일이 다른 달이면 표시 (익월 지급)
    if rec.pay_date and str(rec.pay_date)[:7] > m:
        out.append(Audit("시점", "익월 지급", INFO,
                         f"귀속 {m}, 지급 {rec.pay_date} — 명세서는 지급일에 교부, 소득세 원천징수도 지급 시점 기준 "
                         f"(원천세는 지급한 달의 다음 달 10일 신고). 귀속은 일한 달({m})",
                         "근로기준법 제48조②, 소득세법 제134조, 리서치 §세 개의 시점"))
    # 지급상태: 지급총액은 있는데 실지급액이 0
    if rec.gross and rec.gross.value and rec.net and rec.net.value is not None and rec.net.value == 0:
        out.append(Audit("시점", "실지급액 0원", CHECK,
                         "임금총액은 있는데 실지급액이 0원 — 미지급(체불)이라면 임금명세서는 지급할 때 교부하고, "
                         "4대보험은 신고 보수로 계속 고지되며, 소득세는 1~11월분을 연말까지 안 주면 12/31에 지급한 것으로 봄(지급의제)",
                         "근로기준법 제43조·제48조②, 소득세법 제135조 (12월분 기한은 원문 확인 필요)"))
    return out


# ───────────────────────── 여러 달 묶어 보기

def audit_months(records: list[PayrollRecord]):
    """같은 사람이 여러 달 있으면: 지급액은 바뀌는데 연금·건보 공제가 그대로면 '신고 보수월액 기준 공제'로 설명된다."""
    groups = defaultdict(list)
    for r in records:
        if r.period and r.income_type == IncomeType.WAGE:
            e = r.employee
            groups[(r.workplace, e.name, e.birth or "", e.emp_no or "")].append(r)
    for recs in groups.values():
        months = sorted({r.period for r in recs})
        if len(months) < 2:
            continue
        sig = {r.period: (_val(r, "국민연금"), _val(r, "건강보험")) for r in recs}
        tax = {r.period: (taxable_estimates(r) or [(None, "")])[0][0] for r in recs}
        same_ded = len({v for v in sig.values()}) == 1 and all(_pos(a) for a, _ in sig.values())
        varies = len({v for v in tax.values() if v}) > 1
        if same_ded and varies:
            msg = (f"{months[0]}~{months[-1]} {len(months)}개월 동안 지급액은 달라도 연금·건보 공제가 같음 "
                   "→ 신고 보수월액 기준으로 떼고 있음 (정상). 이 경우 이번 달 계산과 다른 '참고' 표시는 설명됨")
            for r in recs:
                r.audits.append(Audit("공제검산", "여러 달 비교", INFO, msg, "리서치 §고지액과 공제액이 다른 이유"))
                for a in r.audits:
                    if a.layer == "공제검산" and a.name in ("국민연금", "건강보험", "고용보험") and a.state == INFO:
                        a.detail += " · 여러 달 비교로 확인됨"


# ───────────────────────── L3 법정 하한: 최저임금 · 사업장 규모

_MW_ITEMS = ("기본급", "직책수당", "식대", "자가운전보조금")   # 2024~ 매월 지급 복리후생비 전액 산입 (리서치 §최저임금 산입범위)


def audit_min_wage(rec: PayrollRecord) -> list[Audit]:
    m = _month(rec)
    mw = pick("min_wage", m)
    if not mw or rec.income_type != IncomeType.WAGE:
        return []
    basis = f"최저임금 시간급 {won(mw.value)}원 ({mw.source}, {mw.confidence})"
    rate = rec.attendance.get("시급")
    if rate is not None and rate.value:
        v = rate.value
        if v >= mw.value:
            return [Audit("법정하한", "최저임금", OK, f"시급 {won(v)}원 ≥ {m[:4]}년 최저임금 {won(mw.value)}원", basis)]
        if v >= (mw.value * D("0.9")).to_integral_value(rounding=ROUND_FLOOR):
            return [Audit("법정하한", "최저임금", INFO,
                          f"시급 {won(v)}원 < 최저임금 {won(mw.value)}원이지만 90% 이상 — 수습(1년 이상 계약, 3개월 이내, 단순노무 아님)이면 "
                          "감액 허용. 아니라면 미달", basis + " · 최저임금법 제5조②")]
        return [Audit("법정하한", "최저임금", CHECK, f"시급 {won(v)}원 < {m[:4]}년 최저임금 {won(mw.value)}원 (차이 {won(mw.value - v)}원)", basis)]
    # 월급제: 시급 열이 없으면 월 209시간(주 40시간 + 주휴) 환산으로만 본다 — 단시간이면 해당 없음
    parts = [(i.name_std, i.amount.value) for i in rec.pay_items() if i.name_std in _MW_ITEMS and i.amount.value]
    if not any(n == "기본급" for n, _ in parts):
        return []
    tot = sum((v for _, v in parts), D(0))
    monthly_min = mw.value * 209
    desc = " + ".join(f"{n} {won(v)}" for n, v in parts)
    if tot >= monthly_min:
        return [Audit("법정하한", "최저임금", OK, f"({desc}) = {won(tot)}원 ≥ 월 209시간 환산 {won(monthly_min)}원", basis)]
    if tot >= monthly_min * D("0.8"):
        return [Audit("법정하한", "최저임금", INFO,
                      f"({desc}) = {won(tot)}원 < 월 209시간 환산 {won(monthly_min)}원 — 주 40시간 근무라면 최저임금 미달 가능. "
                      "단시간이면 해당 없음 → 근로계약서의 소정근로시간 확인", basis)]
    return []   # 환산액의 80% 미만 → 단시간 근로로 보고 판단하지 않음 (근로시간 근거 없음)


def audit_workplace(records: list[PayrollRecord], profiles: dict | None = None):
    """사업장·귀속월별 인원 → 5인 분기 안내. 회사가 '사업장 정보'에 상시근로자 수를 적었으면 그 값을 쓴다.
    적지 않았으면 급여대장 인원(상시근로자 수 = 연인원 ÷ 가동일수의 대용치)이라 '참고'로만 쓴다."""
    profiles = profiles or {}
    groups = defaultdict(list)
    for r in records:
        if r.period and r.income_type in (IncomeType.WAGE, IncomeType.DAILY):
            groups[(r.file, r.workplace, r.period)].append(r)   # 파일별 (같은 장부의 PDF·엑셀을 두 번 세지 않게)
    base = ("근로기준법 제11조·시행령 제7조의2 (상시근로자 수 = 산정기간 연인원 ÷ 가동일수, 단시간·일용 포함), "
            "시행령 별표1 (5인 미만 적용 범위) — 2026-12-08 시행령 개정 내용 미확인")
    for (_f, wp, m), recs in groups.items():
        prof = profiles.get(wp) or {}
        hc = prof.get("headcount")
        n_file = len({(r.employee.name, r.employee.birth or "", r.employee.emp_no or "") for r in recs})
        if isinstance(hc, int) and hc > 0:
            n, src = hc, f"회사가 입력한 상시근로자 {hc}명 (사업장 정보)"
        else:
            n, src = n_file, f"이 급여대장 기준 {n_file}명"
        if n >= 5:
            msg = f"{src} — 상시 5인 이상: 연장·야간·휴일 가산(50%), 연차유급휴가, 해고 제한이 적용돼요."
        else:
            msg = (f"{src} — 상시 5인 미만: 연장·야간·휴일 가산수당과 연차유급휴가 의무가 없어요"
                   "(주휴수당·최저임금·퇴직금·임금명세서는 적용).")
        if not hc:
            msg += " 정확한 상시근로자 수(한 달 연인원 ÷ 가동일수)는 '4대보험 맞춰보기 → 사업장 정보'에 적어 주세요"
        for r in recs:
            r.audits.append(Audit("사업장", "상시근로자 5인 기준", INFO, msg, base))
            if n >= 5 and any("가산율 없이(1.0) 재현됨" in x for x in r.notes):
                r.audits.append(Audit("법정하한", "가산수당", CHECK,
                                      f"{src}인데 연장·야간·휴일 수당이 가산 없이(1.0배) 계산됨 — 상시 5인 이상이면 50% 가산 필요",
                                      "근로기준법 제56조"))
        audit_profile(recs, prof)


DURUNURI_PAY_CAP = {"2026": D(2700000)}   # 두루누리 2026 월평균보수 기준 (리서치 §두루누리, 2차 자료)


def audit_profile(recs: list[PayrollRecord], prof: dict):
    """사업자 형태·두루누리 지원 여부를 회사가 적었을 때만 붙는 안내."""
    form = prof.get("form")
    if form in ("개인", "법인") and recs:
        if form == "개인":
            msg = ("개인사업자 — 월 60시간 이상 일하는 직원이 1명이라도 있으면 대표도 건강보험·국민연금 직장가입자예요. "
                   "대표 보험료는 급여가 아니라 사업소득 기준(매년 5/31 신고, 6월~다음 해 5월 적용)이고, 가장 많이 받는 직원보다 낮게 잡을 수 없어요. "
                   "대표 본인은 고용·산재보험 대상이 아니고(임의가입 가능), 대표 급여는 비용(필요경비)으로 인정되지 않아요")
            basis = "국민건강보험법 시행령 제9조·제38조, 리서치 §개인사업자 대표"
        else:
            msg = ("법인 — 대표이사도 보수를 받으면 건강보험·국민연금 직장가입자예요. 근로자가 아니라 고용·산재보험은 적용되지 않아요. "
                   "무보수 대표의 처리는 공단 확인이 필요해요")
            basis = "리서치 §법인 대표이사 (무보수 대표 처리는 미확인)"
        recs[0].audits.append(Audit("사업장", f"{form}사업자 대표", INFO, msg, basis))
    if prof.get("durunuri"):
        for r in recs:
            m = r.period or ""
            cap = DURUNURI_PAY_CAP.get(m[:4])
            t = (taxable_estimates(r) or [(None, "")])[0][0]
            if not cap or t is None or t >= cap or r.income_type != IncomeType.WAGE:
                continue
            if _pos(_val(r, "국민연금")) or _pos(_val(r, "고용보험")):
                r.audits.append(Audit("공제검산", "두루누리", INFO,
                                      f"회사가 두루누리 지원을 받는다고 적었어요. 이 직원은 월 과세급여 약 {won(t)}원(< {won(cap)}원)이라 지원 대상일 수 있어요 — "
                                      "지원받는 직원은 공단 고지가 국민연금·고용보험의 80%만큼 줄어드니, 급여에서도 줄어든 금액만 떼야 해요. "
                                      "고지내역을 올리면 직원별로 맞춰 봐요",
                                      "두루누리 사회보험료 지원 2026: 10인 미만, 월평균보수 270만원 미만 신규가입자, 80%·최대 36개월 (리서치, 2차)"))


def audit_all(records: list[PayrollRecord], profiles: dict | None = None):
    for r in records:
        r.audits = audit_insurance(r) + audit_signals(r) + audit_min_wage(r) + audit_calendar(r)
    audit_months(records)
    audit_workplace(records, profiles)


def summary(records: list[PayrollRecord]) -> dict:
    c = defaultdict(int)
    for r in records:
        for a in r.audits:
            if a.layer == "공제검산":
                c[a.state] += 1
    return dict(c)


def worst(rec: PayrollRecord) -> str | None:
    """레코드의 가장 강한 상태 (화면 배지용): 확인 필요 > 참고 > 근사 > 일치."""
    order = [CHECK, INFO, NEAR, OK]
    states = {a.state for a in rec.audits if a.layer in ("공제검산", "유형신호", "법정하한")}
    for s in order:
        if s in states:
            return s
    return None
