"""합성 엑셀 → 모바일의 원본 미리보기. 추출 정확도와 별개로 직원 범위·원문·변경 표시를 점검한다."""
from __future__ import annotations

import argparse
from collections import Counter
import os
from pathlib import Path
import random
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def examples(folder, rng, index):
    from jober_payroll import workbook_trials as book, column_trials, paired_trials, numbered_trials
    data = book.case(rng, index)
    path, _ = book.workbook(folder, data, index, False)
    yield "가로표", path, data
    path = folder / f"전치_{index}.xlsx"
    column_trials.workbook(path, data, column_trials.SIDES[index % 3], "없음", rng.randint(2, 5))
    yield "전치형", path, data
    for name, module in (("병기형", paired_trials), ("번호형", numbered_trials)):
        path = folder / f"{name}_{index}.xlsx"
        data = module.make(path, rng, index, module.CASES[index % len(module.CASES)])[0]
        yield name, path, data


def verify(run, mobile, path, data):
    from jober_payroll import pipeline
    from jober_payroll.grid import source_grids
    result = pipeline.process_file(str(path))
    pipeline.finish([result])
    grid = source_grids(str(path))[0]
    run.STATE["paths"]["probe"] = str(path)
    run.STATE["results"]["probe"] = result
    names = {p["성명"] for p in data.rows}
    stats = Counter(target=len(data.rows), read=len(result.records))
    for rec in result.records:
        sl = mobile.row_slice(rec, "probe", [rec.net.source])
        if not sl:
            stats["missing"] += 1
            continue
        if "entries" in sl:
            shown = {x["value"] for x in sl["entries"]}
            changed = [x["value"] for x in sl["entries"] if x["changed"]]
        else:
            shown = {v for r in sl["rows"] for v in r["cells"]} | set(sl["head"])
            changed = [v for r in sl["rows"] for v, m in zip(r["cells"], r["mark"]) if m]
        def raw(ref):
            return run.RV._fmt(grid.get(ref.row, ref.col))
        stats["neighbor"] += bool((names - {rec.employee.name}) & shown)
        stats["own"] += rec.employee.name in shown
        stats["marked"] += changed == [raw(rec.net.source)]
        refs = [a.source for a in (rec.gross, rec.deduction_total, rec.net)] + [i.amount.source for i in rec.items]
        stats["payroll"] += all(raw(ref) in shown for ref in refs if ref.row and ref.col)
        birth = next((p.get("생년월일") for p in data.rows if p["성명"] == rec.employee.name), None)
        stats["birth"] += bool(birth and birth.isoformat() in shown)
    return stats


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=15)
    parser.add_argument("--seed", type=int, default=968854)
    opt = parser.parse_args()
    rng = random.Random(opt.seed)
    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(JOBER_OUTPUT_DIR=tmp, JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0")
        sys.path[:0] = [str(ROOT / "app"), str(ROOT / "src")]
        import run
        import mobile
        results = {}
        for i in range(opt.count):
            for family, path, data in examples(Path(tmp), rng, i):
                results.setdefault(family, Counter()).update(verify(run, mobile, path, data))
        ok = bool(results)
        for family, s in results.items():
            print(family, dict(s))
            ok &= (s["target"] == s["read"] == s["own"] == s["marked"] == s["payroll"]
                   and not (s["missing"] or s["neighbor"] or s["birth"]))
        return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
