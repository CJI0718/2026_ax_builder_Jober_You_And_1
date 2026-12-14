"""한 행에 직원과 귀속월·지급일을 같이 적는 통합 급여대장 시험. 원본 행과 금액 위치를 대조한다."""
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
from openpyxl.utils import get_column_letter

from .random_ledgers import FAULTS, FIELDS
from .workbook_trials import case, measure, mismatch, _value

CLEAR = ("영문", "국문", "연월 숫자", "날짜 셀", "혼합", "여러 회사")
REVIEW = ("두 귀속월", "제목과 날짜 불일치", "잘못된 날짜", "사업장 불일치", "행의 지급일 공란", "영문 지급일 충돌")
CASES = CLEAR + REVIEW


def make(path, data, scenario, coded, seed):
    rng = random.Random(seed)
    book = Workbook()
    sheet = book.active
    sheet.title = data.sheet
    sheet["A1"] = "회사명: 가상카페"
    if scenario == "여러 회사":
        sheet["A1"] = "통합 지급내역"
    if scenario == "사업장 불일치":
        sheet["A1"] = "회사명: 다른가게"
    if scenario in ("제목과 날짜 불일치", "잘못된 날짜", "행의 지급일 공란", "영문 지급일 충돌"):
        sheet["A2"] = "지급일: 2026-01-02"
    if scenario == "두 귀속월":
        sheet["A2"] = "귀속월: 2026-03"
    fields = []
    positions = [i for i in range(1, 17) if i not in data.cols.values()]
    period, paid, company, second = rng.sample(positions, 4)
    top = data.first - 1
    sheet.cell(top, period, "Pay Period" if scenario.startswith("영문") else rng.choice(("귀속 연월", "급여귀속월", "귀속월", "귀속년월")))
    sheet.cell(top, paid, "Pay Date" if scenario.startswith("영문") else rng.choice(("지급일", "급여 지급일자", "임금지급일", "지급일자")))
    if scenario in ("여러 회사", "사업장 불일치"):
        sheet.cell(top, company, rng.choice(("사업장명", "회사명")))
    if scenario == "두 귀속월":
        sheet.cell(top, second, "Pay Period")
    for k, c in data.cols.items():
        header = f"C{seed}_{c}" if coded else k
        sheet.cell(top, c, header)
        fields.append(dict(dr=0, c=c, label=header, role=FIELDS[k], std=k if FIELDS[k] in ("id", "pay", "ded") else None))
    truth = {}
    for i, person in enumerate(data.rows):
        r = data.first + i
        p = dt.date(2026, rng.choice((1, 4, 6, 9, 11, 12)), 1)
        day = (p.replace(day=28) + dt.timedelta(days=4)).replace(day=rng.randint(1, 10))
        wp = "가상제과" if i % 2 and scenario == "여러 회사" else "가상카페"
        if scenario in ("여러 회사", "사업장 불일치"):
            sheet.cell(r, company, wp)
        style = rng.choice(CLEAR[:4]) if scenario in ("혼합", "여러 회사") else scenario
        period_value, day_value = p.strftime("%Y-%m"), day.isoformat()
        if style == "국문":
            period_value, day_value = f"{p.year}년 {p.month}월", f"{day.year}년 {day.month}월 {day.day}일"
        if style == "연월 숫자":
            period_value, day_value = int(p.strftime("%Y%m")), int(day.strftime("%Y%m%d"))
        if style == "날짜 셀":
            period_value, day_value = p, day
        if scenario == "잘못된 날짜":
            day_value = "2026-02-30"
        if scenario == "행의 지급일 공란":
            day_value = None
        if scenario == "두 귀속월":
            sheet.cell(r, second, "202603")
        sheet.cell(r, period, period_value)
        sheet.cell(r, paid, day_value)
        for k, c in data.cols.items():
            sheet.cell(r, c, _value(k, person[k], rng.choice(("셀날짜", "한국어생일", "전각구분", "원화접미"))))
        truth[r] = (wp, p.strftime("%Y-%m"), day.isoformat())
    book.save(path)
    book.close()

    def compare(rec, data):
        r = rec.row_source.row if rec.row_source else None
        if r not in truth:
            return ["범위 밖"]
        wp, p, day = truth[r]
        issues = mismatch(rec, replace(data, period=p, pay_date=day), wp)
        if scenario in REVIEW:
            field = ("period" if scenario == "두 귀속월" else "workplace" if scenario == "사업장 불일치" else "pay_date")
            invalid = getattr(rec, field)
            source = getattr(rec, field + "_source") or ""
            if (invalid and not invalid.startswith("(")) or "근거" not in source:
                issues.append("검토 근거 없음")
        else:
            for loc, c in ((rec.period_source, period), (rec.pay_date_source, paid)):
                if f"!{get_column_letter(c)}{r}" not in (loc or ""):
                    issues.append("맥락 원본 위치")
        return issues

    spec = {"views": ["grid:" + data.sheet], "first_data_row": data.first, "block_height": 1, "fields": fields}
    return spec, compare


def run(folder, seed, count):
    rng = random.Random(seed)
    for i in range(count):
        data = case(rng, i)
        for j, scenario in enumerate(CASES):
            for coded, modes in [(False, ("rule",)), (True, ("cascade", "react"))]:
                path = folder / f"급여대장_{i}_{j}_{int(coded)}.xlsx"
                spec, compare = make(path, data, scenario, coded, seed + i)
                for mode in modes:
                    row = measure(folder, data, path, spec, mode, FAULTS[i % len(FAULTS)], compare=compare)
                    row["scenario"] = scenario
                    if scenario in REVIEW:
                        row["wrong_confirmed"] = row["confirmed"]
                        row["blocked"] = row["read"] - row["errors"].get("검토 근거 없음", 0)
                    yield row


def main():
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=911520)
    parser.add_argument("--count", type=int, default=16)
    args = parser.parse_args()
    if args.count < 1:
        parser.error("count는 1 이상")
    groups = defaultdict(Counter)
    with tempfile.TemporaryDirectory() as tmp:
        for row in run(Path(tmp), args.seed, args.count):
            out = groups[row["scenario"], row["mode"]]
            out.update({k: row[k] for k in ("target", "read", "exact", "confirmed", "wrong_confirmed", "blocked")})
            out.update(row["errors"])
            out.update(exceptions=len(row["exceptions"]))
    for key, counts in groups.items():
        print(*key, dict(counts))


if __name__ == "__main__":
    main()
