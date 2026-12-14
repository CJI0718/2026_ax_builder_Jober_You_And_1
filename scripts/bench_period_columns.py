"""같은 행에 당월 금액과 수학적으로도 맞는 전월·누계 금액이 있을 때 원본 좌표를 대조한다."""
from __future__ import annotations

import argparse
from collections import Counter
import random
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from openpyxl import load_workbook

from jober_payroll.workbook_trials import case, workbook, measure, _value

STYLES = ("전월", "지난달", "누계", "참고", "연간누계", "차액", "당월표기", "전월먼저",
          "그룹", "역순그룹", "열하나", "전월만", "그룹전월만", "소급")
ONLY = ("전월만", "그룹전월만")


def make(folder, seed, index, style, coded):
    rng = random.Random(f"{seed}.{style}")
    data = case(rng, index)
    path, spec = workbook(folder, data, index, coded=False)
    book = load_workbook(path)
    ws = book.active
    head = data.first - 1
    spec["fields"] = sorted(spec["fields"], key=lambda f: f["c"])
    # 두 집합을 서로 다른 열에 배치한다. 각 집합 안에서는 항목 순서도 바꾼다.
    keys = [k for k in data.cols if k not in ("성명", "생년월일")]
    other = rng.sample(keys, len(keys))
    left = style in ("전월먼저", "역순그룹")
    cols = {k: (10 if left else 3) + i for i, k in enumerate(keys)}
    ref = {k: (3 if left else 10) + i for i, k in enumerate(other)}
    if style == "열하나":
        ref = {rng.choice(keys): 10}
    if style in ONLY:
        cols = {}
    if style == "소급":
        ref = {}
    if "그룹" in style:
        for group, label in [(cols, "당월 지급분"), (ref, "전월 참고")]:
            if group:
                first = min(group.values())
                ws.cell(head - 1, first, label)
                ws.merge_cells(start_row=head - 1, end_row=head - 1, start_column=first, end_column=first + 6)
    for r in range(head, head + len(data.rows) + 1):
        for c in list(data.cols.values()):
            ws.cell(r, c).value = None
            ws.cell(r, c).number_format = "General"
    original = {v: k for k, v in data.cols.items()}
    common = {"성명": 1, "생년월일": 2}
    data.cols = {**common, **cols}
    for field in spec["fields"]:
        k = original[field["c"]]
        key = k if k in common or not coded else f"P{keys.index(k)+21}"
        if k in common:
            c = common[k]
        else:
            c = ref.get(k) or cols[k]  # AI 각본은 있으면 항상 직전월·참고 쪽을 선택
        field.update(c=c, label=key)
        target = data.cols.get(k)
        if target:
            label = key
            if k not in common and style == "당월표기":
                label += "(당월)"
            if style == "소급" and k == "식대":
                label += "(전월 소급분)"
            ws.cell(head, target, label)
            for r, row in enumerate(data.rows, data.first):
                ws.cell(r, target, _value(k, row[k], data.style))
        if k in ref:
            hint = {"지난달": "지난달 ", "누계": "연누계 ", "참고": "참고용 "}.get(style)
            tail = {"연간누계": "연간 누계", "차액": "전월 대비 증감"}.get(style, "전월")
            label = key if "그룹" in style else hint + key if hint else key + f"({tail})"
            ws.cell(head, ref[k], label)
            for r, row in enumerate(data.rows, data.first):
                ws.cell(r, ref[k], _value(k, 2 * row[k], data.style))
    book.save(path)
    book.close()
    return path, data, spec


def run(folder, seed, rounds):
    for offset in range(rounds):
        for i, style in enumerate(STYLES):
            index = offset * len(STYLES) + i
            for coded, modes in [(False, ("rule",)), (True, ("cascade", "react"))]:
                path, data, spec = make(folder, seed + offset, index, style, coded)
                for mode in modes:
                    result = measure(folder, data, path, spec, mode, "정상")
                    yield style, mode, result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seed", type=int, default=832408)
    ap.add_argument("--rounds", type=int, default=1)
    args = ap.parse_args()
    totals, issues = Counter(), Counter()
    with TemporaryDirectory() as tmp:
        for style, mode, result in run(Path(tmp), args.seed, args.rounds):
            if style in ONLY:
                totals[mode, "control"] += result["target"]
                wrong = missed = result["confirmed"]
            else:
                for k in ("target", "exact", "read"):
                    totals[mode, k] += result[k]
                wrong = result["wrong_confirmed"]
                missed = result["target"] - result["exact"]
            totals[mode, "wrong"] += wrong
            if wrong or missed or result["exceptions"]:
                issues[mode, style] += 1
                if issues[mode, style] == 1:
                    print(mode, style, missed, "wrong", wrong, result["source"], result["errors"], result["exceptions"])
    for mode in ("rule", "cascade", "react"):
        print(mode, {k: v for (m, k), v in totals.items() if m == mode})
    if issues:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
