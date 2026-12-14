"""금액·검산이 똑같은 엑셀에서 수식이 어느 직원의 칸을 참조하는지 검사한다."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import ExitStack
from importlib import import_module
import os
from pathlib import Path
import random
import sys
import tempfile
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from openpyxl.utils import get_column_letter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from jober_payroll import pipeline, workbook_trials as w
from jober_payroll.llm import config
from jober_payroll.random_ledgers import _script
from jober_payroll.schema import Status
from jober_payroll.verify import sums_passed

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
SCENARIOS = ("직접", "고정", "시트명", "범위", "덧셈", "합계", "반올림", "본인 합계", "본인 실지급", "메모", "상수")
CROSS = set(SCENARIOS[:7])


def inject(path, expressions):
    """직접 생성한 테스트 파일의 숫자는 그대로 두고 계산식만 지정한다. 앱은 수식을 실행하지 않는다."""
    sheet = "xl/worksheets/sheet1.xml"
    with ZipFile(path) as src:
        entries = [(entry, src.read(entry)) for entry in src.infolist()]
    with ZipFile(path, "w") as out:
        for entry, raw in entries:
            if entry.filename == sheet:
                root = ET.fromstring(raw)
                for addr, expr in expressions.items():
                    cell = root.find(f".//{NS}c[@r='{addr}']")
                    assert cell is not None and cell.find(NS + "v") is not None
                    formula = ET.Element(NS + "f")
                    formula.text = expr
                    cell.insert(0, formula)
                raw = ET.tostring(root, encoding="utf-8")
            out.writestr(entry, raw)


def sample(folder, rng, index, scenario):
    # 각 금액이 xlsx 숫자인 서식. 수식 역할 이외에는 모든 항목과 합계가 동일하다.
    data = w.case(rng, rng.choice([0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 12, 13]))
    i, j = rng.sample(range(len(data.rows)), 2)
    for key, n in data.rows[j].items():
        if key not in ("성명", "생년월일"):
            data.rows[i][key] = n
    field = rng.choice(["식대", "기본급", "소득세", "지방소득세"])
    own, other = data.first + i, data.first + j

    def at(k, row=own):
        return get_column_letter(data.cols[k]) + str(row)

    ref = at(field, other)
    address = at(field)
    gross = at("지급총액")
    if scenario == "직접":
        formula = ref
    elif scenario == "고정":
        formula = "$" + get_column_letter(data.cols[field]) + "$" + str(other)
    elif scenario == "시트명":
        formula = f"'{data.sheet}'!{ref}"
    elif scenario == "범위":
        formula = f"SUM({ref}:{ref})"
    elif scenario == "덧셈":
        formula = f"({ref} + 0) * 1"
    elif scenario == "합계":
        address = gross
        ref = at("기본급", other)
        formula = f"SUM({ref},{at('식대')})"
    elif scenario == "반올림":
        formula = f"ROUND({ref},4)"
    elif scenario == "본인 합계":
        address = gross
        formula = f"SUM({at('기본급')},{at('식대')})"
    elif scenario == "본인 실지급":
        address = at("실지급액")
        formula = f"{gross}-{at('공제총액')}"
    else:
        n = w._value(field, data.rows[i][field], data.style)
        formula = f'{n}+N("{ref}")' if scenario == "메모" else str(n)
    return data, own, address, ref, formula


def process(path, mode, spec, folder):
    """실제 process_file 경로에서 배치 결정만 오프라인 각본으로 대체한다."""
    assist = import_module("jober_payroll.llm.assist")
    real = assist.assist
    used = []

    def offline(filename, res):
        used.append(real(filename, res, transport=_script(spec, "정상"), cfg=config.Config(mode=mode, cache=False),
                         log_dir=str(folder / mode)))

    with ExitStack() as stack:
        stack.enter_context(patch.object(config, "transport", side_effect=AssertionError("오프라인 전용 시험")))
        stack.enter_context(patch.object(assist, "LOG_DIR", str(folder / "logs")))
        stack.enter_context(patch.object(assist, "CACHE_DIR", str(folder / "cache")))
        stack.enter_context(patch.object(config, "enabled", return_value=mode != "rule"))
        stack.enter_context(patch.object(assist, "assist", offline))
        result = pipeline.process_file(str(path))
        pipeline.finish([result])
        if mode != "rule" and not used:
            raise AssertionError(f"{mode} 응답을 적용하지 못함")
        return result


def run(folder, seed, count):
    rng = random.Random(seed)
    for idx in range(count):
        scenario = SCENARIOS[idx % len(SCENARIOS)]
        data, own, addr, ref, formula = sample(folder, rng, idx, scenario)
        for coded in [False, True]:
            path, spec = w.workbook(folder, data, idx, coded)
            inject(path, {addr: formula})
            for mode in (["cascade", "react"] if coded else ["rule"]):
                res = process(path, mode, spec, folder)
                rows = {r.row_source.row: r for r in res.records}
                ok = (len(res.records) == len(rows) == len(data.rows) and own in rows
                      and all(not w.mismatch(r, data) and sums_passed(r) for r in res.records))
                warnings = {k for k, r in rows.items() if any("다른 직원의 금액 칸" in q for q in r.questions)}
                conflict = scenario in CROSS
                warned = ({own} if conflict else set()) == warnings
                ok = ok and warned
                bad = conflict and own in rows and rows[own].status == Status.CONFIRMED
                if conflict and own in rows:
                    ok = ok and any(addr in q and ref in q for q in rows[own].questions)
                if mode == "rule":
                    ok = ok and all((r.status == Status.CONFIRMED) == (k != own or not conflict)
                                    for k, r in rows.items())
                yield mode, dict(files=1, rows=len(rows), conflict=int(conflict), held_warning=len(warnings),
                                 wrong_release=int(bad), failures=int(not ok or bad)), (idx, scenario, addr, ref)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=311287)
    parser.add_argument("--count", type=int, default=22)
    args = parser.parse_args()
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0")
    stats = {name: Counter() for name in ("rule", "cascade", "react")}
    with tempfile.TemporaryDirectory() as temp:
        for mode, result, detail in run(Path(temp), args.seed, args.count):
            stats[mode].update(result)
            if result["failures"] and stats[mode]["failures"] <= 2:
                print(args.seed, mode, detail, result, flush=True)
    for name, counts in stats.items():
        print(name, dict(counts))
    if any(s["failures"] for s in stats.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
