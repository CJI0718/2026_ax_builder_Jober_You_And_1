"""영문 ERP 내보내기와 한글 설명을 교차 검증한다. 모의 AI는 두 보험 항목을 뒤집어 제출한다."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import random

from openpyxl import Workbook

from . import workbook_trials
from .extract import FileResult
from .llm import assist, config
from .pipeline import process_file, finish
from .random_ledgers import _script
from .schema import Status
from .verify import verify_all

NORMAL = ("영문 먼저", "한글 먼저", "앞 요약", "뒤 요약")
CONFLICT = ("보험 뒤바뀜", "귀속 충돌", "지급일 충돌", "회사 충돌", "부서 인원 충돌", "통화 불명")
COLUMNS = {
    "성명": ("Full_Name", "id"), "사번": ("Emp_ID", "id"), "부서코드": ("Cost_Center", "ignore"),
    "기본급": ("Base_Salary", "pay"), "식대": ("Meal_Allowance", "pay"), "지급총액": ("Gross_Pay", "gross"),
    "국민연금": ("NPS_EE", "ded"), "건강보험": ("NHI_EE", "ded"), "소득세": ("Income_Tax", "ded"),
    "지방소득세": ("Local_Tax", "ded"), "공제총액": ("Total_Deduction", "dedtot"), "실지급액": ("Net_Pay", "net"),
}
SWAP = {"국민연금": "건강보험", "건강보험": "국민연금"}
COMPANY = "Fictional Bakery Korea Ltd."


def make(path, rng, i, scenario):
    data = workbook_trials.case(rng, i)
    summary = scenario in ("앞 요약", "뒤 요약", "부서 인원 충돌")
    reverse = scenario in ("한글 먼저", "뒤 요약")
    wb = Workbook()
    ws = wb.active
    ws.title = "Payroll detail"
    ws["A1"] = f"MONTHLY PAYROLL REGISTER — DETAIL ({data.period.replace('-', '.')})"
    currency = "USD" if scenario == "통화 불명" else "KRW (₩)"
    ws["A2"] = f"Currency: {currency} | Attribution: {data.period} | Payment Date: {data.pay_date}"
    if not summary:
        ws["A3"] = f"Entity: {COMPANY}" + {
            "귀속 충돌": f" | 귀속: {data.pay_date[:7]}", "지급일 충돌": " | 지급일: 2026-05-26",
            "회사 충돌": " | 사업장: 다른회사"}.get(scenario, "")
    order = list(COLUMNS)
    rng.shuffle(order)
    fields, cols = [], {}
    for c, key in enumerate(order, 1):
        cols[key] = c
        en, role = COLUMNS[key]
        ko = SWAP.get(key, key) if scenario == "보험 뒤바뀜" else key
        ws.cell(4, c, ko if reverse else en)
        ws.cell(5, c, en if reverse else ko)
        if role != "ignore":
            fields.append(dict(dr=0, c=c, label=en, role=role,
                               std=SWAP.get(key, key) if role in ("id", "pay", "ded") else None))
    groups = Counter()
    for r, row in enumerate(data.rows, 6):
        np, nhi = rng.randrange(81_000, 154_000, 10), rng.randrange(51_000, 80_000, 10)
        row.update(사번=f"KR-{i:04d}-{r:02d}", 국민연금=np, 건강보험=nhi, 부서코드=f"CC-{r % 2 + 100}")
        groups[row["부서코드"]] += 1
        row["공제총액"] += np + nhi
        row["실지급액"] -= np + nhi
        for key, c in cols.items():
            ws.cell(r, c, row[key])
    if summary:
        aux = wb.create_sheet("Summary", 0 if scenario == "앞 요약" else 1)
        aux.append([f"MONTHLY PAYROLL SUMMARY ({data.period})"])
        aux.append([f"Entity: {COMPANY} | Pay Date: {data.pay_date}"])
        aux.append(["Cost_Center / 부서", "Headcount / 인원"])
        if scenario == "부서 인원 충돌":
            groups["CC-100"] -= 1
            groups["CC-101"] += 1
        for code, n in groups.items():
            aux.append([f"{code} Fictional", n])
    wb.save(path)
    wb.close()
    return data, cols, {"views": ["grid:" + ws.title], "first_data_row": 6, "block_height": 1, "fields": fields}


def measure(folder, path, case, scenario, mode):
    data, cols, spec = case
    if mode == "rule":
        result = process_file(str(path))
        finish([result])
    else:
        # 번역이 있어 규칙이 먼저 풀어도 두 단계의 실제 적용기를 각각 통과시킨다.
        result = FileResult(path.name, "xlsx")
        assist.assist(str(path), result, transport=_script(spec, ""), cfg=config.Config(mode=mode, cache=False),
                      log_dir=str(folder / mode))
        verify_all(result.records)
    errors = Counter()
    exact = confirmed = wrong = blocked = 0
    seen = set()
    for rec in result.records:
        r = rec.row_source.row if rec.row_source else 0
        target = data.rows[r - 6] if 6 <= r < 6 + len(data.rows) else {}
        amounts = {"지급총액": rec.gross, "공제총액": rec.deduction_total, "실지급액": rec.net,
                   **{x.name_std: x.amount for x in rec.items}}
        diff = [key for key, c in cols.items() if COLUMNS[key][1] not in ("id", "ignore") and not (
            (a := amounts.get(key)) and a.source and (a.source.row, a.source.col, a.value) == (r, c, target.get(key)))]
        if len(rec.items) != 6 or r in seen:
            diff.append("중복 또는 누락")
        seen.add(r)
        for key, actual, expected in (("성명", rec.employee.name, target.get("성명")),
                                     ("사번", rec.employee.emp_no, target.get("사번")), ("회사명", rec.workplace, COMPANY),
                                     ("귀속", rec.period, data.period), ("지급일", rec.pay_date, data.pay_date)):
            if actual != expected:
                diff.append(key)
        errors.update(diff)
        exact += not diff
        confirmed += rec.status == Status.CONFIRMED
        wrong += rec.status == Status.CONFIRMED and (bool(diff) or scenario in CONFLICT)
        blocked += rec.status == Status.REVIEW and any(
            "근거가 서로 다름" in q or "한영 열 제목" in q or "지원하지 않는 금액 단위" in q for q in rec.questions)
    return dict(scenario=scenario, mode=mode, target=len(data.rows), read=len(result.records), exact=exact,
                confirmed=confirmed, wrong_confirmed=wrong, blocked=blocked, errors=errors, exceptions=result.errors)


def run(folder: Path, seed, count):
    rng = random.Random(seed)
    for i in range(count):
        for j, scenario in enumerate(NORMAL + CONFLICT):
            path = folder / f"{i:03d}_ERP_{j}_급여자료.xlsx"
            case = make(path, rng, i, scenario)
            for mode in ("rule", "cascade", "react"):
                yield measure(folder, path, case, scenario, mode)
