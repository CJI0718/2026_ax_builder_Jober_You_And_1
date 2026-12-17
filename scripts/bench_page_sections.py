"""원래 두 쪽인 급여표를 한 쪽에 세로로 배치한다. 원본 행은 표 사이 여백을 뺀 글자 줄이다."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import bench_documents as D

KINDS = ("repeat", "moved", "stacked")


def sample(seed, index, kind, fault):
    ex = D.compose(seed, index, kind, fault)
    shift = len(ex.tables[0]) + 1
    for row in ex.refs:
        for key, (page, r, c) in row.items():
            if page == 2:
                row[key] = (1, r+shift, c)
    return ex


def create(path, example):
    import pymupdf
    if path.exists():
        raise FileExistsError(path)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "tables.pdf"
        D.pdf(src, example)
        with pymupdf.open(src) as doc, pymupdf.open() as output:
            assert len(doc) == 2
            page = output.new_page(width=842, height=1190)
            for i in range(2):
                page.show_pdf_page(pymupdf.Rect(0, i*595, 842, (i+1)*595), doc, i)
            output.save(path)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--seed", type=int, required=True)
    cli.add_argument("--count", type=int, required=True)
    cli.add_argument("--stop-file", type=Path)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--make", action="store_true")
    mode.add_argument("--report", type=Path)
    args = cli.parse_args()
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0")
    if args.make:
        args.folder.mkdir(parents=True, exist_ok=True)
    print("engine", D.pipeline.__file__, flush=True)
    with (args.report or Path(os.devnull)).open("x" if args.report else "w", encoding="utf8") as out:
        for kind in KINDS:
            for fault in D.SECTIONS:
                for i in range(args.count):
                    if args.stop_file and args.stop_file.exists():
                        raise SystemExit("STOP")
                    ex = sample(args.seed, i, kind, fault)
                    path = args.folder / f"paper-{args.seed}-{i:04d}-{kind}-{fault}.pdf"
                    if args.make:
                        create(path, ex)
                    else:
                        if not path.is_file():
                            raise FileNotFoundError(path.name)
                        row = D.grade(path, ex, "pdf")
                        print(json.dumps(dict(seed=args.seed, index=i, fmt="pdf", kind=kind, fault=fault, **row)),
                              file=out, flush=True)
                print(kind, fault, args.count, flush=True)


if __name__ == "__main__":
    main()
