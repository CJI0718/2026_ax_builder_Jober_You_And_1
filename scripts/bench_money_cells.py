"""세 검산만으로 알 수 없는 금액 표기 오류와 읽을 수 있는 표기를 대조한다."""
import argparse
from collections import Counter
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
from jober_payroll import review
from jober_payroll.verify import sums_passed

BAD = ("잘못된 공백", "금액 추가 메모", "미확정 메모", "부호 중복", "0원 중복 부호", "불리언", "겹괄호",
       "날짜 추가", "미지급", "공제계 오류", "원본 오류", "부호 겹침", "음수와 양수")
OK = ("천단위 공백", "전각", "원 기호", "비과세", "쉼표 여백", "통화 접미", "0원", "구분 공백")


def stamp(path, data, where, label, kind):
    wb = load_workbook(path)
    n = data.rows[where][label]
    amount = f"{n:,}"
    styles = {"잘못된 공백": str(n)[:-2] + " " + str(n)[-2:], "금액 추가 메모": f"{amount}원(추가 5만원)",
              "미확정 메모": f"{amount} (미확정)", "부호 중복": "△-2,000", "0원 중복 부호": "△-0",
              "불리언": True, "겹괄호": "△(0)", "날짜 추가": f"{n}(11월분)", "미지급": f"{n}(미지급)",
              "공제계 오류": "산출 중", "원본 오류": "#REF!", "부호 겹침": "(-1000)", "음수와 양수": "△+0",
              "천단위 공백": amount.replace(",", " "), "전각": "".join(chr(ord(s) + 0xfee0) for s in amount) + "원",
              "원 기호": f"₩ {amount}", "비과세": f"{amount}원(비과세)", "쉼표 여백": amount.replace(",", ", "),
              "통화 접미": amount + " KRW", "0원": "0원", "구분 공백": amount.replace(",", "\u202f")}
    wb.active.cell(data.first + where, data.cols[label]).value = styles[kind]
    wb.save(path)
    wb.close()


def run(folder, seed, count):
    rng = random.Random(seed)
    for idx in range(count):
        kind = (BAD + OK)[idx % (len(BAD) + len(OK))]
        data = w.case(rng, rng.choice([0, 1, 2, 3, 4, 5, 12, 13]))
        pos = rng.randrange(len(data.rows))
        label = "공제총액" if kind == "공제계 오류" else "식대"
        if kind in ("부호 중복", "0원 중복 부호", "불리언", "겹괄호", "원본 오류", "부호 겹침", "음수와 양수", "0원"):
            row = data.rows[pos]
            row["지급총액"] -= row[label]
            row["실지급액"] -= row[label]
            row[label] = 0
        for coded in (False, True):
            path, spec = w.workbook(folder, data, idx, coded)
            stamp(path, data, pos, label, kind)
            for mode in (["cascade", "react"] if coded else ["rule"]):
                res = process(path, mode, spec, folder)
                rows = {r.row_source.row: r for r in res.records}
                suspect = rows.get(pos + data.first)
                good = len(rows) == len(res.records) == len(data.rows) and suspect is not None
                bad = bool(kind in BAD and suspect and suspect.status == Status.CONFIRMED)
                if good and kind in BAD:
                    good = (suspect.status == Status.REVIEW and not sums_passed(suspect)
                            and any(review.classify(q).code == "nonnumeric" for q in suspect.questions))
                for r in rows.values():
                    if kind in BAD and r is suspect:
                        continue
                    good = (good and not w.mismatch(r, data) and sums_passed(r)
                            and (mode != "rule" or r.status == Status.CONFIRMED))
                yield mode, kind, Counter(files=1, staff=len(data.rows), ambiguous=int(kind in BAD),
                                         wrong_release=int(bad), failures=int(not good))


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--seed", type=int, default=51263)
    args.add_argument("--count", type=int, default=21)
    options = args.parse_args()
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0")
    failures = Counter()
    stats = {name: Counter() for name in ("rule", "cascade", "react")}
    with tempfile.TemporaryDirectory() as folder:
        for mode, kind, row in run(Path(folder), options.seed, options.count):
            stats[mode].update(row)
            if row["failures"]:
                failures[kind] += 1
    for mode, count in stats.items():
        print(mode, dict(count))
    if failures:
        print("다시 확인", dict(failures))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
