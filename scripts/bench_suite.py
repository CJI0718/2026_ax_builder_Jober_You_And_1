"""가상 대장 시험을 인터넷 연결 없이 반복하고, 실패 조건과 시드를 JSON Lines로 기록한다."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from contextlib import nullcontext
from itertools import islice
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
FAMILIES = ("csv", "book", "header", "sheet", "agent", "column", "context", "row", "paired", "numbered",
            "bilingual", "leave", "period")


def trials(family, folder, seed, count):
    from jober_payroll import (random_ledgers, workbook_trials, header_trials, sheet_trials, agent_trials,
                               column_trials, context_trials, row_trials, paired_trials, numbered_trials, bilingual_trials,
                               leave_trials)
    if family == "agent":
        # 한 반복에서 14개 장애와 2개 중단 조건을 두 경로로 모두 실행한다.
        size = len(agent_trials.FAULTS) + len(agent_trials.CONTROLS)
        return agent_trials.run(folder, seed, math.ceil(count / size))
    if family == "column":
        return column_trials.iter_trials(folder, seed, count, column_trials.TRAPS)
    if family == "period":
        import bench_period_columns as periods
        tests = periods.run(folder, seed, math.ceil(count / len(periods.STYLES)))
        return (dict(row, scenario=style, reference_only=style in periods.ONLY)
                for style, _, row in islice(tests, count * 3))
    module = {"csv": random_ledgers, "book": workbook_trials, "header": header_trials,
              "sheet": sheet_trials, "context": context_trials, "row": row_trials,
              "paired": paired_trials, "numbered": numbered_trials, "bilingual": bilingual_trials,
              "leave": leave_trials}[family]
    return module.run(folder, seed, count)


def category(family, row):
    from jober_payroll import context_trials, agent_trials, row_trials, bilingual_trials
    scenario = row.get("scenario")
    if ((family == "context" and scenario in context_trials.CONFLICT)
            or (family == "bilingual" and scenario in bilingual_trials.CONFLICT)
            or (family == "row" and scenario in row_trials.REVIEW)):
        return "conflict"
    if family == "header" and scenario == "코드만":
        return "unlabelled"
    if family == "sheet" and scenario == "다른 코드":
        return "unmapped"
    if family == "agent" and row["fault"] in agent_trials.CONTROLS:
        return "abstain"
    if family == "period" and row.get("reference_only"):
        return "reference_only"
    return "normal"


def failure(family, row, kind):
    """정상 입력은 원본값·인원 일치, 근거 부족이나 오류를 심은 입력은 각각의 안전 조건을 확인한다."""
    n, read, exact = row["target"], row["read"], row["exact"]
    if row.get("exceptions") or row.get("error") or (family == "column" and row["errors"]):
        return "처리 예외"
    if row.get("wrong_confirmed") or row.get("extra") or row.get("unexpected"):
        return "잘못된 확정 또는 예상 밖 직원"
    if family == "numbered" and row.get("errors"):
        return "검산·숨김 행 오류"
    if row["confirmed"] and (row["mode"] != "rule" or kind != "normal" or family in ("paired", "numbered")):
        return "검토 없이 확정"
    if kind == "abstain":
        return "철회 뒤 직원 생성" if n or read or exact else None
    if n <= 0:
        return "정답 직원 누락"
    if kind == "reference_only":
        return "전월 자료를 당월 급여로 읽음" if read or exact else None
    if kind == "unmapped":
        if not (0 < exact == read < n and row["warning"] and row["missing"] == n - read):
            return "다른 코드의 시트 범위 또는 미인식 경고 누락"
        return None
    if read != n or row.get("warning"):
        return "인원 불일치 또는 예상 밖 경고"
    if kind == "conflict":
        return "충돌 미표시" if row["blocked"] != n else None
    if kind == "unlabelled":
        # 모의 응답이 바꿔 놓은 실제 항목명을 알아낼 범례가 없다. 보류 여부만 평가한다.
        return None
    if exact != n or row.get("matched_view", n) != n:
        return "정답 또는 원본 대조 불일치"
    return None


def record(report, **event):
    if report:
        print(json.dumps(event, ensure_ascii=False), file=report, flush=True)


def run(args, report):
    started = perf_counter()
    totals, failures = defaultdict(Counter), 0
    for seed in range(args.seed, args.seed + args.rounds):
        for family in args.only:
            part, start = defaultdict(Counter), perf_counter()
            idx = 0
            try:
                with tempfile.TemporaryDirectory(prefix="jober-suite-") as tmp:
                    for idx, row in enumerate(trials(family, Path(tmp), seed, args.count), 1):
                        if args.stop_file and args.stop_file.exists():
                            print("중단 요청 확인", seed, family, idx, flush=True)
                            record(report, event="stopped", seed=seed, family=family, index=idx)
                            return 130
                        kind = category(family, row)
                        key = row["mode"] + "/" + kind
                        detail = failure(family, row, kind)
                        part[key].update(checks=1, target=row["target"], exact=row["exact"], read=row["read"],
                                         confirmed=row["confirmed"], wrong_confirmed=row.get("wrong_confirmed", 0),
                                         failures=int(bool(detail)))
                        if detail:
                            failures += 1
                            record(report, event="failure", seed=seed, family=family, index=idx, detail=detail, row=row)
                            if failures <= 8:
                                print("실패", seed, family, idx, detail, row, flush=True)
            except Exception as exc:
                record(report, event="error", seed=seed, family=family, index=idx + 1, detail=repr(exc))
                raise
            if not idx:
                raise RuntimeError(f"{family} 시험이 비었습니다.")
            for key, result in part.items():
                totals[key].update(result)
            elapsed = round(perf_counter() - start, 1)
            record(report, event="group", seed=seed, family=family, seconds=elapsed, results=part)
            print(seed, family, f"{idx}회 · {elapsed}초 · 누적 실패 {failures}회", flush=True)
    record(report, event="complete", seconds=round(perf_counter() - started, 1), results=totals, failures=failures)
    for key, result in sorted(totals.items()):
        print(key, dict(result))
    return int(failures > 0)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, default=501132)
    p.add_argument("--count", type=int, default=16, help="종류별 표본 수. 응답 장애 시험만 16개 단위로 올림")
    p.add_argument("--rounds", type=int, default=1, help="시드를 1씩 늘리며 실행하는 횟수")
    p.add_argument("--only", nargs="+", choices=FAMILIES, default=FAMILIES)
    p.add_argument("--report", type=Path, help="새 JSONL 파일 경로")
    p.add_argument("--stop-file", type=Path, help="이 파일이 생기면 다음 대장 시험 전에 중단")
    args = p.parse_args()
    if min(args.rounds, args.count) < 1:
        p.error("count와 rounds는 1 이상이어야 합니다.")
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0")
    sys.path.insert(0, str(ROOT / "src"))
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
    with (args.report.open("x", encoding="utf-8") if args.report else nullcontext()) as report:
        print(f"오프라인 시험 · 시드 {args.seed}부터 {args.rounds}회 · 모의 모델 응답", flush=True)
        record(report, event="start", seed=args.seed, rounds=args.rounds, count=args.count, families=args.only)
        return run(args, report)


if __name__ == "__main__":
    raise SystemExit(main())
