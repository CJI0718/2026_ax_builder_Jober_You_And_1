"""다른 달 시트 누락과 숨긴 초안의 잘못된 포함을 따로 검사한다. 모델 각본은 첫 시트만 지정한다."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import replace
import json
from pathlib import Path
import random
import tempfile

from openpyxl import Workbook

from . import pipeline
from .llm import assist, config
from .random_ledgers import FIELDS, _script
from .schema import Status
from .workbook_trials import _value, case, mismatch, UNITS

SCENARIOS = ("혼합 범례", "숨긴 초안", "다음 달", "행열 이동", "다른 코드")


def _sheet(ws, data, names, *, legend=False):
    ws.title = data.sheet
    ws["A1"] = f"가상카페 급여대장 (귀속 {data.period}, 지급일 {data.pay_date})"
    if data.style in UNITS:
        ws.cell(2, 1, UNITS[data.style][1])
    fields = []
    for k, c in data.cols.items():
        ws.cell(data.first - 1, c, names[k])
        fields.append(dict(dr=0, c=c, label=names[k], role=FIELDS[k],
                           std=k if FIELDS[k] in ("id", "pay", "ded") else None))
        for r, row in enumerate(data.rows, data.first):
            ws.cell(r, c, _value(k, row[k], data.style))
    if legend:
        for i, (k, name) in enumerate(names.items(), data.first + len(data.rows) + 2):
            ws.cell(i, 1, name)
            ws.cell(i, 2, k)
    return {"views": ["grid:" + data.sheet], "first_data_row": data.first, "block_height": 1, "fields": fields}


def make(folder, i, scenario, one, two):
    wb = Workbook()
    names = {k: f"Q{i:03d}_{col}" for k, col in one.cols.items()}
    plain = {k: k for k in one.cols}
    spec = _sheet(wb.active, one, plain if scenario in ("혼합 범례", "숨긴 초안") else names)
    if scenario == "다음 달":
        two = replace(two, first=one.first, cols=one.cols)
    alt = (plain if scenario == "숨긴 초안" else {k: f"R{i:03d}_{c}" for k, c in two.cols.items()}
           if scenario == "다른 코드" else names)
    ws = wb.create_sheet()
    _sheet(ws, two, alt, legend=scenario == "혼합 범례")
    if scenario == "숨긴 초안":
        ws.sheet_state = "hidden" if i % 2 else "veryHidden"
    totals = wb.create_sheet("월간 요약")
    totals.append(["대상", "계", "자료"])
    totals.append(["합계", sum(r["실지급액"] for r in one.rows), len(one.rows)])
    path = folder / f"sheets_{i}_{SCENARIOS.index(scenario)}.xlsx"
    wb.save(path)
    wb.close()
    target = {one.sheet: one}
    if scenario != "숨긴 초안":
        target[two.sheet] = two
    return path, spec, target


def trial(folder, scenario, mode, path, spec, target):
    if mode == "rule":
        res = pipeline.process_file(str(path))
        summary = {}
    else:
        res = pipeline.extract_file(str(path))
        summary = assist.assist(str(path), res, transport=_script(spec, "정상"), log_dir=str(folder / mode),
                                cfg=config.Config(mode=mode, cache=False)) or {}
        pipeline.verify_all(res.records)
    pipeline.finish([res])
    gold = {(name, data.first + j) for name, data in target.items() for j in range(len(data.rows))}
    counts = Counter((r.row_source.sheet, r.row_source.row) for r in res.records)
    exact = wrong = 0
    reasons = Counter()
    for r in res.records:
        coord = r.row_source.sheet, r.row_source.row
        issues = mismatch(r, target[coord[0]]) if coord in gold else ["범위 밖"]
        if counts[coord] > 1:
            issues.append("중복")
        exact += not issues
        wrong += bool(issues) and r.status == Status.CONFIRMED
        reasons.update(issues)
    missing = len(gold - counts.keys())
    warned = any("읽지 않은 시트" in q for r in res.records for q in r.questions)
    return dict(file=path.name, scenario=scenario, mode=mode, target=len(gold), exact=exact, read=len(res.records),
                missing=missing, extra=len(counts.keys() - gold), errors=dict(reasons), wrong_confirmed=wrong,
                confirmed=sum(r.status == Status.CONFIRMED for r in res.records), warning=int(warned),
                route=summary.get("solved_by", mode), exceptions=res.errors)


def run(folder, seed, count):
    rng = random.Random(seed)
    for i in range(count):
        one = replace(case(rng, i), sheet="1차", period="2026-08", pay_date="2026-09-03")
        two = replace(case(rng, i + 7), sheet="2차", period="2026-09", pay_date="2026-10-04", first=one.first + rng.randint(1, 4))
        for scenario in SCENARIOS:
            path, spec, target = make(folder, i, scenario, one, two)
            modes = ("rule",) if scenario in ("혼합 범례", "숨긴 초안") else ("cascade", "react")
            for mode in modes:
                yield trial(folder, scenario, mode, path, spec, target)


def main():
    import os
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=4567)
    parser.add_argument("--count", type=int, default=15)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.count < 1:
        parser.error("파일 수는 1개 이상이어야 합니다.")
    with tempfile.TemporaryDirectory() as tmp:
        rows = list(run(Path(tmp), args.seed, args.count))
    groups = defaultdict(Counter)
    for r in rows:
        out = groups[r["scenario"], r["mode"]]
        for key in ("target", "exact", "read", "missing", "extra", "confirmed", "wrong_confirmed", "warning"):
            out[key] += r[key]
        out["경로_" + r["route"]] += 1
    for key, result in groups.items():
        print(*key, dict(result))
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(dict(seed=args.seed, count=args.count, rows=rows), ensure_ascii=False,
                                          indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
