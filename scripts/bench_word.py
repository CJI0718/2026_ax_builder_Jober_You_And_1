"""Microsoft Word 재저장·PDF 내보내기. 표 병합이나 쪽 변경 뒤의 물리 주소로 채점한다."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import bench_documents as D


def _clean(text):
    return "".join(text.split())


def _docx_lines(path):
    from lxml import etree as ET
    with ZipFile(path) as doc:
        body = ET.fromstring(doc.read("word/document.xml")).find("{*}body")
        for table, tbl in enumerate(body.findall("{*}tbl"), 1):
            for n, row in enumerate(tbl.findall("{*}tr"), 1):
                text = "".join(t.text or "" for t in row.iter("{*}t"))
                yield (table, n), _clean(text)


def _pdf_lines(path):
    # 정답은 PyMuPDF 단어 위치로 독립 계산한다. 판독기는 pdfplumber를 쓴다.
    import pymupdf
    with pymupdf.open(path) as doc:
        for page in doc:
            rows = []
            for word in sorted(page.get_text("words"), key=lambda w: w[1]):
                if not rows or word[1] - rows[-1][0][1] > 6:
                    rows.append([])
                rows[-1].append(word)
            for n, row in enumerate(rows, 1):
                yield (page.number+1, n), _clean("".join(w[4] for w in sorted(row, key=lambda w: w[0])))


def exported(path, example):
    """급여 원본의 모든 줄이 결과물에 그대로 남았을 때만 물리 주소를 채점한다."""
    pdf = path.suffix == ".pdf"
    actual = iter(_pdf_lines(path) if pdf else _docx_lines(path))
    if pdf and next(actual)[1] != _clean(example.title):
        raise ValueError("제목 위치가 다릅니다.")
    mapping = {}
    for table, rows in enumerate(example.tables, 1):
        for row, cells in enumerate(rows, 1):
            parts = [(s or "").splitlines() for s in cells]
            parts = ["".join(line[k] for line in parts if len(line) > k)
                     for k in range(max(map(len, parts)))] if pdf else ["".join(v or "" for v in cells)]
            for k, expected in enumerate(parts):
                address, observed = next(actual)
                if _clean(expected) != observed:
                    raise ValueError(f"표 {table}의 {row}행 {k+1}줄이 내보내기 결과와 다릅니다.")
                if k == 0:
                    mapping[table, row] = address
    if next(actual, None):
        raise ValueError("알 수 없는 추가 행이 있습니다.")
    for person in example.refs:
        for label, (table, row, col) in person.items():
            n, r = mapping[table, row]
            # Document.expected는 통상적인 PDF의 대장 제목 한 줄을 더한다.
            person[label] = (n, r-int(pdf), col)
    example.kind = "export"
    return example


def page_break(path, sample, *, split, damage=""):
    """보고서 출력 도중 직원 한 명의 지급·공제 행이 쪽 경계에서 갈라진 상황을 합성한다."""
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    if "SyntheticKR" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("SyntheticKR", os.environ.get("JOBER_TEST_FONT", r"C:\Windows\Fonts\malgun.ttf")))
    # 긴 개인별 명세서도 마지막 줄을 페이지 바깥으로 밀어내지 않는다.
    height = max(770, 80 + 23 * sum(map(len, sample.tables)))
    canvas = Canvas(str(path), pagesize=(842, height), invariant=1)
    canvas.setFont("SyntheticKR", 14)
    canvas.drawString(38, height-40, sample.title)
    y = height-66
    for line, values in enumerate((row for table in sample.tables for row in table), 1):
        if line == split:
            canvas.showPage()
            y = height-40
        canvas.setFont("SyntheticKR", 10)
        for i, text in enumerate(values):
            if not text:
                continue
            if line == split and damage == "missing" and i == 2:
                continue
            shift = 58 if line == split and damage == "shift" and i == 2 else 0
            canvas.drawString(38 + i*760/len(values) + shift, y, text)
        y -= 23
    canvas.save()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--seed", type=int, required=True)
    cli.add_argument("--start", type=int, default=0)
    cli.add_argument("--count", type=int, required=True)
    cli.add_argument("--people", type=int)
    cli.add_argument("--report", type=Path, required=True)
    cli.add_argument("--stop-file", type=Path)
    args = cli.parse_args()
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0")
    print("engine", D.pipeline.__file__, flush=True)
    with args.report.open("x", encoding="utf8") as out:
        for fmt in ("docx", "pdf"):
            for kind in D.KINDS:
                total = Counter()
                for fault in D.FAULTS:
                    for i in range(args.start, args.start+args.count):
                        if args.stop_file and args.stop_file.exists():
                            raise SystemExit("STOP")
                        path = args.folder/f"paper-{args.seed}-{i:04}-{kind}-{fault}.{fmt}"
                        example = exported(path, D.compose(args.seed, i, kind, fault, people=args.people))
                        score = D.grade(path, example, fmt)
                        total.update({k: v for k, v in score.items() if isinstance(v, int)})
                        print(json.dumps(dict(seed=args.seed, index=i, kind=kind, fault=fault, fmt=fmt, **score)),
                              file=out, flush=True)
                print(fmt, kind, dict(total), flush=True)


if __name__ == "__main__":
    main()
