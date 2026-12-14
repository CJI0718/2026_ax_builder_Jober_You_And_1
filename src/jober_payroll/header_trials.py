"""합계가 같아도 항목이 틀리는 경우를 검사한다. 어떤 각본도 올바른 배치표를 제시하지 않는다.

직원명 열이 낯선 경우와, 지급·공제의 두 항목이 서로 뒤바뀐 경우를 분리해 측정한다.
원본 헤더가 코드뿐인 대조군은 정답을 추측하는 대신 미확정으로 남아야 한다.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import random
import tempfile

from openpyxl import load_workbook

from .random_ledgers import NAMES
from .workbook_trials import case, measure, workbook

ALIASES = ("근무자명", "급여대상자명", "사원한글명", "종사자명", "직원 한글명", "근로자 한글명")
REVIEWERS = ("검토자 성명", "담당자 이름", "대표자 성명", "예금주 성명", "승인자 성명", "작성자 성함")
FAULTS = ("지급", "공제", "지급과 공제", "표준명 오선택", "지급명 누락")


def bad_spec(spec, fault):
    """의미만 바꾼다. 셀·행·열·값은 건드리지 않는다."""
    result = deepcopy(spec)
    swaps = {}
    if fault in ("지급", "지급과 공제"):
        swaps.update({"기본급": "식대", "식대": "기본급"})
    if fault in ("공제", "지급과 공제"):
        swaps.update({"소득세": "지방소득세", "지방소득세": "소득세"})
    if fault == "표준명 오선택":
        swaps["식대"] = "상여금"
    if fault == "지급명 누락":
        swaps["식대"] = None
    for f in result["fields"]:
        if f["std"] in swaps:
            f["std"] = swaps[f["std"]]
    return result


def write_sample(folder, data, index, scenario):
    coded = scenario == "코드만"
    folder = folder / scenario
    folder.mkdir(parents=True, exist_ok=True)
    path, spec = workbook(folder, data, index, coded)
    book = load_workbook(path)
    # 직원명 외에 검토자 이름이 한 열 더 있다. 값의 모양만으로는 대상자를 고를 수 없다.
    free = [c for c in range(1, 15) if c not in data.cols.values()]
    c = free[index % len(free)]
    second = REVIEWERS[index % len(REVIEWERS)] if scenario == "두 성명" else "검토 책임자"
    book.active.cell(data.first - 1, c, second if scenario in ("직원명", "두 성명") else f"Q{index:03d}_{c}")
    for j in range(len(data.rows)):
        manager = NAMES[(index + j + 2) % len(NAMES)]
        if manager == data.rows[j]["성명"]:
            manager = NAMES[(index + j + 3) % len(NAMES)]
        book.active.cell(data.first + j, c, manager)
    if not coded:
        name = ALIASES[index % len(ALIASES)] if scenario in ("직원명", "두 성명") else f"R{index:04}_A"
        book.active.cell(data.first - 1, data.cols["성명"], name)
        next(f for f in spec["fields"] if f["std"] == "성명")["label"] = name
    book.save(path)
    book.close()
    return path, spec


def run(folder, seed, count):
    rng = random.Random(seed)
    for i in range(count):
        data = case(rng, rng.randrange(150))
        fault = FAULTS[i % len(FAULTS)]
        for scenario in ("직원명", "두 성명", "원본 항목명", "코드만"):
            sample = replace(data, cols={**data.cols, "성명": 14}) if scenario == "두 성명" else data
            path, spec = write_sample(folder, sample, i, scenario)
            for mode in (("rule",) if scenario in ("직원명", "두 성명") else ("cascade", "react")):
                proposed = spec if mode == "rule" else bad_spec(spec, fault)
                row = measure(folder, sample, path, proposed, mode, "정상")
                labels = REVIEWERS if scenario == "두 성명" else ALIASES
                row.update(scenario=scenario, file=path.relative_to(folder).as_posix(),
                           fault=fault if mode != "rule" else labels[i % len(labels)])
                yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--seed", type=int, default=6791)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.count < 1:
        parser.error("파일 수는 양수로 입력하세요.")
    with tempfile.TemporaryDirectory() as tmp:
        rows = list(run(Path(tmp), args.seed, args.count))
    totals = defaultdict(Counter)
    for row in rows:
        out = totals[row["scenario"], row["mode"]]
        for k in ("target", "read", "exact", "wrong_confirmed", "confirmed"):
            out[k] += row[k]
        out["경로_" + row["source"]] += 1
        if row["exact"] < row["target"]:
            out["불일치_" + row["fault"]] += 1
    for key, counter in totals.items():
        print(*key, dict(counter))
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(dict(seed=args.seed, count=args.count, cases=rows),
                                          ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
