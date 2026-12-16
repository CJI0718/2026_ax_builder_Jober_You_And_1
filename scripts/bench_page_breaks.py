"""각 합성 급여표의 모든 행 사이를 한 번씩 쪽 나눔 위치로 삼아 글자 PDF를 검증한다."""
from argparse import ArgumentParser
from collections import Counter
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import bench_documents as D, bench_word as W
from jober_payroll import review


def main():
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--seed", type=int, required=True)
    cli.add_argument("--count", type=int, required=True)
    cli.add_argument("--stop-file", type=Path)
    cli.add_argument("--report", type=Path, required=True)
    args = cli.parse_args()
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0")
    print("engine", D.pipeline.__file__, flush=True)
    with TemporaryDirectory() as folder, args.report.open("x", encoding="utf8") as f:
        path = Path(folder) / "synthetic.pdf"
        for kind in ("flat", "stacked", "repeat", "moved", "continue", "cards"):
            total = Counter()
            for fault in D.FAULTS:
                for i in range(args.count):
                    last = sum(map(len, D.compose(args.seed, i, kind, fault).tables))
                    for split in range(2, last+1):
                        if args.stop_file and args.stop_file.exists():
                            raise SystemExit("STOP")
                        sample = D.compose(args.seed, i, kind, fault)
                        W.page_break(path, sample, split=split)
                        result = D.pipeline.process_file(str(path), ai_provider="off")
                        D.pipeline.finish([result])
                        score = D.score(result, W.exported(path, sample), "pdf")
                        codes = sorted({review.classify(q).code for rec in result.records for q in rec.questions})
                        score.update(partial_confirmed=int(score["read"] < score["target"] and score["confirmed"] > 0))
                        total.update({k: v for k, v in score.items() if isinstance(v, int)})
                        total["files"] += 1
                        row = dict(seed=args.seed, index=1000*i+split, split=split, last=last, kind=kind,
                                   fault=fault, fmt="pdf", codes=codes, **score)
                        print(json.dumps(row), file=f, flush=True)
            print(kind, dict(total), flush=True)


if __name__ == "__main__":
    main()
