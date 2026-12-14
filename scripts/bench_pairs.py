"""같이 도착한 가상 급여대장 두 개를 실제 파일로 읽어 대조한다. 외부 메일·모델 접근 없음."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import replace
import datetime as dt
import json
import os
from pathlib import Path
import random
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "app")]

from jober_payroll import pipeline, review
from jober_payroll.workbook_trials import case, workbook


def variants(data, rng):
    rows = data.rows
    # 대조본은 열 위치와 직원 순서를 바꿔 원본과 좌표가 달라도 비교해야 한다.
    positions = list(data.cols.values())
    rng.shuffle(positions)
    other = replace(data, cols=dict(zip(data.cols, positions)), rows=rows[::-1])
    yield "순서만", other
    a, b = rows[:2]
    swapped = [{k: x[k] if k in ("성명", "생년월일") else y[k] for k in a} for x, y in [(a, b), (b, a)]]
    yield "직원 간 전액 교환", replace(other, rows=(swapped + rows[2:])[::-1])
    yield "지급 항목 간 이동", replace(other, rows=rows[1:][::-1] + [
        dict(a, 기본급=a["기본급"] - 5000, 식대=a["식대"] + 5000)])
    yield "공제 항목 간 이동", replace(other, rows=rows[1:][::-1] + [
        dict(a, 소득세=a["소득세"] - 500, 지방소득세=a["지방소득세"] + 500)])
    yield "귀속월", replace(other, period="2026-02" if data.period != "2026-02" else "2026-03")
    yield "지급일", replace(other, pay_date=(dt.date.fromisoformat(data.pay_date) + dt.timedelta(days=1)).isoformat())
    yield "생년월일", replace(other, rows=rows[1:][::-1] + [dict(a, 생년월일=dt.date(1989, 11, 15))])
    yield "한 명 누락", replace(other, rows=rows[:-1])


def run(folder, seed, count):
    import mobile
    rng = random.Random(seed)
    for i in range(count):
        data = case(rng, i)
        path, _ = workbook(folder, data, 0, False)
        main = pipeline.process_file(str(path))
        assert len(main.records) == len(data.rows)
        for j, (name, other) in enumerate(variants(data, rng), 1):
            path, _ = workbook(folder, other, j, False)
            alt = pipeline.process_file(str(path))
            assert len(alt.records) == len(other.rows)
            # PC의 출력본 정리 추천은 PDF로 읽힌 레코드에만 작동한다.
            # 전처리는 양쪽 모두 실제 XLSX를 읽고, 출력본 역할만 지정한다. PDF 판독 시험은 별도다.
            pc = bool(review.same_ledger({"main": main, "other": replace(alt, kind="pdf")}))
            phone = mobile._cross_check(main.records, str(path))
            yield dict(n=i, style=data.style, change=name, workers=len(data.rows), expected=name == "순서만",
                       desktop=pc, mobile=phone["same"], detail=phone["detail"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=121530)
    parser.add_argument("--count", type=int, default=30)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if args.count < 1:
        parser.error("파일 수는 1개 이상이어야 합니다.")
    os.environ.update(JOBER_LLM="0", JOBER_MAIL_POLL_MIN="0")
    with tempfile.TemporaryDirectory() as tmp:
        os.environ["JOBER_OUTPUT_DIR"] = tmp
        rows = list(run(Path(tmp), args.seed, args.count))
    stats = defaultdict(Counter)
    for row in rows:
        totals = stats[row["change"]]
        totals["파일쌍"] += 1
        for key in ("desktop", "mobile"):
            totals[key + " 정답"] += row[key] == row["expected"]
            totals[key + " 오일치"] += row[key] is True and not row["expected"]
    for label, result in stats.items():
        print(label, dict(result))
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(dict(seed=args.seed, count=args.count, rows=rows),
                                          ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
