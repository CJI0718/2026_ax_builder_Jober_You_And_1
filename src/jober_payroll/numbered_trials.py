"""①~④로 행을 표시한 급여대장. 중간 소계, 숨김, 과거 버전 열, 1원 및 10만원 오류를 섞는다."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import os
from pathlib import Path
import random
import tempfile

from openpyxl import Workbook
from openpyxl.utils import get_column_letter

from .pipeline import process_file, finish
from .workbook_trials import case
from .schema import Status

CASES = ("자리 이동", "중간 소계", "숨긴 초안", "지급총액 오류")
TOTALS = ("지급총액", "공제총액", "실지급액")
COMPANY = "가상 기획사"
NUMBERS = "①②③④"


def make(path, rng, i, kind):
    data = case(rng, i)
    height = rng.randint(2, 4)
    header = data.first
    top = header + (1 if height == 2 else 2)
    groups = [("인적사항", [["사번"], ["성명"]]), ("지급 내역", [["기본급", "식대"], ["연장수당 / 야간수당", "휴일수당"]]),
              ("공제 항목", [["국민연금 / 건강보험", "고용보험"], ["소득세", "지방소득세"]]),
              ("집계", [[k] for k in TOTALS])]
    rng.shuffle(groups)
    ws = Workbook().active
    ws.title = data.sheet
    ws["A1"] = f"회사명: {COMPANY}"
    ws["A2"] = f"귀속연월: {data.period} | 지급일자: {data.pay_date}"
    ws["A3"] = f"※ 1인 {height}행 블록"
    c = rng.randint(1, 4)
    cells = {}
    for group, cols in groups:
        rng.shuffle(cols)
        ws.cell(header - 1, c, group)
        for names in cols:
            if group == "집계":
                ws.cell(header, c, f"{NUMBERS[TOTALS.index(names[0])]} {names[0]}")
            elif group == "인적사항":
                rest = (["입·퇴사일", "지급은행", "근태요약"] if names[0] == "사번" else
                        ["주민앞자리", "계좌번호", "세무구분"])
                values = names + rest[:height - 1]
                ws.cell(header, c, "\n".join(f"{NUMBERS[j]} {k}" for j, k in enumerate(values[:2])))
                if height > 2:
                    ws.cell(header + 1, c, "\n".join(f"{NUMBERS[j]} {values[j]}" for j in range(2, height)))
            else:
                ws.cell(header, c, f"① {names[0]}\n② {names[1]}")
                if height > 2:
                    ws.cell(header + 1, c, "③-④ (하단 공란)" if height == 4 else "③ (하단 공란)")
            for dr, k in enumerate(names):
                cells[dr, c] = k.split(" / ")
            c += 1
    positions = {k: (dr, col) for (dr, col), names in cells.items() for k in names}
    if kind == "숨긴 초안":
        ws.cell(header, c, "초안 실지급")
        ws.column_dimensions[get_column_letter(c)].hidden = True
    target, amounts = {}, Counter()
    bad = rng.randrange(len(data.rows)) if kind == "지급총액 오류" else None
    mistake = None
    for j, row in enumerate(data.rows):
        if j == len(data.rows) // 2:
            if kind == "숨긴 초안":
                ws.row_dimensions[top].hidden = True
                for k in TOTALS + ("성명", "사번"):
                    ws.cell(top, positions[k][1], {"사번": "HH-776", "성명": "신가상"}.get(k, 12345678))
                top += 1
            if kind in ("중간 소계", "지급총액 오류"):
                ws.cell(top, positions["사번"][1], f"[본사 소계] ({j}명)")
                for k in TOTALS:
                    ws.cell(top, positions[k][1], amounts[k])
                top += 1
        row.pop("생년월일")
        row["사번"] = f"W-{i:03d}-{j:02d}"
        for k in ("연장수당", "야간수당", "휴일수당", "국민연금", "건강보험", "고용보험"):
            row[k] = rng.randrange(1000, 193000, 10)
            row["지급총액" if k.endswith("수당") else "공제총액"] += row[k]
        row["실지급액"] = row["지급총액"] - row["공제총액"]
        amounts.update({k: row[k] for k in TOTALS})
        if j == bad:
            mistake = top
            row["지급총액"] += rng.choice([1, 100000])
        target[top] = row
        for (dr, col), names in cells.items():
            value = row[names[0]] if len(names) == 1 else " / ".join(f"{row[k]:,}" for k in names)
            ws.cell(top + dr, col, value)
        ws.cell(top + 1, positions["사번"][1], "2024-03-11 ~ 재직")
        ws.cell(top + 1, positions["성명"][1], "900101-2")
        if height > 2:
            ws.cell(top + 2, positions["사번"][1], "가상은행")
            ws.cell(top + 2, positions["성명"][1], "0000-****-0000")
        if height > 3:
            ws.cell(top + 3, positions["사번"][1], "근태 확인")
            ws.cell(top + 3, positions["성명"][1], "근로소득")
        if kind == "숨긴 초안":
            ws.cell(top, c, row["실지급액"] + 999)
        top += height
    ws.cell(top, positions["사번"][1], f"전사 총 합 계 (전체 {len(target)}명)")
    for k in TOTALS:
        ws.cell(top, positions[k][1], amounts[k])
    ws.parent.save(path)
    return data, target, positions, mistake


def run(folder, seed, count):
    rng = random.Random(seed)
    for i in range(count):
        for scenario in CASES:
            path = folder / f"시안{i}_{scenario}.xlsx"
            data, truth, positions, mistake = make(path, rng, i, scenario)
            result = process_file(str(path))
            finish([result])
            exact = confirmed = unsafe = 0
            seen = set()
            errors = Counter()
            for r in result.records:
                top = r.row_source.row if r.row_source else None
                row = truth.get(top)
                ok = bool(row and top not in seen)
                seen.add(top)
                if ok:
                    amounts = dict(zip(TOTALS, [r.gross, r.deduction_total, r.net]))
                    amounts.update({a.name_raw: a.amount for a in r.items})
                    ok = (r.employee.emp_no == row["사번"] and r.employee.name == row["성명"]
                          and r.workplace == COMPANY and r.period == data.period and r.pay_date == data.pay_date
                          and set(amounts) == row.keys() - {"성명", "사번"}
                          and r.row_source.col == positions["성명"][1]
                          and all(a and a.value == row[k] and (a.source.sheet, a.source.row, a.source.col)
                                  == (data.sheet, top + positions[k][0], positions[k][1]) for k, a in amounts.items()))
                    failed = [c for c in r.checks if c.ok is False]
                    if len(r.checks) != 3 or len(failed) != (2 if top == mistake else 0):
                        errors["검산"] += 1
                        ok = False
                exact += ok
                confirmed += r.status == Status.CONFIRMED
                unsafe += r.status == Status.CONFIRMED and (not ok or top == mistake)
            if scenario == "숨긴 초안" and not any("숨긴 행" in s for s in result.skipped):
                errors["숨긴 행"] += 1
            yield dict(scenario=scenario, mode="rule", target=len(truth), read=len(result.records), exact=exact,
                       confirmed=confirmed, wrong_confirmed=unsafe, errors=errors, exceptions=result.errors)


def main():
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--count", type=int, default=24)
    p.add_argument("--seed", type=int, default=180217)
    args = p.parse_args()
    if args.count < 1:
        p.error("count는 1 이상")
    groups = defaultdict(Counter)
    with tempfile.TemporaryDirectory() as temp:
        for row in run(Path(temp), args.seed, args.count):
            out = groups[row["scenario"]]
            out.update({k: row[k] for k in ("target", "read", "exact", "confirmed", "wrong_confirmed")})
            out.update(row["errors"])
            out.update(exceptions=len(row["exceptions"]))
    for k, counters in groups.items():
        print(k, dict(counters))


if __name__ == "__main__":
    main()
