"""직원 한 명당 한 열인 엑셀을 만든다. 항목 위치, 원본 좌표, 빠진 직원, 잘못된 확정을 확인한다."""
from __future__ import annotations

import argparse
from collections import Counter
import os
from pathlib import Path
import random
import tempfile

from openpyxl import Workbook
from openpyxl.utils import get_column_letter

from . import pipeline, review
from .schema import Status
from .workbook_trials import case, UNITS, _value

SIDES = ("왼쪽", "오른쪽", "가운데")
TRAPS = ("없음", "숨긴 직원", "실지급 불일치", "직전월 참고", "임시본", "정상 합계", "합계 오류", "성명 없음")


def workbook(path, data, side, trap, offset):
    book = Workbook()
    ws = book.active
    ws.title = data.sheet
    ws["A1"] = f"가상카페 급여대장 (귀속 {data.period}, 지급일 {data.pay_date})"
    if data.style in UNITS:
        ws["A2"] = UNITS[data.style][1]
    n = len(data.rows)
    label = {"왼쪽": 0, "가운데": n // 2, "오른쪽": n}[side] + offset
    staff = [c for c in range(offset, offset + n + 1) if c != label]
    field_rows = {k: r + data.first for k, r in data.cols.items()}
    expected = dict(zip(staff, data.rows))
    for k, r in field_rows.items():
        ws.cell(r, label, "항목" if k == "성명" and offset % 2 else k)
        for c, person in expected.items():
            v = person[k]
            if trap == "실지급 불일치" and c == staff[0] and k == "실지급액":
                v -= 1
            ws.cell(r, c, _value(k, v, data.style))
        if trap == "직전월 참고" and k != "생년월일":
            ws.cell(r, 1, "전월분" if k == "성명" else _value(k, data.rows[-1][k], data.style))
        if trap in ("정상 합계", "합계 오류") and k != "생년월일":
            total_col = 1 if offset % 2 else n + offset + 1
            if k == "성명":
                ws.cell(r, total_col, "총계")
            else:
                total = sum(p[k] for p in data.rows) + int(trap == "합계 오류" and k == "실지급액")
                ws.cell(r, total_col, _value(k, total, data.style))
    if trap == "성명 없음":
        ws.cell(field_rows["성명"], staff[0]).value = None
        del expected[staff[0]]
    if trap == "숨긴 직원":
        ws.column_dimensions[get_column_letter(staff[0])].hidden = True
    if trap == "임시본":
        ws.cell(max(field_rows.values()) + 2, 1, "※ 담당자 확인 전 임시 금액")
    book.save(path)
    book.close()
    return expected, field_rows, label


def check(path, data, side, trap, offset):
    target, fields, label = workbook(path, data, side, trap, offset)
    res = pipeline.process_file(str(path))
    pipeline.finish([res])
    counts = Counter(r.row_source.col for r in res.records)
    result = Counter(target=len(target), read=len(res.records), errors=len(res.errors))
    for rec in res.records:
        col = rec.row_source.col
        person = target.get(col)
        ok = bool(person and counts[col] == 1 and rec.row_source.row == fields["성명"]
                  and rec.employee.name == person["성명"] and rec.employee.birth == person["생년월일"].isoformat()
                  and rec.workplace == "가상카페" and rec.period == data.period and rec.pay_date == data.pay_date
                  and len(rec.items) == 4)
        amounts = {i.name_std: i.amount for i in rec.items}
        amounts.update({"지급총액": rec.gross, "공제총액": rec.deduction_total, "실지급액": rec.net})
        for k, row in fields.items():
            if not ok or k in ("성명", "생년월일"):
                continue
            a = amounts.get(k)
            delta = int(trap == "실지급 불일치" and col == min(target) and k == "실지급액")
            ok = bool(a and a.value == person[k] - delta and a.source and
                      (a.source.sheet, a.source.row, a.source.col) == (data.sheet, row, col))
        must_hold = trap in ("임시본", "합계 오류", "성명 없음") or (
            trap in ("숨긴 직원", "실지급 불일치") and col == min(target))
        result["exact"] += int(ok)
        result["unexpected"] += int(not ok)
        result["wrong_confirmed"] += int((not ok or must_hold) and rec.status == Status.CONFIRMED)
        result["confirmed"] += int(rec.status == Status.CONFIRMED)
        if ok:
            view = review.original_window(str(path), rec, res.tables)
            shown = set(view["cols"]) if view else set()
            result["matched_view"] += int(shown == {get_column_letter(label), get_column_letter(col)})
    return result


def iter_trials(folder, seed, count, traps):
    rng = random.Random(seed)
    for i in range(count):
        data = case(rng, i)
        offset = rng.randint(2, 5)
        for side in SIDES:
            for trap in traps:
                path = folder / f"급여_{i}.xlsx"
                yield dict(mode="rule", file=path.name, side=side, scenario=trap,
                           **check(path, data, side, trap, offset))


def run(seed, count, traps):
    with tempfile.TemporaryDirectory(prefix="jober-columns-") as d:
        results = {(side, trap): Counter() for side in SIDES for trap in traps}
        for row in iter_trials(Path(d), seed, count, traps):
            results[row["side"], row["scenario"]].update({k: v for k, v in row.items() if isinstance(v, int)})
        return results


def main():
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=966214)
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--all", action="store_true", help="숨김, 1원 차이, 참고 열, 임시본, 총계, 이름 누락도 확인")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("count는 양수여야 합니다.")
    totals = run(args.seed, args.count, TRAPS if args.all else TRAPS[:1])
    for (side, trap), r in totals.items():
        print(side, trap, "정답", r["exact"], "/", r["target"], "대조 창", r["matched_view"],
              "추가·오독", r["unexpected"], "확정", r["confirmed"], "잘못 확정", r["wrong_confirmed"], "오류", r["errors"])


if __name__ == "__main__":
    main()
