"""같은 칸을 나눠 쓰는 지급·공제와 다단 직원 블록 시험. 외부 모델을 호출하지 않는다."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import os
from pathlib import Path
import random
import tempfile

from openpyxl import Workbook

from .extract import FileResult
from .llm import assist, config
from .pipeline import process_file
from .random_ledgers import FIELDS, _script
from .schema import Status
from .verify import verify_all
from .workbook_trials import case

CASES = ("한 칸 두 값", "줄바꿈", "지급·공제 병기", "세 값")
COMPANY = "(주)가상카페"
EXTRA = {"사번": "id", "국민연금": "ded", "건강보험": "ded", "고용보험": "ded"}


def make(path, rng, index, scenario, *, defect=""):
    """금액을 먼저 생성하고, 원본 좌표를 기록한 뒤 같은 좌표의 항목을 뒤집은 응답을 만든다."""
    data = case(rng, index)
    height = rng.randint(2, 4)
    top = data.first
    first = top + height
    ws = Workbook().active
    ws.title = data.sheet
    ws["A1"] = f"사업장: {COMPANY} (123-45-67890)"
    ws["A2"] = f"귀속월: {data.period} | 지급일: {data.pay_date}"
    ws.cell(1, 6, "작성: 가상 사무소")
    sep = "\n" if scenario == "줄바꿈" else " / "
    groups = [["사번"], ["성명"], ["기본급", "식대"] if scenario == "지급·공제 병기" else ["기본급"],
              ["지급총액"], ["공제총액"], ["실지급액"], ["소득세", "지방소득세"],
              ["건강보험", "국민연금", "고용보험"] if scenario == "세 값" else ["건강보험", "국민연금"]]
    if scenario != "지급·공제 병기":
        groups.append(["식대"])
    if scenario != "세 값":
        groups.append(["고용보험"])
    for titles in groups:
        rng.shuffle(titles)
    cols = rng.sample(range(1, 12), 7)
    positions = [(0, cols[0]), (0, cols[1]), (0, cols[2]), (0, cols[3]),
                 (1, cols[3]), (height - 1, cols[4]), (height - 1, cols[2])]
    free = [(dr, c) for dr in range(height) for c in cols if (dr, c) not in positions]
    # 헤더의 각 줄에 항목이 있게 한다.
    if height == 4:
        positions.append((2, cols[2]))
        free.remove(positions[-1])
    positions.extend(rng.sample(free, len(groups) - len(positions)))
    fields, origin = [], {}
    for (dr, c), names in zip(positions, groups):
        ws.cell(top + dr, c, sep.join(names))
        for part, k in enumerate(names):
            role = (FIELDS | EXTRA)[k]
            field = dict(dr=dr, c=c, label=k, role=role, std=k if role in {"id", "pay", "ded"} else None)
            if len(names) > 1:
                field["part"] = len(names) - 1 - part
            fields.append(field)
            origin[k] = (dr, c)
    target = {}
    for j, row in enumerate(data.rows):
        start = first + height * j
        row.pop("생년월일")
        row["사번"] = f"AA-{110 + j}"
        for key in ("국민연금", "건강보험", "고용보험"):
            row[key] = rng.randrange(1020, 152000, 10)
            row["공제총액"] += row[key]
            row["실지급액"] -= row[key]
        target[start] = row
        for (dr, c), names in zip(positions, groups):
            if len(names) > 1:
                parts = [f"{row[n]:,}" for n in names]
                if j == 0 and "소득세" in names:
                    if defect == "금액 초과":
                        parts.append("5,000")
                    if defect == "금액 누락":
                        parts.pop()
                value = sep.join(parts)
            else:
                value = row[names[0]]
                if j == 0 and names == ["실지급액"] and defect == "검산 불일치":
                    value += 1
            ws.cell(start + dr, c, value)
    last = first + len(target) * height
    if index % 2 == 0 or defect == "합계 오류":
        ws.cell(last, cols[0], f"합 계 (총 {len(target)}명)")
        for key in ("지급총액", "공제총액", "실지급액"):
            dr, c = origin[key]
            ws.cell(last + dr, c, sum(t[key] for t in target.values()) + int(defect == "합계 오류"))
    ws.parent.save(path)
    spec = dict(views=["grid:" + data.sheet], first_data_row=first, block_height=height,
                start_rows=list(target), fields=fields)
    return data, spec, target, origin


def compare(rec, data, target, origin):
    start = rec.row_source.row if rec.row_source else None
    if start not in target:
        return ["행"]
    row = target[start]
    amounts = {"지급총액": rec.gross, "공제총액": rec.deduction_total, "실지급액": rec.net}
    amounts.update({item.name_std: item.amount for item in rec.items})
    checks = {"성명": rec.employee.name == row["성명"] and rec.row_source.col == origin["성명"][1],
              "사번": rec.employee.emp_no == row["사번"], "항목명": all(i.name_std == i.name_raw for i in rec.items),
              "사업장": rec.workplace == COMPANY, "지급일": rec.pay_date == data.pay_date, "귀속": rec.period == data.period,
              "항목수": len(rec.items) == len(row) - 5}
    for k, a in ((k, amounts.get(k)) for k in row if k not in ("성명", "사번")):
        dr, c = origin[k]
        checks[k] = (a and a.value == row[k] and a.source
                     and (a.source.sheet, a.source.row, a.source.col) == (data.sheet, start + dr, c))
    return [k for k, v in checks.items() if not v]


def run(folder, seed, count):
    rng = random.Random(seed)
    for i in range(count):
        for scenario in CASES:
            path = folder / f"{i}_{scenario}.xlsx"
            data, spec, target, origin = make(path, rng, i, scenario)
            for mode in ("rule", "cascade", "react"):
                if mode == "rule":
                    res = process_file(str(path))
                else:
                    # 규칙에서 이미 처리한 경우에도 별도로 배치표 적용 단계를 시험한다.
                    res = FileResult(path.name, "xlsx")
                    transport = _script(spec, "정상")
                    transport["decisions"] = lambda body: {"answers": [], "usage": {}}
                    assist.assist(str(path), res, transport=transport, cfg=config.Config(mode=mode, cache=False),
                                  log_dir=str(folder / mode))
                    verify_all(res.records)
                errors = Counter()
                correct = confirmed = unsafe = 0
                counts = Counter(r.row_source.row for r in res.records if r.row_source)
                for rec in res.records:
                    bad = compare(rec, data, target, origin)
                    if rec.row_source and counts[rec.row_source.row] > 1:
                        bad.append("중복")
                    errors.update(bad)
                    correct += not bad
                    confirmed += rec.status == Status.CONFIRMED
                    unsafe += bool(bad) and rec.status == Status.CONFIRMED
                yield dict(scenario=scenario, mode=mode, target=len(target), read=len(res.records), exact=correct,
                           wrong_confirmed=unsafe, confirmed=confirmed, errors=errors, exceptions=res.errors)


def main():
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--count", type=int, default=12)
    p.add_argument("--seed", type=int, default=315220)
    args = p.parse_args()
    if args.count < 1:
        p.error("count는 1 이상")
    groups = defaultdict(Counter)
    with tempfile.TemporaryDirectory() as temp:
        for row in run(Path(temp), args.seed, args.count):
            out = groups[row["scenario"], row["mode"]]
            out.update({k: row[k] for k in ("target", "read", "exact", "confirmed", "wrong_confirmed")})
            out.update(row["errors"])
            out.update(exceptions=len(row["exceptions"]))
    for key, counts in groups.items():
        print(*key, dict(counts))


if __name__ == "__main__":
    main()
