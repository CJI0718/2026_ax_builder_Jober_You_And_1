"""급여 귀속월과 지급일, 작성일, 시트명, 회사명이 함께 나타나는 무작위 대장 시험."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import replace
import datetime as dt
import os
from pathlib import Path
import random
import tempfile

from openpyxl import Workbook

from .random_ledgers import FAULTS, FIELDS
from .workbook_trials import case, measure, _value

CLEAR = ("기본", "지급월 시트", "작성일 우선", "구분선", "제목 분리", "값 분리", "귀속 뒤표기", "지급일 뒤표기")
CONFLICT = ("귀속월 충돌", "지급일 충돌", "회사명 충돌")
CASES = CLEAR + CONFLICT


def make(path, data, index, scenario, coded, rng):
    month, day = data.period, data.pay_date
    paid = dt.date.fromisoformat(day)
    stamp = paid - dt.timedelta(days=1)
    label = f"회사명: 가상카페 귀속 {month} 지급일 {day}"
    sheet = "직원 급여"
    if scenario == "지급월 시트":
        sheet = f"{paid.year}년 {paid.month}월 지급분"
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    ws["A1"] = label
    if scenario == "작성일 우선":
        ws["A1"] = f"작성일 {stamp.year}년 {stamp.month}월 {stamp.day}일"
        ws["A2"] = label
    elif scenario == "구분선":
        ws["A1"] = f"사업장명: 가상카페 | 귀속년월: {month} | 임금지급일: {day}"
    elif scenario == "제목 분리":
        ws["A1"], ws["D1"], ws["H1"] = "상호: 가상카페", f"지급일자: {day}", f"귀속월: {month}"
    elif scenario == "값 분리":
        ws["A1"], ws["D1"] = "사업장명", "가상카페"
        ws["A2"], ws["D2"] = "급여 귀속연월", int(month.replace("-", ""))
        ws["G2"], ws["J2"] = "지급일자", paid
    elif scenario == "귀속 뒤표기":
        ws["A1"] = f"가상카페 급여대장 ({month} 귀속, 지급일 {day})"
    elif scenario == "지급일 뒤표기":
        ws["A1"] = f"가상카페 급여대장 (귀속 {month})"
        ws["A2"] = f"{paid.year}년 {paid.month}월 {paid.day}일 지급"
    elif scenario == "귀속월 충돌":
        ws["A2"] = f"귀속연월: {day[:7]}"
    elif scenario == "지급일 충돌":
        ws["A2"] = f"지급일자: {stamp.isoformat()}"
    elif scenario == "회사명 충돌":
        ws["A2"] = "사업장명: 다른카페"
    fields = []
    for k, c in data.cols.items():
        head = f"Q{index:03d}_{c}" if coded else k
        ws.cell(data.first - 1, c, head)
        fields.append(dict(dr=0, c=c, label=head, role=FIELDS[k], std=k if FIELDS[k] in ("id", "pay", "ded") else None))
        for r, row in enumerate(data.rows, data.first):
            style = rng.choice(("셀날짜", "한국어생일", "연월일숫자", "유니코드", "원화접미", "천단위공백"))
            ws.cell(r, c, _value(k, row[k], style))
    wb.save(path)
    wb.close()
    spec = {"views": ["grid:" + sheet], "first_data_row": data.first, "block_height": 1, "fields": fields}
    return replace(data, sheet=sheet), spec


def run(folder, seed, count):
    rng = random.Random(seed)
    for i in range(count):
        data = case(rng, i)
        for scenario in CASES:
            for coded, modes in [(False, ("rule",)), (True, ("cascade", "react"))]:
                path = folder / f"급여대장_통합_{i}_{CASES.index(scenario)}_{int(coded)}.xlsx"
                actual, spec = make(path, data, i, scenario, coded, random.Random(seed + i))
                for mode in modes:
                    row = measure(folder, actual, path, spec, mode, FAULTS[i % len(FAULTS)])
                    row["scenario"] = scenario
                    if scenario in CONFLICT:
                        row["wrong_confirmed"] = row["confirmed"]
                    yield row


def main():
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, default=124068)
    p.add_argument("--count", type=int, default=15)
    args = p.parse_args()
    if args.count < 1:
        p.error("count는 양수여야 합니다")
    groups = defaultdict(Counter)
    with tempfile.TemporaryDirectory() as tmp:
        for row in run(Path(tmp), args.seed, args.count):
            out = groups[row["scenario"], row["mode"]]
            out.update({k: row[k] for k in ("target", "exact", "read", "confirmed", "wrong_confirmed", "blocked")})
            out.update(row["errors"])
            out["exceptions"] += len(row["exceptions"])
    for key, out in groups.items():
        print(*key, dict(out))


if __name__ == "__main__":
    main()
