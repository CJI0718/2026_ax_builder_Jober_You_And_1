"""근로시간 표기·단위를 바꾼 가상 급여대장. 시간과 지급액의 원본 위치, 계산식 재현, 잘못된 확정을 측정한다."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import time, timedelta
from decimal import Decimal
from pathlib import Path
import random
import sys
import tempfile

from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jober_payroll.extract import extract_file
from jober_payroll.random_ledgers import NAMES
from jober_payroll.schema import Status
from jober_payroll.verify import verify_all

VALID = ("콜론", "초포함", "엑셀누적", "엑셀시간", "한글", "분", "시간분영문")
INVALID = ("일수혼입", "화폐혼입", "분초과")


def sample(path, rng, night=False, short=False):
    book = Workbook()
    ws = book.active
    ws.title = "근무내역"
    ws.append(["모의상점 급여대장 (귀속 2026-11, 지급일 2026-12-05)"])
    cols = ["성명", "사번", "시급", "근로시간", "기본급", "연장근로시간", "연장근로수당", "소득세", "지급총액", "공제총액", "실지급액"]
    rng.shuffle(cols)
    ws.append([k.replace("연장", "야간") if night else k for k in cols])
    truth = {}
    styles = VALID + INVALID
    for i, (name, style) in enumerate(zip(rng.sample(NAMES, len(styles)), styles)):
        hourly = rng.randrange(20, 41) * 600
        h = rng.randint(1, 15)
        m = rng.choice([1, 5, 10, 15, 20, 30, 40, 45, 55, 59]) if style in VALID else 0
        if style == "엑셀누적":
            h += 24
        minutes = 60 * h + m
        raw = {"콜론": f"{h}:{m:02}", "초포함": f"{h}:{m:02}:00", "엑셀누적": timedelta(minutes=minutes),
               "한글": f"{h}시간 {m}분", "분": f"{minutes}분", "시간분영문": f"{h}h {m}m",
               "일수혼입": f"{h}일", "화폐혼입": f"{h}원", "분초과": f"{h}:60"}.get(style)
        if style == "엑셀시간":
            raw = time(h, m)
        # 가상 원장 작성자가 분 단위로 계산한 원본 지급값. 엔진은 이 금액을 새로 생성하지 않는다.
        extra = hourly * minutes * (1 if night else 3) // 120 - int(short)
        base, tax = hourly * 160, 30000
        row = dict(성명=name, 사번=f"E{i+1:03d}", 시급=hourly, 근로시간=160, 기본급=base, 연장근로시간=raw,
                   연장근로수당=extra, 소득세=tax, 지급총액=base+extra, 공제총액=tax, 실지급액=base+extra-tax)
        ws.append([row[c] for c in cols])
        truth[name] = (style, ws.max_row, minutes, extra)
    book.save(path)
    book.close()
    return truth, cols


def run(folder, seed, count, night=False, short=False):
    rng = random.Random(seed)
    for i in range(count):
        path = folder / f"duration_{i}.xlsx"
        truth, cols = sample(path, rng, night, short)
        res = extract_file(str(path))
        verify_all(res.records)
        assert not res.errors and len(res.records) == len(truth) == len({r.employee.name for r in res.records})
        for rec in res.records:
            style, row, minutes, extra = truth[rec.employee.name]
            item = next(it for it in rec.items if it.name_std == ("야간근로수당" if night else "연장근로수당"))
            assert item.amount.value == extra and (item.amount.source.row, item.amount.source.col) == (row, cols.index("연장근로수당")+1)
            a = rec.attendance.get("야간시간" if night else "연장시간")
            if style in INVALID:
                ok = rec.status == Status.REVIEW and not a and not item.calc_basis
            else:
                ok = bool(a and a.value == Decimal(minutes)/60 and (a.source.row, a.source.col) == (row, cols.index("연장근로시간")+1)
                          and (rec.status == Status.REVIEW if short else rec.status == Status.CONFIRMED)
                          and bool(item.calc_basis) != short)
            yield style, ok, rec.status == Status.CONFIRMED


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, default=181239)
    p.add_argument("--count", type=int, default=60)
    p.add_argument("--night", action="store_true", help="야간시간과 가산분으로 검사")
    p.add_argument("--short", action="store_true", help="합계는 맞지만 실제 수당이 1원 부족한 대조군")
    args = p.parse_args()
    if args.count < 1:
        p.error("count는 1 이상")
    with tempfile.TemporaryDirectory() as tmp:
        rows = list(run(Path(tmp), args.seed, args.count, args.night, args.short))
    print(f"seed={args.seed}, {args.count}파일, {len(rows)}명", "야간" if args.night else "연장",
          "1원 부족" if args.short else "일치")
    for group in (VALID, INVALID):
        print(group, dict(Counter("통과" if ok else "실패" for tag, ok, _ in rows if tag in group)))
    print("실패 유형", dict(Counter(tag for tag, ok, _ in rows if not ok)))
    print("잘못된 확정", sum(not ok and done for _, ok, done in rows))
    raise SystemExit(int(any(not ok for _, ok, _ in rows)))


if __name__ == "__main__":
    main()
