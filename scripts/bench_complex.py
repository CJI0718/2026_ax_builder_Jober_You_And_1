"""합성 원본과 직원별 정답을 함께 만든다. API 비활성. PYTHONPATH=src 로 비교할 엔진을 선택."""
from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from dataclasses import dataclass
import json
import os
from pathlib import Path
import random
from tempfile import TemporaryDirectory

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from jober_payroll import pipeline, workbook_trials as W
from jober_payroll.schema import Status

KINDS = ("slips", "pages", "shift")
FAULTS = ("normal", "net", "hidden", "struck", "orphan", "formula")
SIDES = {"pay": "지급", "ded": "공제"}


@dataclass
class Sample:
    path: Path
    data: W.Case
    refs: list[dict]
    kind: str
    fault: str
    affected: int


def generate(folder, seed, i, kind, fault="normal", *, labels=None):
    """위쪽은 공통 제목. 직원 순서와 각 항목의 물리 위치로 정답을 따로 적는다."""
    rng = random.Random(f"{seed}_{kind}_{i}")
    data = W.case(rng, i)
    wb = Workbook()
    ws = wb.active
    ws.title = data.sheet
    ws["A1"] = f"가상카페 급여대장 (귀속 {data.period}, 지급일 {data.pay_date})"
    if data.style in W.UNITS:
        ws["A2"] = W.UNITS[data.style][1]
    top = data.first
    left = rng.randint(1, 4)
    refs = [{} for _ in data.rows]
    cut = rng.randrange(2, len(refs)-1)
    labels = labels or {}

    def write(j, k, r, c):
        val = data.rows[j][k]
        if fault == "net" and j == cut and k == "실지급액":
            val += 10000
        cell = ws.cell(r, c, W._value(k, val, data.style))
        refs[j][k] = (r, c)
        if j == cut and k == "식대":
            if fault == "hidden":
                ws.row_dimensions[r].hidden = True
            elif fault == "struck":
                cell.font = Font(strike=True)
            elif fault == "formula":
                cell.value = "=100000+50000"

    if kind == "slips":
        # 인쇄용 양식. 지급과 공제를 좌우로 놓고, 직원에 따라 수당 수와 항목 순서가 다르다.
        gap = rng.choice([2, 3, 4])
        for j, row in enumerate(data.rows):
            pay, ded = ["기본급", "식대"], ["소득세", "지방소득세"]
            if (j+i) % 3 == 1:
                pay.append("상여금")
                row["상여금"] = rng.randrange(100000, 600000, 10000)
                row["실지급액"] += row["상여금"]
                row["지급총액"] += row["상여금"]
            rng.shuffle(pay)
            rng.shuffle(ded)
            for a, b in [("성명", "생년월일"), ("지급항목", "공제항목"),
                         *[(k, ded[t] if t < len(ded) else None) for t, k in enumerate(pay)],
                         ("지급총액", "공제총액"), ("실지급액", None)]:
                for col, k in [(left, a), (left+gap, b)]:
                    if not k:
                        continue
                    ws.cell(top, col, labels.get(k, k))
                    if k in row:
                        write(j, k, top, col+1)
                    else:
                        ws.cell(top, col+1, "지급액" if k == "지급항목" else "공제액")
                top += 1
            top += rng.randint(0, 2)
    elif kind in ("pages", "shift"):
        keys = list(W.FIELDS)[2:]
        rng.shuffle(keys)
        height = rng.choice([2, 3]) if kind == "pages" else 1
        cols = sorted(rng.sample(range(left+2, left+14), (len(keys)+height-1)//height))
        loc = {"성명": (0, left), "생년월일": (0, left+1)}
        loc.update({k: (n % height, cols[n//height]) for n, k in enumerate(keys)})
        for j in range(len(data.rows)):
            if j in (0, cut):
                # 분할 인쇄된 두 번째 쪽. 표제가 같아도 실제 열이 달라질 수 있다.
                if j and kind == "shift":
                    loc = {k: (dr, c + (0 if k in ("성명", "생년월일") else 1)) for k, (dr, c) in loc.items()}
                for k, (dr, c) in loc.items():
                    ws.cell(top+dr, c, labels.get(k, k))
                top += height
            for k, (dr, c) in loc.items():
                write(j, k, top+dr, c)
            if height > 1:
                for c in (left, left+1):
                    ws.merge_cells(start_row=top, end_row=top+height-1, start_column=c, end_column=c)
            top += height + rng.randint(0, 2)
    else:
        raise ValueError(kind)
    if fault == "orphan":
        ws.cell(top, left, "정산 미반영")
        ws.cell(top, left+1, 37000)
    path = Path(folder) / f"synthetic-{seed}-{kind}-{i}-{fault}.xlsx"
    wb.save(path)
    wb.close()
    return Sample(path, data, refs, kind, fault, cut)


def inspect(res, sample):
    data = sample.data
    indexes = {pos["성명"]: j for j, pos in enumerate(sample.refs)}
    errors = Counter()
    exact = bad = confirmed = unsafe = 0
    coords = [(rec.row_source.row, rec.row_source.col) if rec.row_source else None for rec in res.records]
    duplicates = Counter(coords)
    for rec, pos in zip(res.records, coords):
        j = indexes.get(pos)
        err = []
        if j is None or duplicates[pos] > 1 or rec.row_source.sheet != data.sheet:
            err.append("이름 칸")
        else:
            row, refs = data.rows[j], sample.refs[j]
            amounts = {"지급총액": rec.gross, "공제총액": rec.deduction_total, "실지급액": rec.net}
            for item in rec.items:
                if SIDES.get(W.FIELDS.get(item.name_std, "pay")) != item.kind.value:
                    err.append("지급/공제")
                amounts[item.name_std] = item.amount
            if rec.employee.name != row["성명"] or rec.employee.birth != row["생년월일"].isoformat():
                err.append("직원")
            if (rec.workplace, rec.period, rec.pay_date) != ("가상카페", data.period, data.pay_date):
                err.append("제목")
            if len(rec.items)+5 != len(row):
                err.append("항목 수")
            for k, (r, c) in refs.items():
                if k in ("성명", "생년월일"):
                    continue
                a = amounts.get(k)
                if a is None or a.value != row[k]:
                    err.append(k)
                elif not a.source or (a.source.sheet, a.source.row, a.source.col,
                                      a.source.cell) != (data.sheet, r, c, f"{get_column_letter(c)}{r}"):
                    err.append(k + " 위치")
        exact += not err
        confirmed += rec.status == Status.CONFIRMED
        bad += rec.status == Status.CONFIRMED and bool(err)
        at_risk = sample.fault == "orphan" or (sample.fault != "normal" and j == sample.affected)
        unsafe += rec.status == Status.CONFIRMED and (bool(err) or at_risk)
        errors.update(err)
    return dict(kind=sample.kind, fault=sample.fault, style=data.style, target=len(data.rows),
                read=len(res.records), exact=exact, confirmed=confirmed, wrong_confirmed=bad, unsafe=unsafe,
                all_exact=exact == len(res.records) == len(data.rows) and not res.errors,
                issues=dict(errors), errors=len(res.errors), layouts=sorted({r.layout for r in res.records}))


def run(sample):
    res = pipeline.process_file(str(sample.path), ai_provider="off")
    pipeline.finish([res])
    return inspect(res, sample)


def main():
    ap = ArgumentParser()
    ap.add_argument("--report", type=Path, required=True)
    ap.add_argument("--seed", type=int, required=True)
    ap.add_argument("--count", type=int, default=15)
    ap.add_argument("--faults", nargs="+", choices=FAULTS, default=FAULTS)
    ap.add_argument("--kinds", nargs="+", choices=KINDS, default=KINDS)
    ap.add_argument("--stop-file", type=Path)
    args = ap.parse_args()
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0")
    print("engine", pipeline.__file__, flush=True)
    with args.report.open("x", encoding="utf8") as fp, TemporaryDirectory() as tmp:
        for kind in args.kinds:
            for fault in args.faults:
                total = Counter()
                for i in range(args.count):
                    if args.stop_file and args.stop_file.exists():
                        raise SystemExit("STOP")
                    sample = generate(tmp, args.seed, i, kind, fault)
                    row = run(sample)
                    print(json.dumps(dict(row, seed=args.seed, index=i), ensure_ascii=False), file=fp, flush=True)
                    total.update({k: v for k, v in row.items() if isinstance(v, int)})
                    sample.path.unlink()
                print(kind, fault, dict(total), flush=True)


if __name__ == "__main__":
    main()
