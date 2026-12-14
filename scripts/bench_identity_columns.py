"""직원과 다른 사람의 식별 정보, 구사번, 한 행 안의 충돌. AI 응답은 다른 쪽 열을 가리킨다."""
import argparse
from collections import Counter, defaultdict
import os
from pathlib import Path
import random
import tempfile

from openpyxl import load_workbook

if __package__:
    from .bench_formula_links import process
else:
    from bench_formula_links import process
from jober_payroll import workbook_trials as w
from jober_payroll.schema import Status


# 참조 열은 분리, 같은 내용을 쓴 열은 허용, 양쪽이 다르면 해당 직원만 보류.
CASES = (
    ("생년월일", "생년월일(부양가족)", "참조"),
    ("사번", "사번(구)", "참조"),
    ("생년월일", "자녀 생년월일", "참조"),
    ("사번", "사원번호(담당자)", "참조"),
    ("생년월일", "DOB", "충돌"),
    ("사번", "사원코드", "충돌"),
    ("생년월일", "생년월일", "충돌"),
    ("사번", "사번", "충돌"),
    ("생년월일", "DOB", "중복"),
    ("사번", "사원번호", "중복"),
    ("생년월일", "생년월일(본인)", "중복"),
    ("사번", "사번(현재)", "중복"),
)


def stamp(path, spec, data, case, order, different):
    field, label, kind = case
    wb = load_workbook(path)
    ws = wb.active
    spare = sorted(set(range(1, 15)) - set(data.cols.values()))
    emp_col = spare[0]
    other_col = spare[-1]
    birth_col = data.cols["생년월일"]
    header = data.first - 1
    present = next(f for f in spec["fields"] if f["std"] == "생년월일")
    present["label"] = "생년월일"
    ws.cell(header, birth_col).value = "생년월일"
    ws.cell(header, emp_col).value = "사번"
    spec["fields"].append(dict(dr=0, c=emp_col, label="사번", role="id", std="사번"))
    target = next(f for f in spec["fields"] if f["std"] == field)
    correct = target["c"]
    true_col, false_col = sorted([correct, other_col], reverse=order)
    target["c"] = false_col
    ws.cell(header, true_col).value = field
    ws.cell(header, false_col).value = label
    for pos, rec in enumerate(data.rows):
        row = data.first + pos
        emp = f"HQ{pos:05d}"
        ws.cell(row, emp_col).value = emp
        current = rec["생년월일"] if field == "생년월일" else emp
        other = current.strftime("%Y.%m.%d") if field == "생년월일" else emp
        if kind == "참조" or (kind == "충돌" and pos == different):
            other = f"2016-02-{pos+1:02d}" if field == "생년월일" else f"OLD{pos:05d}"
        ws.cell(row, true_col).value = current
        ws.cell(row, false_col).value = other
    refs = [ws.cell(data.first + different, c).coordinate for c in (true_col, false_col)]
    wb.save(path)
    wb.close()
    return refs


def run(folder, seed, count):
    rng = random.Random(seed)
    for i in range(count):
        case = CASES[i % len(CASES)]
        field, _, kind = case
        data = w.case(rng, rng.randrange(150))
        target = rng.randrange(len(data.rows))
        order = bool(i // len(CASES) % 2)
        for coded in (False, True):
            path, spec = w.workbook(folder, data, i, coded)
            refs = stamp(path, spec, data, case, order, target)
            for mode in (["cascade", "react"] if coded else ["rule"]):
                res = process(path, mode, spec, folder)
                records = {r.row_source.row: r for r in res.records}
                counts = Counter(files=1, people=len(data.rows))
                if len(records) != len(res.records):
                    counts["duplicate"] += 1
                for j in range(len(data.rows)):
                    r = records.get(data.first + j)
                    ambiguous = kind == "충돌" and j == target
                    ok = False
                    counts["conflicts" if ambiguous else "normal"] += 1
                    if r:
                        errors = w.mismatch(r, data)
                        correct_id = r.employee.emp_no == f"HQ{j:05d}"
                        if ambiguous:
                            if field == "생년월일" and r.employee.birth is None and "생일" in errors:
                                errors.remove("생일")
                            question = any("직원 식별 정보가" in q and all(c in q for c in refs) for q in r.questions)
                            empty = r.employee.birth is None if field == "생년월일" else r.employee.emp_no is None
                            ok = (not errors and question and empty and r.status == Status.REVIEW
                                  and (correct_id or field == "사번"))
                        else:
                            ok = (not errors and correct_id and not any("직원 식별 정보가" in q for q in r.questions)
                                  and (coded or r.status == Status.CONFIRMED))
                        counts["unsafe"] += int(not ok and r.status == Status.CONFIRMED)
                    if not ok:
                        counts["failure"] += 1
                yield i, case, mode, counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=721038)
    parser.add_argument("--count", type=int, default=24)
    args = parser.parse_args()
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0")
    summary = defaultdict(Counter)
    with tempfile.TemporaryDirectory() as tmp:
        for index, scenario, name, counts in run(Path(tmp), args.seed, args.count):
            summary[name].update(counts)
            if counts["failure"]:
                print(index, scenario, name, counts["failure"], counts["unsafe"])
    for name, total in summary.items():
        print(name, dict(total))
    raise SystemExit(int(any(s["failure"] or s["duplicate"] for s in summary.values())))
