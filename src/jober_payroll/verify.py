"""검산 · 계산방법 재현 · 상태 판정.

원칙: 검산이 맞는 것만으로 확정하지 않는다. 식별·귀속월·지급일 근거가 있고 보류 사유가 없을 때만 확정.
계산방법은 코드가 산식으로 원본 금액을 **정확히 재현**했을 때만 적는다. 재현 못 하면 "확인 필요".
"""
from __future__ import annotations

from decimal import Decimal, ROUND_FLOOR
from fractions import Fraction
from itertools import combinations
from math import floor
import re

from .headers import FIXED_ALLOWANCES, conflict
from .normalize import calendar_date, valid_birth
from .context import missing_workplace
from .schema import Check, IncomeType, ItemKind, PayrollRecord, Status

_EVID = "코드 재현 일치 — 산식 결과가 원본 금액({src})과 같음"
MONTHLY_HOURS = Decimal(209)   # 주 40시간 + 주휴 8시간 기준 월 소정근로시간 (통상임금 산정 관행)
_TAX_LABEL = re.compile(r"국세|지방세|지방소득|소득세|주민세|원천|갑근세|세금|세액|tax|withhold|levy", re.I)
_SETTLED_TAX = re.compile(r"(?:(?:중도|연말)?정산(?:지방소득세|소득세|지방세)|(?:지방소득세|소득세|지방세)(?:중도|연말)?정산)(?:분|액)?")


def _unknown_tax(item):
    if item.name_std or not item.amount.value:
        return False
    # 구체적인 정산 세목은 일반 공제와 분리해 원문대로 표시한다. 괄호와 수식어를 지우지 않는다.
    raw = "".join(item.name_raw.split())
    return bool(_TAX_LABEL.search(raw) and not _SETTLED_TAX.fullmatch(raw))


def won(v) -> str:
    if v is None:
        return "—"
    v = Decimal(v)
    if v == v.to_integral_value():
        return f"{int(v):,}"
    return f"{v:,.2f}"


def _whole_seconds(hours):
    # 시간으로 나눈 값이 동일할 때만 정수 초로 되돌린다. 소수 시간을 임의로 반올림하지 않는다.
    seconds = (hours * 3600).to_integral_value()
    return int(seconds) if seconds / 3600 == hours else None


def _duration(hours) -> Fraction:
    """분·초를 나눈 순환소수에 시급과 배율을 곱할 때 1원이 사라지지 않도록 분수로 계산한다."""
    seconds = _whole_seconds(hours)
    return Fraction(seconds, 3600) if seconds is not None else Fraction(hours)


def hours_text(value) -> str:
    """1시간 20분이 1.33시간으로 반올림되어 표시한 계산식의 금액이 달라지지 않게 한다."""
    if value is None:
        return "—"
    value = Decimal(value)
    if value == value.to_integral_value():
        return f"{won(value)}시간"
    seconds = _whole_seconds(value)
    if seconds and seconds > 0:
        h, rem = divmod(seconds, 3600)
        m, s = divmod(rem, 60)
        return " ".join(f"{n}{label}" for n, label in ((h, "시간"), (m, "분"), (s, "초")) if n)
    return f"{value:f}시간"


def _floor(d: Decimal) -> Decimal:
    return d.to_integral_value(rounding=ROUND_FLOOR)


def _att(rec, *keys):
    for k in keys:
        a = rec.attendance.get(k)
        if a is not None and a.value is not None:
            return a.value
    return None


def _item(rec, std):
    for i in rec.items:
        if i.name_std == std and i.amount.value is not None:
            return i
    return None


# ───────────────────────── 검산

def _sum_check(rec, kind, total, label):
    items = [i for i in rec.items if i.kind == kind and i.amount.value is not None]
    target = "gross" if kind == ItemKind.PAY else "deduction_total"
    if any(gap.target == target or gap.item and gap.item.kind == kind for gap in rec.amount_gaps):
        return Check(label, None, "숫자로 확인할 칸이 있어 합계 검산 대기"), None
    if total is None or total.value is None:
        if ("지급총액" if kind == ItemKind.PAY else "공제총액") in rec.formula_refs:
            return Check(label, None, "원본 합계 수식의 계산 결과가 저장되지 않음"), None
        return Check(label, None, "원본에 합계 열 없음"), None
    s = sum((i.amount.value for i in items), Decimal(0))
    diff = total.value - s
    ok = abs(diff) < Decimal("0.5")
    current = "수정값" if total.edit else "원본"
    return Check(label, ok, f"항목합 {won(s)} / {current} {won(total.value)}" + ("" if ok else f" → 차이 {won(diff)}")), diff


def sums_passed(rec: PayrollRecord) -> bool:
    """지급 항목합과 실지급액을 비교했고, 비교 가능한 모든 검산이 맞았을 때만 집계."""
    if (rec.formula_refs or rec.amount_gaps or len(rec.checks) != 3
            or rec.checks[0].ok is not True or rec.checks[2].ok is not True):
        return False
    # 공제총액이 비면 세 번째 검산에서 공제 항목합을 사용한다.
    return rec.checks[1].ok is True or (rec.checks[1].ok is None and
            (rec.deduction_total is None or rec.deduction_total.value is None))


def run_checks(rec: PayrollRecord):
    rec.checks = []
    c1, d1 = _sum_check(rec, ItemKind.PAY, rec.gross, "지급 항목합 = 지급총액")
    c2, d2 = _sum_check(rec, ItemKind.DEDUCTION, rec.deduction_total, "공제 항목합 = 공제총액")
    rec.checks += [c1, c2]
    if any(gap.target in ("gross", "net", "deduction_total")
           or (gap.item and gap.item.kind == ItemKind.DEDUCTION and not rec.deduction_total)
           for gap in rec.amount_gaps):
        rec.checks.append(Check("지급총액 − 공제총액 = 실지급액", None, "숫자로 확인할 칸이 있어 검산 대기"))
    elif rec.gross and rec.net and rec.gross.value is not None and rec.net.value is not None:
        ded = rec.deduction_total.value if rec.deduction_total and rec.deduction_total.value is not None else \
            sum((i.amount.value for i in rec.deduction_items()), Decimal(0))
        diff = rec.gross.value - ded - rec.net.value
        ok = abs(diff) < Decimal("0.5")
        current = "수정값" if rec.net.edit else "원본"
        rec.checks.append(Check("지급총액 − 공제총액 = 실지급액", ok,
                                f"{won(rec.gross.value)} − {won(ded)} = {won(rec.gross.value - ded)} / {current} {won(rec.net.value)}"
                                + ("" if ok else f" → 차이 {won(diff)}")))
    else:
        why = ("실지급액 또는 지급총액 수식의 계산 결과가 저장되지 않음"
               if {"실지급액", "지급총액"} & rec.formula_refs.keys() else "실지급액 또는 지급총액 열 없음")
        rec.checks.append(Check("지급총액 − 공제총액 = 실지급액", None, why))

    # 불일치 사유를 질문으로
    if c1.ok is False:
        q = f"지급 항목합과 지급총액이 {won(d1)}원 다름"
        cand = _memo_candidate(rec, d1)
        if cand:
            q += f" — 메모 '{rec.memo}'에 근거한 후보: {cand}"
        rec.questions.append(q)
    if c2.ok is False:
        rec.questions.append(f"공제 항목합과 공제총액이 {won(d2)}원 다름 — 원본 합계 수식이 일부 항목을 빠뜨렸는지 확인")
    if rec.checks[2].ok is False:
        rec.questions.append("지급총액 − 공제총액이 실지급액과 다름")
    if (c1.ok is None and rec.income_type != IncomeType.BUSINESS and "지급총액" not in rec.formula_refs
            and not (rec.gross and rec.gross.value is not None) and not any(g.target == "gross" for g in rec.amount_gaps)):
        rec.questions.append("지급총액 열이 없어 임금총액을 확정할 수 없음")
    # 실지급액을 못 읽었으면(공제표가 따로 있거나 열을 놓침) 공제가 빠진 명세서가 나갈 수 있다 — 확정하지 않는다
    if (c1.ok is not None and (rec.net is None or rec.net.value is None)
            and "실지급액" not in rec.formula_refs and not any(g.target == "net" for g in rec.amount_gaps)):
        rec.questions.append("실지급액을 원본에서 읽지 못함 — 공제 내역(별도 공제표 등)이 빠졌는지 확인")


def memo_candidates(memo, diff):
    """메모에서 차이 금액과 정확히 같은 '항목명 + 금액'을 찾는다. [(항목명, 금액)] — 자동 추가는 하지 않는다."""
    import re
    if not memo or diff is None:
        return []
    out = []
    # 천 단위 쉼표('200,000원')도 한 숫자로 읽는다 — 차이 금액과 정확히 같을 때만 후보가 되므로 넓혀도 안전
    for m in re.finditer(r"(\D*?)(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(만)?", memo):
        n = Decimal(m.group(2).replace(",", ""))
        for mult in ((10000,) if m.group(3) else (1, 10000)):
            if n * mult == diff:
                out.append((re.sub(r"\s", "", m.group(1)) or "메모 항목", n * mult))
    return out


def _memo_candidate(rec, diff):
    c = memo_candidates(rec.memo, diff)
    if not c:
        return None
    word, v = c[0]
    return f"'{word}' {won(v)}원 항목 누락 (자동 추가하지 않음)"


# ───────────────────────── 계산방법 재현

def _hourly_candidates(rec):
    """(통상시급, 설명) 후보. 시급제는 시급 하나, 월급제는 기본급+고정수당 조합 ÷ 209."""
    rate = _att(rec, "시급")
    if rate:
        return [(rate, f"시급 {won(rate)}원")]
    base = _item(rec, "기본급")
    if base is None:
        return []
    fixed = [i for i in rec.pay_items() if i.name_std in FIXED_ALLOWANCES and i.amount.value]
    out = []
    for k in range(0, len(fixed) + 1):
        for combo in combinations(fixed, k):
            tot = base.amount.value + sum((i.amount.value for i in combo), Decimal(0))
            hr = _floor(tot / MONTHLY_HOURS)
            parts = " + ".join([f"기본급 {won(base.amount.value)}"] + [f"{i.name_raw} {won(i.amount.value)}" for i in combo])
            desc = f"통상시급 {won(hr)}원 [({parts}) ÷ 209, 원 미만 버림]" if combo else \
                f"통상시급 {won(hr)}원 [기본급 {won(base.amount.value)} ÷ 209, 원 미만 버림]"
            out.append((hr, desc))
    return out


_TARGETS = [
    # (표준 항목, 시간 키, [(배율 설명, 함수)])
    ("연장근로수당", ("연장시간",), [("1.5", lambda h: h * 3 / 2), ("1.0 (가산 없음)", lambda h: h)]),
    ("야간근로수당", ("야간시간",), [("0.5 (야간 가산분)", lambda h: h / 2),
                               ("1.5", lambda h: h * 3 / 2), ("1.0 (가산 없음)", lambda h: h)]),
    ("휴일근로수당", ("휴일시간",), [("1.5 (8시간 이내) / 2.0 (8시간 초과)",
                                lambda h: min(h, 8) * Fraction(3, 2) + max(h - 8, 0) * 2),
                               ("1.0 (가산 없음)", lambda h: h)]),
]


def derive_calc_basis(rec: PayrollRecord):
    cands = _hourly_candidates(rec)
    for std, hkeys, mults in _TARGETS:
        item = _item(rec, std)
        if item is None or item.amount.value in (None, 0) or item.calc_basis:
            continue
        h = _att(rec, *hkeys)
        if not h:
            rec.questions.append(f"{item.name_raw} {won(item.amount.value)}원의 계산방법 근거(시간)가 원본에 없음")
            continue
        hit = None
        elapsed = _duration(h)
        for hr, desc in cands:
            for mdesc, f in mults:
                if floor(Fraction(hr) * f(elapsed)) == item.amount.value:
                    hit = (hr, desc, mdesc)
                    break
            if hit:
                break
        if hit:
            hr, desc, mdesc = hit
            item.calc_basis = f"{desc} × {hours_text(h)} × {mdesc} = {won(item.amount.value)}원"
            item.basis_evidence = _EVID.format(src=item.amount.source.label())
            if mdesc.startswith("1.0"):
                rec.notes.append(f"{item.name_raw}: 가산율 없이(1.0) 재현됨 — 상시 5인 미만 사업장이면 가산 의무 없음(근로기준법 제11조), 사업장 규모 확인")
        else:
            rec.questions.append(f"{item.name_raw} {won(item.amount.value)}원을 {hours_text(h)} 기준으로 재현하지 못함 — 계산방법 확인 필요")

    rate = _att(rec, "시급")
    base = _item(rec, "기본급")
    hours = _att(rec, "근로시간")
    if rate and base and hours and not base.calc_basis:
        if floor(Fraction(rate) * _duration(hours)) == base.amount.value:
            base.calc_basis = f"시급 {won(rate)}원 × {hours_text(hours)} = {won(base.amount.value)}원"
            base.basis_evidence = _EVID.format(src=base.amount.source.label())
    wk = _item(rec, "주휴수당")
    wkh = _att(rec, "주휴시간")
    if rate and wk and wkh and wk.amount.value and not wk.calc_basis:
        if floor(Fraction(rate) * _duration(wkh)) == wk.amount.value:
            wk.calc_basis = f"시급 {won(rate)}원 × 주휴 {hours_text(wkh)} = {won(wk.amount.value)}원"
            wk.basis_evidence = _EVID.format(src=wk.amount.source.label())
    # 주휴수당: 주휴시간 열이 없으면 주 소정근로시간(열 또는 '시급(주18h)' 같은 급여형태 표기)으로 재현 시도
    #   1주 주휴시간 = 주 소정근로시간 ÷ 40 × 8 (주 15시간 미만은 주휴 없음), 주 수 후보 4·5
    if rate and wk and wk.amount.value and not wk.calc_basis:
        wh, wh_src = _weekly_hours(rec)
        if wh and wh >= 15:
            per_week = min(_duration(wh), Fraction(40)) / 5
            displayed = Decimal(per_week.numerator) / per_week.denominator
            for weeks in (4, 5):
                if floor(Fraction(rate) * per_week * weeks) == wk.amount.value:
                    wk.calc_basis = (f"시급 {won(rate)}원 × 주휴 {hours_text(displayed)}(주 {hours_text(wh)} ÷ 40 × 8) × {won(weeks)}주"
                                     f" = {won(wk.amount.value)}원")
                    wk.basis_evidence = _EVID.format(src=wk.amount.source.label()) + f" · 주 소정근로시간 근거: {wh_src}"
                    break
    daily = _item(rec, "일급")
    dr, dd = _att(rec, "일당"), _att(rec, "근무일수")
    if daily and dr and dd:
        if dr * dd == daily.amount.value:
            daily.calc_basis = f"일당 {won(dr)}원 × {won(dd)}일 = {won(daily.amount.value)}원"
            daily.basis_evidence = _EVID.format(src=daily.amount.source.label())
    # 연차미사용수당: 1일 통상임금(통상시급 × 8시간) × 미사용 일수 — 원본에 일수가 있고 정확히 맞을 때만
    au = _item(rec, "연차미사용수당")
    ad = _att(rec, "연차미사용일수")
    if au and au.amount.value and ad and not au.calc_basis:
        for hr, desc in cands:
            if _floor(hr * 8 * ad) == au.amount.value:
                au.calc_basis = f"{desc} × 8시간(1일) × 미사용 {won(ad)}일 = {won(au.amount.value)}원"
                au.basis_evidence = _EVID.format(src=au.amount.source.label())
                break
    lec = _item(rec, "강사료")
    lr, lh = _att(rec, "시간당강사료"), _att(rec, "강의시간")
    if lec and lr and lh and Fraction(lr) * _duration(lh) == lec.amount.value:
        lec.calc_basis = f"시간당 {won(lr)}원 × {hours_text(lh)}"
        lec.basis_evidence = _EVID.format(src=lec.amount.source.label())


def _weekly_hours(rec):
    import re
    a = rec.attendance.get("주근무시간")
    if a is not None and a.value:
        return a.value, f"주 근무시간 열 {a.source.label()}"
    pt = rec.employee.pay_type or ""
    m = re.search(r"주\s*(\d+(?:\.\d+)?)\s*(?:h|시간)", pt)
    if m:
        return Decimal(m.group(1)), f"급여형태 '{pt}'"
    return None, None


def _mid_period_change(rec):
    """귀속월 안에 입사·퇴사가 있으면 그 날짜 (월급 일할 계산 가능성)."""
    e = rec.employee
    if not rec.period:
        return None
    for label, d in (("입사", e.join_date), ("퇴사", e.leave_date)):
        if d and str(d)[:7] == rec.period and not str(d).endswith("-01"):
            return f"{label}일 {d}"
    return None


# ───────────────────────── 법정 기재사항 (근로기준법 시행령 제27조의2)

from .std_items import CALC_NEEDED as VARIABLE_ITEMS  # noqa: E402 — 계산방법이 필요한 항목 (schema의 calc_needed)


def legal_checklist(rec: PayrollRecord):
    """[(번호, 항목, 상태 ok|partial|missing, 설명)]"""
    e = rec.employee
    out = []
    ident = [x for x in (e.birth and "생년월일", e.emp_no and "사번") if x]
    # 고용노동부 FAQ 1: 성명만으로 특정 가능하면 성명만도 가능 (동명이인이면 judge에서 보류)
    dup = any("같은 이름이 둘" in q for q in rec.questions)
    out.append((1, "근로자를 특정할 수 있는 정보", "ok" if ident or not dup else "partial",
                f"성명 {e.name}" + (" + " + "·".join(ident) if ident else
                                  (" (동명이인 구분 불가)" if dup else " (사업장 내 동명이인 없음 — 성명으로 특정)"))))
    out.append((2, "임금지급일", "ok" if rec.pay_date else "missing", rec.pay_date or "원본에 없음 — 확인 필요"))
    out.append((3, "임금 총액", "ok" if rec.gross and rec.gross.value is not None else "missing",
                won(rec.gross.value) + "원" if rec.gross and rec.gross.value is not None else "원본에 없음"))
    pays = [i for i in rec.pay_items() if i.amount.value]
    pay_gaps = sum(1 for gap in rec.amount_gaps if gap.item and gap.item.kind == ItemKind.PAY)
    pay_status = "partial" if pay_gaps else "ok" if pays else "missing"
    out.append((4, "임금 구성항목별 금액", pay_status,
                f"{len(pays)}개 항목" + (f" · 금액 확인 대기 {pay_gaps}개" if pay_gaps else "")))
    var = [i for i in pays if i.name_std in VARIABLE_ITEMS or i.calc_basis]
    done = [i for i in var if i.calc_basis]
    att_known = [k for k in ("근무일수", "근로시간", "연장시간", "야간시간", "휴일시간") if k in rec.attendance]
    if not var:
        st, msg = "ok", "근로일수·시간에 따라 달라지는 항목 없음" + (f" (근태: {', '.join(att_known)})" if att_known else "")
    elif len(done) == len(var):
        st, msg = "ok", f"{len(done)}개 항목 계산방법 기재"
    else:
        st, msg = "partial", f"{len(var)}개 중 {len(done)}개만 계산방법 확인: 미확인 " + ", ".join(i.name_raw for i in var if not i.calc_basis)
    out.append((5, "계산방법 (연장·야간·휴일 시간 수 포함)", st, msg))
    deds = [i for i in rec.deduction_items() if i.amount.value]
    ded_gaps = sum(1 for gap in rec.amount_gaps if gap.target == "deduction_total" or
                   gap.item and gap.item.kind == ItemKind.DEDUCTION)
    total = rec.deduction_total.value if rec.deduction_total else None
    ded_status = "partial" if ded_gaps or (deds and total is None) else "ok"
    total_text = won(total) if total is not None else "확인 필요" if ded_gaps else "원본에 없음"
    out.append((6, "공제 항목별 금액과 총액", ded_status,
                f"{len(deds)}개 항목, 총액 " + total_text + (f" · 금액 확인 대기 {ded_gaps}개" if ded_gaps else "")))
    return out


# ───────────────────────── 상태 판정

def judge(rec: PayrollRecord, same_name_count: int = 1):
    if rec.income_type == IncomeType.BUSINESS:
        rec.status = Status.EXCLUDED
        rec.notes.append("사업소득(3.3% 원천징수) — 근로자가 아니므로 임금명세서 대상 아님. 별도 지급명세로 처리")
        return
    e = rec.employee
    if e.birth and not valid_birth(e.birth, rec.period):
        rec.questions.append("생년월일 형식이 맞지 않거나 귀속월보다 늦음 — 직원 명부와 대조해 입력 필요")
    elif not e.birth and not e.emp_no and not any("직원 식별 정보가" in q for q in rec.questions):
        if same_name_count > 1:
            rec.questions.append("같은 이름이 둘 이상인데 생년월일·사번이 없어 구분 불가")
        else:
            rec.notes.append("생년월일·사번 없음 — 사업장 내 동명이인이 없어 성명으로 식별")
    elif same_name_count > 1 and (e.birth or e.emp_no):
        rec.notes.append(f"동명이인 {same_name_count}명 — 생년월일/사번으로 구분 ({e.birth or e.emp_no})")
    if rec.period and not calendar_date(rec.period + "-01"):
        rec.questions.append("귀속월 근거 확인 필요 — 달력에 없는 귀속월")
    elif not rec.period:
        rec.questions.append(rec.period_source if (rec.period_source or "").startswith("귀속월 근거")
                             else "귀속월 근거가 원본에 없음")
    if rec.pay_date and not calendar_date(rec.pay_date):
        rec.questions.append("임금지급일 근거 확인 필요 — 달력에 없는 날짜")
    elif not rec.pay_date:
        rec.questions.append(rec.pay_date_source if (rec.pay_date_source or "").startswith("임금지급일 근거")
                             else "임금지급일 근거가 원본에 없음 (법정 기재사항 2)")
    if not rec.workplace_source or missing_workplace(rec.workplace):
        rec.questions.append(rec.workplace_source if (rec.workplace_source or "").startswith("사업장명 근거")
                             else "사업장명 근거가 원본에 없음 — 담당자가 지정 필요")
    for i in rec.deduction_items():
        # 산술로 공제임을 알아도 어느 세금인지는 확인되지 않는다.
        if _unknown_tax(i) and not (conflict(i.name_raw) and any(
                q.startswith("원본 열 제목의 구분이 충돌함") for q in rec.questions)):
            rec.questions.append(f"세금 항목 구분 필요 — '{i.name_raw}'의 세목을 원본과 대조해 주세요.")
        if i.amount.value is not None and i.amount.value < 0:
            rec.questions.append(f"{i.name_raw}이(가) 음수({won(i.amount.value)}) — 연말정산·중도정산 환급인지 확인")
        if i.name_std == "가불금" and i.amount.value:
            rec.notes.append("가불금 공제: 법령·단체협약 외 공제(근로기준법 제43조제1항 단서) — 근로자 동의 등 공제 근거 보관 권장")
    # 고용노동부 설명자료 FAQ 9: 입사·퇴사·결근 등으로 월 기본급이 달라지면 계산방법 기재 필요
    base = next((i for i in rec.pay_items() if i.name_std == "기본급" and i.amount.value), None)
    change = _mid_period_change(rec)
    if base and change and not base.calc_basis:
        rec.questions.append(f"귀속월 중 {change} — 기본급 {won(base.amount.value)}원이 일할 계산된 것으로 보이나 "
                             "계산방법(근로일수 등)이 원본에 없음 (고용노동부 FAQ: 기본급이 달라지면 계산방법 기재)")
    # 법정 기재사항 5(계산방법)가 빠진 근태 연동 항목이 있으면 확정하지 않는다 (2026-11-19 팀 결정, docs/12)
    missing = [i for i in rec.pay_items() if i.amount.value and i.name_std in VARIABLE_ITEMS and not i.calc_basis]
    for i in missing:
        if i.name_std == "주휴수당":
            rec.questions.append(f"{i.name_raw} {won(i.amount.value)}원의 산정 시간(주휴시간 또는 주 소정근로시간)이 원본에 없음 "
                                 "— 시급제는 근로시간을 포함한 계산방법 기재 필요 (시행령 제27조의2 제5호)")
    for i in rec.pay_items():
        if i.name_std == "연차미사용수당" and i.amount.value and not i.calc_basis:
            rec.questions.append(f"{i.name_raw} {won(i.amount.value)}원: 연차미사용수당의 계산방법(미사용 일수 × 1일 통상임금)이 원본에 없음 "
                                 "— 일수에 따라 달라지는 금액이라 계산방법 기재 필요 (시행령 제27조의2 제5호). "
                                 "매월 정액으로 미리 주는 고정 연차수당이면 '고정 연차수당'으로 바꾸세요")
    if any(i.name_std == "상여금" and i.amount.value for i in rec.pay_items()):
        rec.notes.append("상여금 등 부정기 지급 항목은 매월 지급 항목과 구분해 적는 것이 바람직 (고용노동부 작성례 4-1)")
    rec.questions = list(dict.fromkeys(rec.questions))
    rec.notes = list(dict.fromkeys(rec.notes))
    rec.status = Status.REVIEW if rec.questions else Status.CONFIRMED


def verify_all(records: list[PayrollRecord]):
    from collections import Counter
    cnt = Counter((r.file, r.workplace, r.period, r.employee.name) for r in records)
    # 같은 사람(성명 + 생년월일/사번)이 같은 파일·같은 달에 두 번 → 동명이인이 아니라 중복 (예: 시트를 복사해 둠).
    # 명세서가 두 번 나가지 않도록 둘 다 보류하고 어느 쪽이 맞는지 묻는다.
    def ident(r):
        e = r.employee
        return (r.file, r.workplace, r.period, e.name, e.birth or e.emp_no) if (e.birth or e.emp_no) else None
    same = {}
    for r in records:
        if ident(r):
            same.setdefault(ident(r), []).append(r)
    for rec in records:
        run_checks(rec)
        derive_calc_basis(rec)
        judge(rec, cnt[(rec.file, rec.workplace, rec.period, rec.employee.name)])
    for group in same.values():
        if len(group) > 1:
            where = ", ".join(r.row_source.label() if r.row_source else "?" for r in group)
            for r in group:
                r.questions.append(f"같은 직원(성명·생년월일)이 같은 달에 {len(group)}번 있음 ({where}) — 명세서는 한 번만 보내야 하므로 "
                                   "어느 쪽이 맞는지 확인 (시트 복사·수정 전 표가 남았는지)")
                r.status = Status.REVIEW
