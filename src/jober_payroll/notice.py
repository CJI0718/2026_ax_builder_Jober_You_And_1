"""공단 고지내역 대조 (검증 층 L5) — docs/20.

사업주가 받은 4대보험 고지내역(직원별 보험료)과 명세서 공제액을 직원별로 맞춰 본다.
"고지액과 명세서 공제가 맞는가"는 세무사 인터뷰(2026-12-09)에서 들은 핵심이고, 시장 조사에서 비어 있던 기능이다.

입력 양식 (시제품 — 공단 실제 다운로드 양식을 확보하면 열 이름 사전만 늘린다):
- CSV 또는 xlsx 한 장. 첫 줄(또는 위쪽 몇 줄 중 하나)에 열 이름: 성명, (생년월일), 국민연금, 건강보험, 장기요양, 고용보험
- 금액은 **근로자 부담분**이 기본. 열 이름에 '합계'·'전체'·'총'이 있으면 국민연금·건강보험·장기요양은 ÷2로 근로자분을 만든다
  (고용보험은 사업주 몫에 고용안정·직업능력개발 요율이 더 붙어 ÷2가 안 되므로 합계만 있으면 비교하지 않는다).

원칙: 금액을 고치지 않는다. 차이가 나면 '왜 다를 수 있는지' 후보와 다음 행동만 적는다.
"""
from __future__ import annotations

import csv
import io
import os
import re
from dataclasses import dataclass, field
from decimal import Decimal as D, InvalidOperation, ROUND_FLOOR

from .audit import CHECK, INFO, NEAR, OK, Audit, floor10, won
from .rates import pick
from .schema import IncomeType, PayrollRecord

ITEMS = ("국민연금", "건강보험", "장기요양보험", "고용보험")
_COLS = {
    "성명": ("성명", "이름", "근로자명", "가입자명", "name"),
    "생년월일": ("생년월일", "주민번호", "주민등록번호", "birth"),
    "국민연금": ("국민연금", "연금"),
    "건강보험": ("건강보험", "건강"),
    "장기요양보험": ("장기요양", "요양"),
    "고용보험": ("고용보험", "고용", "실업급여"),
    "보수월액": ("보수월액", "기준소득월액", "월평균보수", "신고보수"),
}
_TOTAL_WORDS = ("합계", "전체", "총", "사업장")
_EMP_WORDS = ("근로자", "본인", "가입자부담")


@dataclass
class NoticeRow:
    name: str
    birth: str | None
    amounts: dict = field(default_factory=dict)   # 표준 항목 → 근로자분 (D) 또는 None(비교 불가)
    raw: dict = field(default_factory=dict)       # 원본 값·열 이름 (근거 표시용)
    line: int = 0
    base: D | None = None                         # 고지내역에 보수월액(기준소득월액) 열이 있으면 그 값


def _num(s):
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return D(str(s))
    t = re.sub(r"[,\s원]", "", str(s))
    if t in ("", "-"):
        return None
    try:
        return D(t)
    except InvalidOperation:
        return None


def _norm(h):
    return re.sub(r"[\s()（）\[\]_·]", "", str(h or "")).lower()


def _rows_from_file(path: str) -> list[list]:
    if path.lower().endswith((".xlsx", ".xlsm")):
        import openpyxl
        ws = openpyxl.load_workbook(path, data_only=True).worksheets[0]
        return [list(r) for r in ws.iter_rows(values_only=True)]
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp949"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    return [r for r in csv.reader(io.StringIO(text))]


def _map_header(row) -> dict | None:
    cols = {}
    for j, h in enumerate(row):
        n = _norm(h)
        if not n:
            continue
        for std, words in _COLS.items():
            if std in cols:
                continue
            if any(w in n for w in words):
                total = any(w in n for w in _TOTAL_WORDS) and not any(w in n for w in _EMP_WORDS)
                cols[std] = (j, str(h), total)
                break
    if "성명" in cols and any(k in cols for k in ITEMS):
        return cols
    return None


def read_notice(path: str) -> tuple[list[NoticeRow], list[str]]:
    """(행들, 메모). 열 이름 줄은 위쪽 10줄 안에서 찾는다."""
    rows = _rows_from_file(path)
    notes = []
    for hi, row in enumerate(rows[:10]):
        cols = _map_header(row)
        if cols:
            break
    else:
        return [], ["고지내역에서 '성명'과 보험 열(국민연금·건강보험·장기요양·고용보험)이 있는 줄을 찾지 못했어요"]
    for std, (_, h, total) in cols.items():
        if total and std in ("국민연금", "건강보험", "장기요양보험"):
            notes.append(f"'{h}' 열은 합계(근로자+사업주)로 보여 ÷2로 근로자분을 만들었어요")
        if total and std == "고용보험":
            notes.append(f"'{h}' 열은 합계로 보여 고용보험은 비교하지 않아요 (사업주 몫에 고용안정·직업능력개발 요율이 더 붙어 ÷2가 안 됨)")
    out = []
    for i, row in enumerate(rows[hi + 1:], start=hi + 2):
        j, _, _ = cols["성명"]
        name = str(row[j]).strip() if j < len(row) and row[j] is not None else ""
        if not name or name.replace(" ", "") in ("합계", "소계", "계", "총계", "합"):
            continue
        nr = NoticeRow(name=name, birth=None, line=i)
        if "생년월일" in cols:
            b = row[cols["생년월일"][0]] if cols["생년월일"][0] < len(row) else None
            nr.birth = str(b).strip()[:10] if b else None
        if "보수월액" in cols:
            j = cols["보수월액"][0]
            nr.base = _num(row[j]) if j < len(row) else None
        for std in ITEMS:
            if std not in cols:
                continue
            j, h, total = cols[std]
            v = _num(row[j]) if j < len(row) else None
            nr.raw[std] = (row[j] if j < len(row) else None, h)
            if v is None:
                nr.amounts[std] = None
            elif total and std == "고용보험":
                nr.amounts[std] = None
            elif total:
                nr.amounts[std] = (v / 2).to_integral_value(rounding=ROUND_FLOOR)
            else:
                nr.amounts[std] = v
        out.append(nr)
    return out, notes


def _val(rec, std):
    for i in rec.items:
        if i.name_std == std and i.amount.value is not None:
            return i.amount.value
    return None


def _bkey(b):
    s = re.sub(r"\D", "", str(b or ""))
    return s[-6:] if len(s) >= 6 else ""


def _match(rec: PayrollRecord, rows: list[NoticeRow]):
    cand = [r for r in rows if r.name == rec.employee.name]
    if len(cand) <= 1:
        return cand[0] if cand else None
    b = _bkey(rec.employee.birth)
    hit = [r for r in cand if b and _bkey(r.birth) == b]
    return hit[0] if len(hit) == 1 else None     # 동명이인을 생년월일로 못 가르면 붙이지 않는다


@dataclass
class Line:
    name: str
    item: str
    payslip: D | None
    notice: D | None
    state: str
    why: str
    record_id: str | None = None


def reconcile(records: list[PayrollRecord], rows: list[NoticeRow], period: str | None) -> list[Line]:
    """직원·항목별 대조 결과. 레코드에도 Audit(layer='고지대조')로 붙인다."""
    month = (period or "")[5:7]
    out: list[Line] = []
    attach = []      # (레코드, 항목, 줄, 고지 행) — 상태를 다 정한 뒤 레코드에 붙인다
    used = set()
    for rec in records:
        if rec.income_type == IncomeType.BUSINESS:
            continue
        nr = _match(rec, rows)
        has_ded = any((_val(rec, k) or 0) > 0 for k in ITEMS)
        if nr is None:
            if has_ded:
                ln = Line(rec.employee.name, "전체", None, None, CHECK,
                          "명세서에는 4대보험 공제가 있는데 고지내역에 이 직원이 없음 — 공단에 아직 가입(취득신고) 안 됐거나 "
                          "다른 사업장 번호로 신고됐을 수 있음. 공제만 하고 공단에 내지 않는 상태면 문제가 커지므로 먼저 확인",
                          rec.record_id)
                out.append(ln)
                rec.audits.append(Audit("고지대조", "고지 없음", CHECK, ln.why, "리서치 §취득신고·§공제 후 미납"))
            continue
        used.add(id(nr))
        if not has_ded and not any((v or 0) > 0 for v in nr.amounts.values()):
            out.append(Line(rec.employee.name, "전체", D(0), D(0), OK, "공제·고지 모두 0원 (적용 제외로 보임)", rec.record_id))
            continue
        for k in ITEMS:
            if k not in nr.amounts:
                continue
            p, n = _val(rec, k), nr.amounts[k]
            if n is None:
                ln = Line(rec.employee.name, k, p, None, INFO, "고지내역에서 이 항목은 비교할 수 없음 (빈칸 또는 합계만 있음)", rec.record_id)
            else:
                ln = _compare(rec, k, p or D(0), n, month, period, nr.base)
            out.append(ln)
            attach.append((rec, k, ln, nr))
    # 장기요양은 건강보험료에 비율을 곱해 나오므로, 같은 사람의 건강보험이 다르면 그 차이를 따라 움직인다
    bad_hi = {(l.name, l.record_id) for l in out if l.item == "건강보험" and l.state == CHECK}
    for l in out:
        if l.item == "장기요양보험" and l.state == CHECK and (l.name, l.record_id) in bad_hi:
            l.state, l.why = INFO, "건강보험 차이를 따라 같이 달라짐 — 건강보험 쪽을 먼저 확인하면 함께 풀림"
    for rec, k, ln, nr in attach:
        rec.audits.append(Audit("고지대조", k, ln.state,
                                f"명세서 공제 {won(ln.payslip)}원 / 공단 고지(근로자분) {won(ln.notice)}원 — {ln.why}",
                                f"고지내역 {nr.line}행 '{nr.raw.get(k, ('', ''))[1]}'"))
    for nr in rows:
        if id(nr) in used:
            continue
        if any((v or 0) > 0 for v in nr.amounts.values()):
            out.append(Line(nr.name, "전체", None, None, CHECK,
                            f"고지내역 {nr.line}행에는 있는데 이 달 급여대장에 없음 — 퇴사자 상실신고가 늦었거나(보험료가 계속 나감), "
                            "급여대장에서 빠진 직원인지 확인"))
    return out


def _compare(rec, k, p: D, n: D, month: str, period: str | None, nbase: D | None = None) -> Line:
    d = p - n
    name, rid = rec.employee.name, rec.record_id
    if d == 0:
        return Line(name, k, p, n, OK, "일치", rid)
    if abs(d) <= 10:
        return Line(name, k, p, n, NEAR, f"{won(d)}원 끝수 차이 (공단은 전체 보험료를 먼저 절사한 뒤 나눔)", rid)
    # 두루누리: 연금·고용 고지액이 근로자분의 20%(=80% 지원)인데 급여에서는 전액 공제
    if k in ("국민연금", "고용보험") and p > 0 and abs(n - p * D("0.2")) <= 20:
        return Line(name, k, p, n, CHECK,
                    "고지액이 공제액의 20% — 두루누리 사회보험료 지원(80%)으로 공단 고지가 줄었는데 급여에서는 전액을 뗀 것으로 보임. "
                    "지원받은 만큼 근로자에게서 덜 떼야 함 (지원은 근로자분에도 적용)", rid)
    if k in ("건강보험", "장기요양보험") and month == "04":
        return Line(name, k, p, n, INFO,
                    f"4월 — 건강보험 연말정산분({won(n - p)}원)이 고지에 붙는 달. 정산분을 급여에서 따로 공제할지(분할납부 포함) 정하면 됨", rid)
    if p == 0 and n > 0:
        return Line(name, k, p, n, CHECK,
                    "공단은 고지했는데 명세서에서 공제하지 않음 — 입사 첫 달이라 아직 안 뗐거나 공제 누락. "
                    "근로자분을 나중에 한꺼번에 떼려면 근로자 동의가 필요할 수 있음", rid)
    if n == 0 and p > 0:
        return Line(name, k, p, n, CHECK,
                    "명세서에서는 공제했는데 공단 고지가 0원 — 적용 제외 대상이거나 상실 처리됨. 뗀 돈이 공단에 가지 않으면 돌려줘야 함", rid)
    # 보수월액 차이로 설명되는지
    rate = {"국민연금": pick("np_emp", period), "건강보험": pick("hi_emp", period), "고용보험": pick("ei_emp", period)}.get(k)
    if rate:
        bp, bn = (p / rate.value / 1000).quantize(D(1)) * 1000, (n / rate.value / 1000).quantize(D(1)) * 1000
        src = f"공단 신고 보수월액 {won(nbase)}원(고지내역)" if nbase else f"공단은 약 {won(bn)}원"
        return Line(name, k, p, n, CHECK,
                    f"명세서는 보수 약 {won(bp)}원, {src} 기준 — 공단에 신고된 보수월액과 급여 계산 기준이 다름. "
                    "급여가 크게 바뀌었다면 보수월액 변경신고, 아니면 다음 정산(건강보험 4월·고용 3월 보수총액신고) 때 차액이 생김", rid)
    return Line(name, k, p, n, CHECK, f"{won(d)}원 차이 — 건강보험 공제와 고지가 같은지 먼저 확인 (장기요양은 건강보험료에 따라 움직임)", rid)


def store_path(out_dir: str, wp: str, period: str) -> str:
    safe = re.sub(r'[\\/:*?"<>|]', "_", f"{wp}__{period}")
    return os.path.join(out_dir, "notices", safe)


def load_saved(out_dir: str, wp: str, period: str):
    base = store_path(out_dir, wp, period)
    for ext in (".csv", ".xlsx"):
        if os.path.exists(base + ext):
            return base + ext
    return None
