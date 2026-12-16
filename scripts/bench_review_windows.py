"""합성 문서의 직원별 원본 보기에서 다른 직원 이름·생년월일과 금액 링크를 독립 점검한다."""
from argparse import ArgumentParser
from collections import Counter
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jober_payroll import pipeline, review
from scripts import bench_documents as D


def check(path, expected):
    result = pipeline.process_file(str(path), ai_provider="off")
    pipeline.finish([result])
    people = result.records
    names = {r.employee.name for r in people}
    dates = {r.employee.birth for r in people}
    summary = Counter(files=1, records=len(people), errors=len(result.errors))
    if expected is not None and len(people) != expected:
        summary["size"] += 1
    for rec in people:
        view = review.original_window(str(path), rec, result.tables)
        if not view:
            summary["unavailable"] += 1
            continue
        cells = {c["id"]: c for row in view["rows"] for c in row["cells"]}
        visible = {c["v"] for c in cells.values() if c["v"]}
        summary["other_name"] += bool((names - {rec.employee.name}) & visible)
        summary["other_birth"] += bool((dates - {rec.employee.birth}) & visible)
        selected = cells.get(view["positions"].get(rec.row_source))
        if not selected or selected["v"] != rec.employee.name or selected["state"] != "hit":
            summary["identity"] += 1
        amounts = [rec.gross, rec.deduction_total, rec.net, *(item.amount for item in rec.items)]
        if len(amounts) != 7 or not all(amounts):
            summary["incomplete"] += 1
            continue
        for amount in amounts:
            cell = cells.get(view["positions"].get(amount.source))
            if not cell or cell["state"] != "hit" or cell["v"].replace(",", "") != str(amount.value):
                summary["missing_link"] += 1
            else:
                summary["linked"] += 1
    return summary


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--seed", type=int, required=True)
    cli.add_argument("--count", type=int, required=True)
    cli.add_argument("--people", type=int)
    cli.add_argument("--formats", nargs="+", required=True, choices=D.FORMATS)
    cli.add_argument("--kinds", nargs="+", default=D.KINDS, choices=D.KINDS+D.SUBTITLES)
    cli.add_argument("--faults", nargs="+", default=D.FAULTS, choices=D.FAULTS+D.SECTIONS)
    cli.add_argument("--stop-file", type=Path)
    cli.add_argument("--report", type=Path, required=True)
    args = cli.parse_args()
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0")
    grand = Counter()
    with args.report.open("x", encoding="utf8") as report:
        for fmt in args.formats:
            for kind in args.kinds:
                total = Counter()
                for fault in args.faults:
                    for ix in range(args.count):
                        if args.stop_file and args.stop_file.exists():
                            raise SystemExit("STOP")
                        path = args.folder / f"paper-{args.seed}-{ix:04d}-{kind}-{fault}.{fmt}"
                        if not path.is_file():
                            raise FileNotFoundError(path.name)
                        stats = check(path, args.people)
                        total.update(stats)
                        print(json.dumps(dict(file=path.name, **stats)), file=report, flush=True)
                print(fmt, kind, dict(total), flush=True)
                grand.update(total)
    print("total", dict(grand))
    if any(v for k, v in grand.items() if k not in ("files", "records", "linked")) or not grand["records"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
