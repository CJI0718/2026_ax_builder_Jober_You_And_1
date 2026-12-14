"""직원과 열 위치를 섞은 급여·근태 시트의 연결을 원본 셀까지 대조한다."""
from __future__ import annotations

import argparse
import datetime as dt
import random
import sys
import tempfile
from collections import Counter
from pathlib import Path

from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jober_payroll.extract import extract_file
from jober_payroll.random_ledgers import NAMES
from jober_payroll.verify import verify_all

LINK = ("월", "날짜셀", "연월", "월만")
SKIP = ("사번충돌", "생일충돌", "숨긴행", "중복행", "작년", "잘못된월")
KEYS = ("근로시간", "근무일수")


def make(rng, month):
    book = Workbook()
    pay = book.active
    pay.title = "급여"
    aux = book.create_sheet("근태")
    pay.append([f"가상상점 급여대장 (귀속 2026-{month:02d}, 지급일 2026-{month+1:02d}-05)"])
    pcols = ["성명", "사번", "생년월일", "기본급", "소득세", "지급총액", "공제총액", "실지급액"]
    acols = ["성명", "사번", "생년월일", "월", *KEYS]
    for s, cols in ((pay, pcols), (aux, acols)):
        rng.shuffle(cols)
        s.append(cols)
    people = rng.sample(NAMES, len(LINK + SKIP))
    data, truth = [], {}
    for i, (name, tag) in enumerate(zip(people, LINK + SKIP)):
        base = rng.randrange(2_000_000, 5_000_000, 100)
        tax = rng.randrange(35_000, 200_000, 10)
        emp = dict(성명=name, 사번=f"E{i+1:03}", 생년월일=dt.date(1989 + i, 5, i + 1))
        row = dict(emp, 기본급=base, 지급총액=base, 소득세=tax, 공제총액=tax, 실지급액=base-tax)
        pay.append([row[k] for k in pcols])
        period = {"날짜셀": dt.date(2026, month, 1), "연월": f"2026-{month:02d}", "작년": f"2025년 {month}월",
                  "월만": month, "잘못된월": "미정"}.get(tag, f"{month}월")
        att = dict(emp, 월=period, 근로시간=rng.randint(110, 200), 근무일수=rng.randint(18, 25))
        if tag == "사번충돌":
            att["사번"] = "E999"
        if tag == "생일충돌":
            att["생년월일"] = "2000-01-02"
        if tag == "월만":
            del att["생년월일"], att["사번"]
        data.append((tag, att))
        if tag == "중복행":
            data.append((tag, dict(att, 근로시간=85)))
    rng.shuffle(data)
    for tag, row in data:
        aux.append([row.get(k) for k in acols])
        if tag == "숨긴행":
            aux.row_dimensions[aux.max_row].hidden = True
        truth[row["성명"]] = (tag, {k: (row[k], "근태", aux.max_row, acols.index(k)+1) for k in KEYS} if tag in LINK else {})
    return book, truth


def run(folder, seed, count):
    rng = random.Random(seed)
    for i in range(count):
        book, truth = make(rng, rng.randint(1, 11))
        path = folder / f"trial_{i}.xlsx"
        book.save(path)
        book.close()
        res = extract_file(str(path))
        verify_all(res.records)
        assert len(res.records) == len(truth) == len({r.employee.name for r in res.records}) and not res.errors
        for rec in res.records:
            tag, expected = truth[rec.employee.name]
            real = {k: (v.value, v.source.sheet, v.source.row, v.source.col) for k, v in rec.attendance.items()}
            yield tag, ("정상" if expected == real else "잘못 연결" if real else "빠짐"), rec.status.value


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, default=58613)
    p.add_argument("--count", type=int, default=60)
    args = p.parse_args()
    if args.count < 1:
        p.error("count는 1 이상")
    with tempfile.TemporaryDirectory() as tmp:
        rows = list(run(Path(tmp), args.seed, args.count))
    print(f"seed={args.seed}, {args.count}파일, {len(rows)}명")
    for group in (LINK, SKIP):
        print(group, dict(Counter(status for tag, status, _ in rows if tag in group)))
    print("실패 유형", dict(Counter(tag for tag, status, _ in rows if status != "정상")))
    print("잘못 연결된 확정", sum(status == "잘못 연결" and result == "확정" for _, status, result in rows))
    raise SystemExit(int(any(status != "정상" for _, status, _ in rows)))


if __name__ == "__main__":
    main()
