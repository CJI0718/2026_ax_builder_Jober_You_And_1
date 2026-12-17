"""취소선·숨김·편집 이력이 있는 합성 문서와 강조만 한 대조군을 비교한다."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from html import escape
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from zipfile import ZipFile

from lxml import etree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import bench_documents as D
from jober_payroll import review


KINDS = ("amount", "name", "underline", "bold")
SPECIAL = ("double", "hidden", "deletion", "insertion")
FORMATS = ("docx", "hwpx", "hwp")
BLOCK = ("hidden", "deletion", "insertion")
MARK = ("name", "amount", "double")


def make(path, ex, kind):
    page, r, c = ex.refs[-1]["성명" if kind == "name" else "실지급액"]
    addr = (page-1, r-1, c-1)
    if path.exists():
        raise FileExistsError(path)
    if path.suffix == ".html":
        tag = {"underline": "u", "bold": "b"}.get(kind, "strike")
        buf = ["<html><body><p>"+escape(ex.title)+"</p>"]
        for n, table in enumerate(ex.tables):
            buf.append('<table border="1">')
            for y, row in enumerate(table):
                buf.append("<tr>")
                for x, text in enumerate(row):
                    text = escape(text)
                    if (n, y, x) == addr:
                        text = f"<{tag}>{text}</{tag}>"
                    buf.append("<td>"+text+"</td>")
                buf.append("</tr>")
            buf.append("</table>")
        path.write_text("".join(buf)+"</body></html>", encoding="utf8")
        return
    buf = BytesIO()
    if path.suffix == ".docx":
        from docx import Document
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        D.word(buf, ex)
        doc = Document(buf)
        row = doc.tables[page-1].rows[r-1]
        run = row.cells[c-1].paragraphs[0].runs[0]
        if kind in ("deletion", "insertion"):
            tag = OxmlElement("w:del" if kind == "deletion" else "w:ins")
            tag.set(qn("w:id"), "1")
            tag.set(qn("w:author"), "Synthetic")
            row._tr.get_or_add_trPr().append(tag)
        else:
            if kind in ("bold", "underline"):
                run.font.strike = False
                run.font.hidden = False
            setattr(run.font, {"double": "double_strike", "amount": "strike", "name": "strike"}.get(kind, kind), True)
        doc.save(path)
        return
    D.hwpx(buf, ex)
    with ZipFile(buf) as src, ZipFile(path, "x") as dst:
        body, styles = "Contents/section0.xml", "Contents/header.xml"
        root, head = ET.fromstring(src.read(body)), ET.fromstring(src.read(styles))
        tab = list(root.iter("{*}tbl"))[page-1]
        target = tab.findall("{*}tr")[r-1].findall("{*}tc")[c-1]
        run = next(target.iter("{*}run"))
        props = next(head.iter("{*}charProperties"))
        prop = deepcopy(next(p for p in props if p.get("id") == run.get("charPrIDRef")))
        new = str(1+max(int(p.get("id")) for p in props))
        prop.set("id", new)
        props.append(prop)
        props.set("itemCnt", str(len(props)))
        run.set("charPrIDRef", new)
        if kind == "underline":
            prop.find("{*}underline").set("type", "BOTTOM")
        elif kind == "bold":
            prop.insert(5, ET.Element(prop.tag.replace("}charPr", "}bold")))
        else:
            prop.find("{*}strikeout").set("shape", "SOLID")
        updated = {body: root, styles: head}
        for info in src.infolist():
            name = info.filename
            dst.writestr(info, ET.tostring(updated[name], encoding="UTF-8", xml_declaration=True)
                         if name in updated else src.read(name))


def grade(path, ex, kind):
    result = D.pipeline.process_file(str(path), ai_provider="off")
    D.pipeline.finish([result])
    row = D.score(result, ex, path.suffix[1:])
    name = ex.data.rows[-1]["성명"]
    birth = str(ex.data.rows[-1]["생년월일"])
    target = [rec for rec in result.records if (rec.employee.name, rec.employee.birth) == (name, birth)]
    flagged = sum(any(review.classify(q).code == "doc_strike" for q in rec.questions) for rec in result.records)
    held = len(target) == 1 and target[0].status == D.Status.REVIEW
    if kind in BLOCK:
        row["unsafe"] = row["confirmed"]
        reason = "숨김" if kind == "hidden" else "변경 내용"
        expected = not row["read"] and any(reason in e for e in result.errors)
    elif kind in MARK:
        row["unsafe"] += sum(rec.status == D.Status.CONFIRMED for rec in target)
        expected = row["all_sources"] and held and flagged == 1 and row["confirmed"] == row["target"] - 1
    else:
        expected = row["all_sources"] and row["confirmed"] == row["target"] and not flagged
    return dict(row, flagged=flagged, expected=int(expected))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--count", type=int, required=True)
    p.add_argument("--stop-file", type=Path)
    p.add_argument("--formats", nargs="+", choices=FORMATS, default=FORMATS)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--make", action="store_true")
    mode.add_argument("--report", type=Path)
    args = p.parse_args()
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0")
    print("engine", D.pipeline.__file__, flush=True)
    if args.make:
        args.folder.mkdir(parents=True, exist_ok=True)
    with (args.report or Path(os.devnull)).open("x" if args.report else "w", encoding="utf8") as out:
        for fmt in args.formats:
            for kind in KINDS + (SPECIAL if fmt == "docx" else ()):
                totals = Counter()
                for i in range(args.count):
                    if args.stop_file and args.stop_file.exists():
                        raise SystemExit("STOP")
                    ex = D.compose(args.seed, i, "repeat")
                    ext = "html" if args.make and fmt == "hwp" else fmt
                    path = args.folder/f"paper-{args.seed}-{i:04}-{kind}-normal.{ext}"
                    if args.make:
                        make(path, ex, kind)
                        continue
                    row = grade(path, ex, kind)
                    totals.update({k: v for k, v in row.items() if isinstance(v, int)})
                    print(json.dumps(dict(seed=args.seed, index=i, fmt=fmt, kind=kind, **row)), file=out, flush=True)
                print(fmt, kind, dict(totals), flush=True)


if __name__ == "__main__":
    main()
