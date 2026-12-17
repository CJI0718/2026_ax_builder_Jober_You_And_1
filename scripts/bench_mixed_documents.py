"""정상 표 다음에 문단 또는 바깥 틀에 넣은 표가 올 때 뒤쪽 직원의 누락을 측정한다."""
from __future__ import annotations

import argparse
from copy import deepcopy
from html import escape
import json
import os
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import bench_documents as D


KINDS = ("nested", "pipe", "contact", "cut")
FORMATS = ("docx", "hwpx", "hwp")


def sample(seed, i, kind):
    ex = D.compose(seed, i, "repeat")
    ex.kind = kind
    if kind == "contact":
        ex = D.compose(seed, i, "flat")
        ex.tables.append([["부서", "담당자", "비고"], ["인사", "예시담당", "사내 연락처"]])
    elif kind == "cut":
        ex.tables[-1] = [row[:5] for row in ex.tables[-1]]
        ex.tables[-1][0] = ["성명", "생년월일", "일반지급", "기타지급", "지방소득세"]
    return ex


def _lines(ex):
    return [" | ".join(row) for row in ex.tables[-1]]


def create(path, ex, kind):
    if path.exists():
        raise FileExistsError(path.name)
    if kind in ("contact", "cut"):
        return {"docx": D.word, "hwpx": D.hwpx, "html": D.html}[path.suffix[1:]](path, ex)
    if path.suffix == ".html":
        parts = ["<html><body><p>"+escape(ex.title)+"</p>"]
        for n, rows in enumerate(ex.tables):
            if n and kind == "pipe":
                parts += ["<p>"+escape(line)+"</p>" for line in _lines(ex)]
                continue
            if n:
                parts.append('<table border="1"><tr><td>')
            parts.append('<table border="1">')
            for row in rows:
                parts.append("<tr>"+"".join("<td>"+escape(cell)+"</td>" for cell in row)+"</tr>")
            parts.append("</table>")
            if n:
                parts.append("</td></tr></table>")
        path.write_text("".join(parts)+"</body></html>", encoding="utf8")
    elif path.suffix == ".docx":
        from docx import Document
        D.word(path, ex)
        doc = Document(path)
        second = doc.tables[1]._tbl
        if kind == "nested":
            doc.add_table(1, 1).cell(0, 0)._tc.insert(-1, second)
        else:
            second.getparent().remove(second)
            for line in _lines(ex):
                doc.add_paragraph(line)
        doc.save(path)
    elif path.suffix == ".hwpx":
        from lxml import etree as ET
        from io import BytesIO
        buf = BytesIO()
        D.hwpx(buf, ex)
        xml = "Contents/section0.xml"
        with ZipFile(buf) as src, ZipFile(path, "x") as dst:
            root = ET.fromstring(src.read(xml))
            holder = root[-1]
            root.remove(holder)
            if kind == "nested":
                outer = deepcopy(holder)
                tbl = next(outer.iter("{*}tbl"))
                tbl.attrib.update({"colCnt": "1", "rowCnt": "1", "id": "91001"})
                tr = tbl.find("{*}tr")
                for node in tbl.findall("{*}tr")[1:]:
                    tbl.remove(node)
                for node in tr.findall("{*}tc")[1:]:
                    tr.remove(node)
                sub = tr[0].find("{*}subList")
                for para in list(sub):
                    sub.remove(para)
                sub.append(holder)
                root.append(outer)
            else:
                hp = root[0].tag.rsplit("}", 1)[0]+"}"
                for i, line in enumerate(_lines(ex)):
                    para = ET.SubElement(root, hp+"p", id=str(93000+i), paraPrIDRef="0", styleIDRef="0")
                    ET.SubElement(ET.SubElement(para, hp+"run", charPrIDRef="0"), hp+"t").text = line
            for info in src.infolist():
                dst.writestr(info, ET.tostring(root, encoding="UTF-8", xml_declaration=True)
                             if info.filename == xml else src.read(info))
    else:
        raise ValueError(path.suffix)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("folder", type=Path)
    cli.add_argument("--seed", type=int, required=True)
    cli.add_argument("--count", type=int, required=True)
    cli.add_argument("--stop-file", type=Path)
    cli.add_argument("--formats", nargs="+", choices=FORMATS, default=FORMATS)
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--make", action="store_true")
    group.add_argument("--report", type=Path)
    args = cli.parse_args()
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0")
    if args.make:
        args.folder.mkdir(parents=True, exist_ok=True)
    print("engine", D.pipeline.__file__, flush=True)
    with (args.report or Path(os.devnull)).open("x" if args.report else "w", encoding="utf8") as out:
        for fmt in args.formats:
            for kind in KINDS:
                for i in range(args.count):
                    if args.stop_file and args.stop_file.exists():
                        raise SystemExit("STOP")
                    ex = sample(args.seed, i, kind)
                    ext = "html" if fmt == "hwp" and args.make else fmt
                    path = args.folder/f"paper-{args.seed}-{i:04}-{kind}-normal.{ext}"
                    if args.make:
                        create(path, ex, kind)
                        continue
                    if not path.is_file():
                        raise FileNotFoundError(path.name)
                    row = D.grade(path, ex, fmt)
                    row["partial_confirmed"] = int(not row["all_exact"] and row["confirmed"] > 0)
                    row["guarded"] = int(not row["confirmed"] and bool(row["read"]))
                    print(json.dumps(dict(seed=args.seed, fmt=fmt, index=i, kind=kind, **row)), file=out, flush=True)
                print(fmt, kind, args.count, flush=True)


if __name__ == "__main__":
    main()
