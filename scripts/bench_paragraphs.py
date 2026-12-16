"""한글·Word의 표 개체 없이 문단에 직접 쓴 급여대장. 원본 문단과 값의 순번까지 채점."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import bench_documents as D

DELIMITERS = {"tabs": "\t", "pipe": " | ", "wide": " ｜ "}
FAULTS = ("normal", "net", "pending", "broken", "changed")


def sample(seed, i, kind, fault):
    ex = D.compose(seed, i, "flat", fault)
    ex.kind = "paragraph"
    rows = ex.tables[0]
    if fault == "broken":
        rows[ex.affected+1].pop(4)
    if fault == "changed":
        header = rows[0][:]
        header[2], header[3] = header[3], header[2]
        rows.insert(ex.affected+1, header)
    if fault == "pending":
        rows[-1] = rows[-1][:2]
    delim = DELIMITERS[kind]
    return ex, [ex.title, *(delim.join(line) for line in rows)]


def make_docx(path, lines):
    from docx import Document
    doc = Document()
    for line in lines:
        doc.add_paragraph(line)
    doc.save(path)


def make_hwpx(path, lines):
    from lxml import etree as ET
    src, = (D.ROOT/"tests/data/formats").glob("*.hwpx")
    xml = "Contents/section0.xml"
    with ZipFile(src) as z, ZipFile(path, "x") as target:
        root = ET.fromstring(z.read(xml))
        first, plain, table = root
        root.remove(table)
        root.remove(plain)
        for i, line in enumerate(lines):
            p = deepcopy(plain) if i else first
            runs = list(p.iter("{*}t"))
            for k, run in enumerate(runs):
                run.text = "" if k else line.split("\t")[0]
                for child in list(run):
                    run.remove(child)
            t = runs[0]
            for v in line.split("\t")[1:]:
                ET.SubElement(t, t.tag.replace("}t", "}tab"), width="4000", leader="0", type="1").tail = v
            if i:
                root.append(p)
        for info in z.infolist():
            if not info.filename.startswith("Preview/"):
                target.writestr(info, ET.tostring(root, encoding="UTF-8", xml_declaration=True)
                                if info.filename == xml else z.read(info))


def create(path, lines):
    if path.exists():
        raise FileExistsError(path.name)
    if path.suffix == ".txt":
        path.write_bytes("\r\n".join(lines).encode("utf8"))
    elif path.suffix == ".docx":
        make_docx(path, lines)
    elif path.suffix == ".hwpx":
        make_hwpx(path, lines)
    else:
        raise ValueError("생성 불가")


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("folder", type=Path)
    cli.add_argument("--seed", type=int, required=True)
    cli.add_argument("--count", type=int, required=True)
    cli.add_argument("--stop-file", type=Path)
    cli.add_argument("--formats", nargs="+", choices=["hwp", "docx", "hwpx"], default=["hwp", "docx", "hwpx"])
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--make", action="store_true")
    mode.add_argument("--report", type=Path)
    opts = cli.parse_args()
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0")
    print("engine", D.pipeline.__file__, flush=True)
    if opts.make:
        opts.folder.mkdir(parents=True, exist_ok=True)
    with (opts.report or Path(os.devnull)).open("x" if opts.report else "w", encoding="utf8") as out:
        for fmt in opts.formats:
            for kind in DELIMITERS:
                for fault in FAULTS:
                    sums = Counter()
                    for i in range(opts.count):
                        if opts.stop_file and opts.stop_file.exists():
                            raise SystemExit("STOP")
                        ex, lines = sample(opts.seed, i, kind, fault)
                        ext = "txt" if fmt == "hwp" and opts.make else fmt
                        path = opts.folder/f"paper-{opts.seed}-{i:04}-{kind}-{fault}.{ext}"
                        if opts.make:
                            create(path, lines)
                        else:
                            if not path.exists():
                                raise FileNotFoundError(path.name)
                            row = D.grade(path, ex, fmt)
                            sums.update({k: v for k, v in row.items() if isinstance(v, int)})
                            print(json.dumps(dict(seed=opts.seed, fmt=fmt, index=i, kind=kind, fault=fault, **row)),
                                  file=out, flush=True)
                    print(fmt, kind, fault, dict(sums) if sums else opts.count, flush=True)


if __name__ == "__main__":
    main()
