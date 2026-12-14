"""가상 엑셀 급여대장의 값·인원·출처와 잘못된 확정을 따로 측정한다.

같은 직원·금액·셀 배치로 한글 헤더와 암호형 헤더 두 벌을 만든다.
Cascade와 ReAct의 각본은 배치만 제공한다. 원본 금액·단위·날짜는 알려 주지 않는다.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from openpyxl import Workbook

from .extract import extract_file
from .llm import assist, config
from .random_ledgers import FAULTS, FIELDS, NAMES, _script
from .schema import Status
from .verify import verify_all

STYLES = ("셀날짜", "동명이인", "연월슬래시", "연월일숫자", "두칸제목", "전각구분", "일천원", "천원",
          "만원", "천원각주", "유니코드", "원화접미", "한국어생일", "다음해지급", "천단위공백")
UNITS = {"천원": (1000, "(단위 : 천 원)"), "만원": (10000, "[단위: 만원]"),
         "일천원": (1000, "금액단위: 1,000원"), "천원각주": (1000, "※ 금액 단위 : 천원")}


@dataclass
class Case:
    style: str
    period: str
    pay_date: str
    sheet: str
    first: int
    cols: dict
    rows: list


def case(rng, index):
    style = STYLES[index % len(STYLES)]
    month = 12 if style == "다음해지급" else rng.randint(1, 11)
    period = f"2026-{month:02d}"
    pay_date = f"{2026 + month // 12}-{month % 12 + 1:02d}-{rng.randint(1, 10):02d}"
    fields = list(FIELDS)
    rng.shuffle(fields)
    cols = dict(zip(fields, sorted(rng.sample(range(1, 14), len(fields)))))
    rows = []
    names = rng.sample(NAMES, rng.randint(4, 10))
    if style == "동명이인":
        names[-1] = names[0]
    for i, name in enumerate(names):
        birth = dt.date(1997 + i, rng.randint(1, 12), rng.randint(1, 28))
        base, meal = rng.randrange(1700000, 5100000, 10), rng.choice([100000, 200000, 150000])
        tax = rng.randrange(19000, 307000, 10)
        local = tax // 100 * 10
        rows.append(dict(성명=name, 생년월일=birth, 기본급=base, 식대=meal, 소득세=tax, 지방소득세=local,
                         지급총액=base + meal, 공제총액=tax + local, 실지급액=base + meal - tax - local))
    return Case(style, period, pay_date, "직원 급여", rng.randint(5, 9), cols, rows)


def _value(k, v, style):
    if k == "성명":
        return v
    if k == "생년월일":
        if style == "연월일숫자":
            return int(v.strftime("%Y%m%d"))
        if style == "한국어생일":
            return v.strftime("%Y년 %m월 %d일")
        return v
    if style == "유니코드":
        return "\u200e" + f"{v:,}" + "\u200e원"
    if style == "원화접미":
        return f"{v:,} ₩"
    if style == "천단위공백":
        return f"{v:,}".replace(",", "\u00a0")
    return v / UNITS[style][0] if style in UNITS else v


def workbook(folder, data, index, coded):
    wb = Workbook()
    ws = wb.active
    ws.title = data.sheet
    ym, day, style = data.period, data.pay_date, data.style
    if style == "연월슬래시":
        ym, day = ym.replace("-", "/"), day.replace("-", "/")
    if style == "연월일숫자":
        ym, day = ym.replace("-", ""), day.replace("-", "")
    title = f"가상카페 급여대장 (귀속 {ym}, 지급일 {day})"
    if style == "전각구분":
        title = f"가상카페 급여대장 (귀속연월：{ym} 지급일자：{day})"
    if style == "다음해지급":
        title = f"가상카페 급여대장 (지급일 2027년 1월 {int(day[-2:])}일 | 귀속 {ym})"
    if style == "두칸제목":
        ws["A1"], ws["F1"], ws["K1"] = "회사명: 가상카페", f"귀속: {ym}", f"지급일: {day}"
    else:
        ws.merge_cells("A1:M1")
        ws["A1"] = title
    if style in UNITS:
        ws.cell(len(data.rows) + data.first + 1 if style == "천원각주" else 2, 1, UNITS[style][1])
    fields = []
    for k, c in data.cols.items():
        label = f"Q{index:03d}_{c}" if coded else k
        ws.cell(data.first - 1, c, label)
        fields.append({"dr": 0, "c": c, "label": label, "role": FIELDS[k],
                       "std": k if FIELDS[k] in ("id", "pay", "ded") else None})
        for r, row in enumerate(data.rows, data.first):
            ws.cell(r, c, _value(k, row[k], style))
    path = folder / f"sample_{index}_{'code' if coded else 'plain'}.xlsx"
    wb.save(path)
    wb.close()
    return path, {"views": ["grid:" + ws.title], "first_data_row": data.first, "block_height": 1, "fields": fields}


def mismatch(rec, data, workplace="가상카페"):
    """원본 이름 칸의 행으로 찾아 비교한다. 동명이인은 사라지거나 덮어써지지 않아야 한다."""
    row = rec.row_source.row if rec.row_source else None
    if row is None or not data.first <= row < data.first + len(data.rows):
        return ["행"]
    target = data.rows[row - data.first]
    checks = {"성명": rec.employee.name == target["성명"], "생일": rec.employee.birth == target["생년월일"].isoformat(),
              "사업장": rec.workplace == workplace, "귀속": rec.period == data.period,
              "지급일": rec.pay_date == data.pay_date, "항목수": len(rec.items) == 4}
    amounts = {"지급총액": rec.gross, "공제총액": rec.deduction_total, "실지급액": rec.net}
    amounts.update({item.name_std: item.amount for item in rec.items})
    for k, c in data.cols.items():
        if FIELDS[k] == "id":
            continue
        a = amounts.get(k)
        checks[k] = a and a.value == target[k] and a.source and (a.source.sheet, a.source.row, a.source.col) == (data.sheet, row, c)
    return [k for k, ok in checks.items() if not ok]


def measure(folder, data, path, spec, mode, fault, *, compare=mismatch):
    res = extract_file(str(path))
    summary = {}
    if mode != "rule":
        summary = assist.assist(str(path), res, transport=_script(spec, fault),
                                cfg=config.Config(mode=mode, cache=False), log_dir=str(folder / mode)) or {}
    verify_all(res.records)
    counts = Counter(r.row_source.row for r in res.records if r.row_source)
    exact = unsafe = 0
    reasons = Counter()
    for r in res.records:
        errors = compare(r, data)
        if r.row_source and counts[r.row_source.row] > 1:
            errors.append("중복")
        reasons.update(errors)
        exact += not errors
        unsafe += bool(errors) and r.status == Status.CONFIRMED
    return dict(style=data.style, mode=mode, target=len(data.rows), read=len(res.records), exact=exact,
                wrong_confirmed=unsafe, confirmed=sum(r.status == Status.CONFIRMED for r in res.records),
                blocked=sum(any("근거가 서로 다름" in q for q in r.questions) for r in res.records),
                errors=reasons, exceptions=res.errors, fault=fault if mode != "rule" else "-",
                source=summary.get("solved_by", "rule"), file=path.name)


def run(folder, seed, count):
    rng = random.Random(seed)
    for i in range(count):
        data = case(rng, i)
        fault = FAULTS[i % len(FAULTS)]
        for coded, modes in [(False, ("rule",)), (True, ("cascade", "react"))]:
            path, spec = workbook(folder, data, i, coded)
            for mode in modes:
                yield measure(folder, data, path, spec, mode, fault)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, default=15120)
    p.add_argument("--count", type=int, default=60)
    p.add_argument("--out", type=Path)
    args = p.parse_args()
    if args.count < 1:
        p.error("count는 1 이상")
    with tempfile.TemporaryDirectory() as tmp:
        folder = args.out or Path(tmp)
        if args.out:
            folder.mkdir(parents=True)
        totals, misses = {}, {}
        with (folder / "results.jsonl").open("w", encoding="utf-8") as fp:
            for trial in run(folder, args.seed, args.count):
                print(json.dumps(trial, ensure_ascii=False), file=fp, flush=True)
                mode = trial["mode"]
                total = totals.setdefault(mode, Counter())
                total.update({k: trial[k] for k in ("target", "read", "exact", "wrong_confirmed", "confirmed")})
                if trial["exact"] != trial["target"] or trial["read"] != trial["target"] or trial["exceptions"]:
                    misses.setdefault(mode, Counter())[trial["style"]] += 1
        print(f"seed={args.seed}, 모드별 {args.count}파일, 모델은 각본")
        for mode, total in totals.items():
            print(mode, dict(total), "오류 파일", dict(misses.get(mode, {})))


if __name__ == "__main__":
    main()
