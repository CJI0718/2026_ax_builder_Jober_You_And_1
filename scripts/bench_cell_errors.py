"""C1~4 가상 원본 한 칸의 금액을 바꾼다. 원문·위치·영향받은 직원·검산 실패를 따로 검사한다."""
from collections import Counter
from pathlib import Path
import argparse
import os
import random
import sys
import tempfile

import openpyxl

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from jober_payroll import pipeline
from jober_payroll.llm import challenge
from jober_payroll.schema import Status
from jober_payroll.stress import _key, _sig

TOTALS = ("gross", "deduction_total", "net")


def signature(r):
    amounts = [getattr(r, key) for key in TOTALS] + [i.amount for i in r.items if i.amount.value]
    return [(a.source.sheet, a.source.cell, a.value) for a in amounts if a]


def check(path, expected, changed, field, delta, truth):
    current = pipeline.process_file(str(path))
    pipeline.finish([current])
    score = challenge.score(current, truth)
    own = 0
    for r in current.records:
        if _key(r) not in expected:
            continue
        target = expected[_key(r)]
        cells = signature(target)
        edited = _key(r) == changed
        if edited:
            at = TOTALS.index(field)
            sheet, cell, amount = cells[at]
            cells[at] = sheet, cell, amount + delta
        if (signature(r) == cells and (edited or _sig(r) == _sig(target))
                and {i for i, c in enumerate(r.checks) if c.ok is False} ==
                ({"net": {2}, "gross": {0, 2}, "deduction_total": {1, 2}}[field] if edited else set())):
            own += 1
    return Counter(files=1, target=len(expected), preserved=own, verified=score["검산통과"],
                   passes=int(own == len(current.records) == len(expected) and score["검산통과"] == len(expected) - 1),
                   wrong=score["틀린확정"], confirmed=sum(r.status == Status.CONFIRMED for r in current.records))


def trials(root, seed, count):
    rng = random.Random(seed)
    truth = challenge.truth()
    for source, desc in challenge.make(str(root))[:4]:
        original = pipeline.process_file(source)
        pipeline.finish([original])
        expected = {_key(r): r for r in original.records}
        assert set(expected) == set(truth) and challenge.score(original, truth)["금액일치"] == len(expected)
        book = openpyxl.load_workbook(source)
        path = root / ("가상_" + desc[:2] + ".xlsx")
        for i in range(count):
            field = TOTALS[i % len(TOTALS)]
            key = rng.choice(list(expected))
            ref = getattr(expected[key], field).source
            cell = book[ref.sheet][ref.cell]
            before = cell.value
            delta = rng.choice([1, -1, 100000, -100000, rng.randint(1, 250000)])
            cell.value = before + delta
            book.save(path)
            cell.value = before
            yield desc[:2], check(path, expected, key, field, delta, truth)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=514522)
    parser.add_argument("--count", type=int, default=15)
    opt = parser.parse_args()
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0")
    stats = {}
    with tempfile.TemporaryDirectory() as tmp:
        for key, row in trials(Path(tmp), opt.seed, opt.count):
            stats.setdefault(key, Counter()).update(row)
    for key, s in stats.items():
        print(key, dict(s))
    return int(not stats or any(s["passes"] != s["files"] or s["wrong"] or s["confirmed"] for s in stats.values()))


if __name__ == "__main__":
    raise SystemExit(main())
