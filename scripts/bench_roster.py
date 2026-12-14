"""가상 직원 명부를 섞어 PC와 모바일의 연락처 연결을 대조한다. 실제 번호와 발송은 쓰지 않는다."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
from pathlib import Path
import random
import re
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "src")]

import openpyxl
import rosterfile
from jober_payroll import delivery

CASES = ("basic", "excel", "english", "parallel", "guardians", "old", "emergency", "office", "backup",
         "wrong_month", "wrong_firm", "invalid", "duplicate", "unknown_birth", "date", "namesakes",
         "id_clash", "first_sheet", "merged", "secondary_only", "row_header", "two_books", "no_header",
         "strike", "group", "group_split", "hidden", "empty_formula", "cross_table", "two_phones")
FIRM, PERIOD = "가상검증상점", "2027-04"


def make(folder, seed, case):
    rng = random.Random(f"{seed}-{case}")
    staff = [("김가상", "1991-02-03", "0010"), ("김가상", "1994-12-15", "0011"),
             ("홍시연", "1984-06-21", "0012"), ("신연습", "2002-07-11", "0013")]
    rng.shuffle(staff)
    dest = [f"010-0000-{i:04}" for i in rng.sample(range(1000, 5000), len(staff))]
    other = [f"010-0000-{i:04}" for i in rng.sample(range(5000, 9000), len(staff))]
    expect = dict(enumerate(dest))
    n, birth, code = map(list, zip(*staff))
    forms = list(dest)
    phone = "휴대전화"
    cols = [("성명", n), ("생년월일", birth), ("사번", code), (phone, forms)]
    xlsx = case in ("excel", "first_sheet", "merged", "two_books", "strike", "group", "group_split",
                     "hidden", "empty_formula") or bool(rng.getrandbits(1))
    if case == "excel":
        forms[:] = [int(forms[0].replace("-", "")), forms[1].replace("-", "."), forms[2].replace("-", " "), forms[3]]
    elif case == "english":
        cols = [("Employee Name", n), ("DOB", birth), ("Employee ID", code), ("Mobile Phone", forms)]
    elif case == "parallel":
        cols += [("보호자 휴대폰", other), ("구 사번", ["9988"] * 4), ("긴급연락처", other)]
    elif case in ("guardians", "old", "emergency", "office", "backup"):
        label = rng.choice({
            "guardians": ("휴대전화(부모)", "휴대폰(모친)", "지인 연락처", "연락처(배우자)"),
            "old": ("휴대전화(변경 전)", "연락처(구)", "전월 휴대폰", "연락처(이전)"),
            "emergency": ("비상 전화", "휴대폰(비상)", "긴급 연락처", "연락처(응급)"),
            "office": ("회사 전화", "연락처(사무실)", "휴대전화(팀장)", "근무지 전화"),
            "backup": ("연락처(예비)", "참고용 휴대폰", "전화번호(추가)", "연락처(보조)"),
        }[case])
        cols[-1] = (label, other)
        expect.clear()
    elif case in ("wrong_month", "wrong_firm"):
        cols.append(("귀속월", ["2027-03"] * 4) if case == "wrong_month" else ("사업장명", ["가상다른상점"] * 4))
        expect.clear()
    elif case == "invalid":
        forms[0] = "010-000-0123"
        forms[1] = "010-0000-3333 안내"
        del expect[0], expect[1]
    elif case == "duplicate":
        forms[0] = forms[1].replace("-", "")
        del expect[0], expect[1]
    elif case == "unknown_birth":
        birth[0] = "1990-02-30"
        birth[1] = "확인 필요"
        del expect[0], expect[1]
    elif case == "date":
        birth[:] = [f"{int(y)}.{int(m)}.{int(d)}" for y, m, d in (value.split("-") for value in birth)]
        cols.pop(2)
    elif case == "namesakes":
        for i, name in enumerate(n):
            if name == "김가상":
                birth[i] = code[i] = ""
                del expect[i]
    elif case == "id_clash":
        code[0] = "9999"
        birth[1] = "1991-01-01"
        del expect[0], expect[1]
    elif case == "secondary_only":
        cols[1:3] = [("자녀 생년월일", birth), ("사번(퇴사자)", code)]
        expect.clear()
    elif case in ("no_header", "merged"):
        cols.pop(2)
    elif case == "two_books":
        expect.clear()
    elif case in ("strike", "hidden", "empty_formula"):
        del expect[0]
    elif case == "two_phones":
        cols.append(("휴대폰번호", other))
        expect.clear()
    rng.shuffle(cols)
    head = [k for k, _ in cols]
    rows = list(zip(*(v for _, v in cols)))
    rng.shuffle(rows)
    data = [head] + rows
    if case == "no_header":
        data = rows
    if case == "row_header":
        data.insert(2, head)
    if case == "merged":
        data.insert(0, ["비상연락처" if k == phone else "" for k in head])
        expect.clear()
    if case == "group":
        data = [["직원", "", "비상 연락처", ""], ["성명", "생년월일", "관계", "휴대폰"]]
        data.extend(zip(n, birth, ["기타"] * 4, other))
        expect.clear()
    if case == "group_split":
        data = [["본인", "", "", "보호자", ""], ["성명", "생년월일", "휴대폰", "관계", "휴대폰"]]
        data.extend(zip(n, birth, forms, ["기타"] * 4, other))
    if case == "cross_table":
        data = [["성명", "생년월일", "휴대폰"], [n[0], birth[0], forms[0]], [],
                ["성명", "생년월일", "휴대폰(보호자)"], [n[1], birth[1], other[1]]]
        expect = {0: forms[0]}
    path = folder / ("가상직원명부.xlsx" if xlsx else "가상직원명부.csv")
    if xlsx:
        book = openpyxl.Workbook()
        ws = book.active
        ws.title = "직원명부"
        if case in ("first_sheet", "two_books"):
            prior = book.create_sheet("전월 명부" if case == "first_sheet" else "명부2", 0)
            prior.append(["이름", "생년월일", "사번", phone])
            for i, person in enumerate(staff):
                prior.append([*person, other[i]])
        for row in data:
            ws.append(row)
        if case in ("strike", "hidden", "empty_formula"):
            row = next(i for i, values in enumerate(data, 1) if values[head.index("사번")] == code[0])
            if case == "strike":
                ws.cell(row, head.index(phone) + 1).font = openpyxl.styles.Font(strike=True)
            elif case == "empty_formula":
                ws.cell(row, head.index("생년월일") + 1).value = "=TODAY()"
            else:
                ws.row_dimensions[row].hidden = True
        if case == "group":
            ws.merge_cells("A1:B1")
            ws.merge_cells("C1:D1")
        elif case == "group_split":
            ws.merge_cells("A1:C1")
            ws.merge_cells("D1:E1")
        book.save(path)
    else:
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows(data)
    return str(path), staff, expect


def compare(path, staff, expect, mode):
    if mode == "mobile":
        roster, _ = rosterfile.read(path, workplace=FIRM, period=PERIOD)
    else:
        try:
            roster = delivery.read_roster(path, workplace=FIRM, period=PERIOD)
        except ValueError:
            roster = []
    got = delivery.matched_rows(staff, roster)
    wrong = sum(re.sub(r"[\s-]", "", r["phone"]) != expect.get(i, "").replace("-", "") for i, r in got.items())
    missed = len(expect.keys() - got.keys())
    return len(got), wrong, missed


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seed", type=int, default=462056)
    ap.add_argument("--rounds", type=int, default=8)
    args = ap.parse_args()
    results = Counter()
    failures = Counter()
    with TemporaryDirectory() as tmp:
        for seed in range(args.seed, args.seed + args.rounds):
            for case in CASES:
                path, staff, expected = make(Path(tmp), seed, case)
                for mode in ("mobile", "pc"):
                    got, wrong, missed = compare(path, staff, expected, mode)
                    results[mode, "staff"] += len(staff)
                    results[mode, "target"] += len(expected)
                    results[mode, "linked"] += got
                    results[mode, "wrong"] += wrong
                    results[mode, "missed"] += missed
                    if wrong:
                        failures[mode, case, "wrong"] += wrong
                    if missed:
                        failures[mode, case, "missed"] += missed
    print(len(CASES) * args.rounds, "files", "seed", args.seed)
    for mode in ("mobile", "pc"):
        print(mode, {k: v for (m, k), v in results.items() if m == mode})
    for key, n in sorted(failures.items()):
        print(*key, n)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
