"""회전 정보가 바뀐 글자 PDF. 직원 값과 원본 위치, 일부 직원만 남고 확정되는지 확인한다."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
import tempfile

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import bench_documents as D


def rotate(source, path, angle, target):
    """원본 글자는 그대로 둔 채 마지막 쪽 또는 모두에 /Rotate를 건다."""
    with pymupdf.open(source) as doc:
        for i, page in enumerate(doc):
            if target == "all" or i == len(doc)-1:
                page.set_rotation(angle)
        doc.save(path)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--count", type=int, required=True)
    p.add_argument("--target", choices=("last", "all"), default="last")
    p.add_argument("--kinds", nargs="+", choices=D.KINDS, default=D.KINDS)
    p.add_argument("--faults", nargs="+", choices=D.FAULTS, default=D.FAULTS)
    p.add_argument("--stop-file", type=Path)
    p.add_argument("--report", type=Path, required=True)
    args = p.parse_args()
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0")
    print("engine", D.pipeline.__file__, flush=True)
    with args.report.open("x", encoding="utf8") as out:
        for kind in args.kinds:
            for fault in args.faults:
                totals = Counter()
                for i in range(args.count):
                    ex = D.compose(args.seed, i, kind, fault)
                    with tempfile.TemporaryDirectory() as tmp:
                        source = Path(tmp)/"source.pdf"
                        D.pdf(source, ex)
                        for a in (90, 180, 270):
                            if args.stop_file and args.stop_file.exists():
                                raise SystemExit("STOP")
                            path = Path(tmp)/f"rotated-{a}.pdf"
                            rotate(source, path, a, args.target)
                            row = D.grade(path, ex, "pdf")
                            partial = int(row["target"] != row["read"] and row["confirmed"] > 0)
                            row.update(partial_confirmed=partial)
                            totals.update({k: v for k, v in row.items() if isinstance(v, int)})
                            layout = f"{kind}_{args.target}_{a}"
                            print(json.dumps(dict(seed=args.seed, fmt="pdf", index=i, kind=layout,
                                                  fault=fault, **row)), file=out, flush=True)
                print(kind, fault, dict(totals), flush=True)


if __name__ == "__main__":
    main()
