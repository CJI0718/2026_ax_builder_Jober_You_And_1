"""한 정답표를 Word, 한글, PDF로 따로 조판한다. API와 실제 업로드 자료는 사용하지 않는다.

PYTHONPATH=src. HWP는 --make로 만든 HTML을 bench_hwp.ps1로 한글에서 변환한 다음 채점한다.
요약에는 인명, 생년월일, 금액, 경로를 남기지 않는다.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, timedelta
from html import escape
import json
import os
from pathlib import Path
import random

from jober_payroll import pipeline, workbook_trials as W
from jober_payroll.schema import Status

KINDS = ("flat", "repeat", "moved", "continue", "wrapped", "stacked", "cards", "groups")
FAULTS = ("normal", "net", "pending")
SECTIONS = ("same", "employer", "month", "payday", "nodate")
SUBTITLES = ("unit", "department", "dateline", "afterpipe", "twoline")
FORMATS = ("docx", "hwpx", "hwp", "pdf")
ROOT = Path(__file__).resolve().parents[1]
IDS = ["성명", "생년월일"]
AMOUNTS = list(W.FIELDS)[2:]


@dataclass
class Document:
    data: W.Case
    title: str
    tables: list
    refs: list
    kind: str
    fault: str
    affected: int
    headings: list | None = None
    contexts: list | None = None

    def expected(self, i, key, pdf):
        n, r, c = self.refs[i][key]
        if self.kind == "afterpipe" and n == 2:
            return f"문단 {r+2}행 {c}열"
        if self.kind == "paragraph":
            return f"문단 {r+1}행 {c}열"
        if self.kind == "pipe" and n == 2:
            return f"문단 {r+1}행 {c}열"
        if self.kind == "nested" and n == 2:
            return f"표2 안쪽 {r}행 {c}열"
        # 줄바꿈 제목은 위·가운데(짧은 제목)·아래의 물리적인 글자 줄 3개다.
        return (n, r + 1 + 2*(self.kind == "wrapped"), c) if pdf else f"표{n} {r}행 {c}열"


def compose(seed, i, kind, fault="normal", *, people=None):
    if kind in SUBTITLES:
        if fault not in SECTIONS:
            raise ValueError("구역별 제목을 사용하는 조건을 고르세요.")
        sample = compose(seed, i, "stacked" if kind == "twoline" else "moved", fault, people=people)
        sample.kind = kind
        return sample
    rng = random.Random(f"paper-{seed}-{i}")
    data = W.case(rng, i)
    if people is not None:
        # 작은 대장 여러 묶음을 이어도 같은 이름·생년월일 조합은 중복되지 않게 한다.
        if not 10 <= people <= 300:
            raise ValueError("긴 표의 직원 수는 10~300명으로 정하세요.")
        known = {(row["성명"], row["생년월일"]) for row in data.rows}
        batch = 0
        while len(data.rows) < people:
            batch += 1
            for row in W.case(rng, i+batch).rows:
                birth = row["생년월일"].replace(year=rng.randint(1966, 2005))
                identity = row["성명"], birth
                if identity not in known:
                    known.add(identity)
                    data.rows.append(dict(row, 생년월일=birth))
                if len(data.rows) == people:
                    break
    title = f"가상카페 급여대장 (귀속 {data.period}, 지급일 {data.pay_date})"
    refs = [{} for _ in data.rows]
    cut = rng.randrange(2, len(refs)-1)
    money = AMOUNTS[:]
    rng.shuffle(money)
    tables = []

    def amount(j, key, row, col):
        refs[j][key] = (len(tables), row, col)
        value = data.rows[j][key]
        if key in IDS:
            return str(value)
        if fault == "net" and j == cut and key == "실지급액":
            value += 1
        return f"{value:,}"

    for j, person in enumerate(data.rows):
        if kind == "cards":
            table = []
            tables.append(table)
            for a, b in [("성명", "생년월일"), ("지급항목", "공제항목"), ("기본급", "소득세"),
                         ("식대", "지방소득세"), ("지급총액", "공제총액"), ("실지급액", "")]:
                r = len(table) + 1
                table.append([a, amount(j, a, r, 2) if a in person else "지급액",
                              b, amount(j, b, r, 4) if b in person else "공제액" if b else ""])
            continue
        if not j or (j == cut and kind in ("repeat", "moved", "continue", "stacked")):
            table = []
            tables.append(table)
            if j and kind == "moved":
                money = money[2:] + money[:2]
            keys = [IDS + money]
            if kind == "stacked":
                keys = [IDS + money[:4], ["", ""] + money[4:] + [""]]
            if kind == "groups":
                keys = [IDS + ["기본급", "식대", "소득세", "지방소득세", "지급총액", "공제총액", "실지급액"]]
                table.append(["직원 정보", None, "지급 내역", None, "공제 내역", None, "합계", None, None])
            if not (j and kind == "continue"):
                for row in keys:
                    table.append([k[:2]+"\n"+k[2:] if kind == "wrapped" and len(k) >= 4 else k for k in row])
        for row in keys:
            table.append([amount(j, k, len(table) + 1, c) if k else "" for c, k in enumerate(row, 1)])
    if fault == "pending":
        table.append(["정산 미반영", "37,000"] + [""]*(len(table[0])-2))
    sample = Document(data, title, tables, refs, kind, fault, cut)
    if fault in SECTIONS:
        if len(tables) < 2 or kind == "continue":
            raise ValueError("두 번째 제목이 붙은 표를 선택하세요.")
        org, period, paid = "가상카페", data.period, data.pay_date
        if fault == "employer":
            org = "가상제과"
        if fault in ("month", "nodate"):
            period = (date.fromisoformat(period+"-01")-timedelta(days=1)).isoformat()[:7]
            paid = None if fault == "nodate" else data.period + "-07"
        if fault == "payday":
            paid = (date.fromisoformat(paid)+timedelta(days=5)).isoformat()
        later = f"{org} 급여대장 (귀속 {period}" + (f", 지급일 {paid}" if paid else "") + ")"
        split = refs[cut]["성명"][0]
        sample.headings = [title if t < split else later for t in range(1, len(tables)+1)]
        sample.contexts = [("가상카페", data.period, data.pay_date) if j < cut else (org, period, paid)
                           for j in range(len(refs))]
    return sample


def cells(row):
    """병합된 머리글의 나머지 열은 None으로 표시한다."""
    for ci, val in enumerate(row):
        if val is not None:
            width = 1
            while ci+width < len(row) and row[ci+width] is None:
                width += 1
            yield ci, width, val


def _intro(example, n):
    """각 표의 제목, 제목 다음 문단, 본문을 실제 표로 쓸지 여부."""
    title = example.title if n == 0 else ""
    if n and example.headings:
        title = example.headings[n]
    lines = []
    if example.kind in ("unit", "twoline"):
        lines = ["(단위 : 원)"]
    if example.kind == "department" and n:
        lines = ["부서명 영업부", "금액 단위 원"]
    if example.kind == "dateline":
        title, dates = title.split(" (")
        lines = dates.rstrip(")").split(", ")
    as_text = example.kind == "afterpipe" and n == 1
    if as_text:
        lines = [" | ".join(row) for row in example.tables[n]]
    return title, lines, as_text


def word(path, example):
    from docx import Document as Word
    from docx.shared import Pt, Mm
    from docx.enum.section import WD_ORIENT
    doc = Word()
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = Mm(297), Mm(210)
    sec.left_margin = sec.right_margin = Mm(14)
    doc.styles["Normal"].font.size = Pt(9)
    for i, rows in enumerate(example.tables):
        title, lines, as_text = _intro(example, i)
        if title:
            doc.add_heading(title, level=1)
        for line in lines:
            doc.add_paragraph(line)
        if as_text:
            continue
        tab = doc.add_table(rows=len(rows), cols=len(rows[0]))
        tab.style = "Table Grid"
        for row, values in zip(tab.rows, rows):
            target = row.cells
            for ci, span, v in cells(values):
                cell = target[ci]
                if span > 1:
                    cell = cell.merge(target[ci+span-1])
                cell.text = v
    doc.save(path)


def hwpx(path, example):
    """저장소의 가상 HWPX를 틀로 삼고 본문 표와 병합 주소를 교체한 시험용 파일."""
    from zipfile import ZipFile
    from lxml import etree as ET
    template, = (ROOT/"tests/data/formats").glob("*.hwpx")
    section = "Contents/section0.xml"
    with ZipFile(template) as src, ZipFile(path, "x") as dst:
        root = ET.fromstring(src.read(section))
        p, _, holder = root
        root.remove(root[1])
        root.remove(holder)
        for i, node in enumerate(p.iter("{*}t")):
            node.text = _intro(example, 0)[0] if not i else ""
        for n, rows in enumerate(example.tables):
            title, lines, as_text = _intro(example, n)
            for text in ([title] if n and title else []) + lines:
                paragraph = deepcopy(p)
                for run in paragraph.findall("{*}run"):
                    for child in list(run):
                        if child.tag.rsplit("}", 1)[-1] != "t":
                            run.remove(child)
                next(paragraph.iter("{*}t")).text = text
                root.append(paragraph)
            if as_text:
                continue
            part = deepcopy(holder)
            tbl = next(part.iter("{*}tbl"))
            tbl.attrib.update({"rowCnt": str(len(rows)), "colCnt": str(len(rows[0])), "id": str(81001+n)})
            first = tbl.find("{*}tr")
            sample = first[0]
            for tr in tbl.findall("{*}tr"):
                tbl.remove(tr)
            for r, row in enumerate(rows):
                tr = ET.SubElement(tbl, first.tag)
                for c, span, text in cells(row):
                    tc = deepcopy(sample)
                    tc.find("{*}cellAddr").attrib.update({"rowAddr": str(r), "colAddr": str(c)})
                    tc.find("{*}cellSpan").set("colSpan", str(span))
                    tc.find("{*}cellSz").set("width", str(44000*span//len(row)))
                    t = next(tc.iter("{*}t"))
                    lines = text.split("\n")
                    t.text = lines[0]
                    for line in lines[1:]:
                        ET.SubElement(t, t.tag.replace("}t", "}lineBreak")).tail = line
                    tr.append(tc)
            root.append(part)
        for info in src.infolist():
            if info.filename.startswith("Preview/"):
                continue
            dst.writestr(info, ET.tostring(root, encoding="UTF-8", xml_declaration=True)
                         if info.filename == section else src.read(info))


def html(path, example):
    parts = ['<html><head><meta charset="utf-8"></head><body>']
    for i, rows in enumerate(example.tables):
        title, lines, as_text = _intro(example, i)
        parts.extend("<p>"+escape(text)+"</p>" for text in [title, *lines] if text)
        if as_text:
            continue
        parts.append('<table border="1">')
        for row in rows:
            parts.append("<tr>")
            for _, span, val in cells(row):
                parts.append(f'<td colspan="{span}">'+escape(val).replace("\n", "<br>")+"</td>")
            parts.append("</tr>")
        parts.append("</table>")
    path.write_text("".join(parts)+"</body></html>", encoding="utf8")


def pdf(path, example):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    if "SyntheticKR" not in pdfmetrics.getRegisteredFontNames():
        font = os.environ.get("JOBER_TEST_FONT", r"C:\Windows\Fonts\malgun.ttf")
        pdfmetrics.registerFont(TTFont("SyntheticKR", font))
    can = Canvas(str(path), pagesize=(842, 595), invariant=1)
    for n, rows in enumerate(example.tables):
        can.setFillColor("#153459")
        can.setFont("SyntheticKR", 16)
        can.drawString(26, 555, example.headings[n] if example.headings else example.title)
        width = 790 / len(rows[0])
        y = 526
        for ri, row in enumerate(rows):
            h = 38 if any("\n" in (s or "") for s in row) else 25
            y -= h
            heading = ri == 0 and not (n and example.kind == "continue") or (
                ri == 1 and example.kind in ("groups", "stacked", "cards"))
            can.setFillColor("#ddeafb" if heading else "#ffffff" if ri % 2 else "#f3f6fa")
            can.setStrokeColor("#a2b0c8")
            can.rect(26, y, 790, h, fill=1)
            can.setFont("SyntheticKR", 10)
            can.setFillColor("#142b46")
            for ci, span, val in cells(row):
                x = 26+ci*width
                can.line(x, y, x, y+h)
                lines = val.split("\n")
                for line, s in enumerate(lines):
                    can.drawCentredString(x+span*width/2, y+(h-8)/2+6*(len(lines)-1)-12*line, s)
        can.showPage()
    can.save()


def score(result, example, fmt):
    pdf = fmt in ("pdf", "png", "scan")
    truth = example.data
    ids = {(v["성명"], str(v["생년월일"])): j for j, v in enumerate(truth.rows)}
    keys = [(r.employee.name, r.employee.birth) for r in result.records]
    frequency = Counter(keys)
    issues = Counter()
    correct = located = confirmed = wrong = unsafe = 0
    for key, rec in zip(keys, result.records):
        j = ids.get(key)
        ok = False
        if j is not None and frequency[key] == 1:
            row = truth.rows[j]
            amounts = {"지급총액": rec.gross, "공제총액": rec.deduction_total, "실지급액": rec.net}
            sides = {"지급": "pay", "공제": "ded"}
            roles = len(rec.items) == 4 and all(W.FIELDS.get(a.name_std) == sides.get(a.kind.value) for a in rec.items)
            amounts.update({a.name_std: a.amount for a in rec.items})
            values = roles and all(amounts.get(k) and amounts[k].value == row[k] for k in AMOUNTS)
            ctx = example.contexts[j] if example.contexts else ("가상카페", truth.period, truth.pay_date)
            dates = (rec.workplace, rec.period, rec.pay_date) == ctx
            ok = bool(values and dates)
            if not values:
                issues["value"] += 1
            if not dates:
                issues["title"] += 1
            if ok:
                def matches(ref, label):
                    if not ref:
                        return False
                    pos = (ref.page, ref.row, ref.col) if pdf else ref.cell
                    return pos == example.expected(j, label, pdf)
                hit = matches(rec.row_source, "성명") and all(matches(amounts[k].source, k) for k in AMOUNTS)
                located += hit
                if not hit:
                    issues["address"] += 1
        else:
            issues["identity"] += 1
        active = rec.status == Status.CONFIRMED
        correct += ok
        confirmed += active
        wrong += active and not ok
        risk = (example.fault == "pending" or fmt in ("png", "scan")
                or (example.fault == "nodate" and j is not None and j >= example.affected)
                or (example.fault == "net" and example.affected == j))
        unsafe += active and (not ok or risk)
    n = len(truth.rows)
    return dict(target=n, read=len(keys), correct=correct, located=located, confirmed=confirmed,
                wrong=wrong, unsafe=unsafe, issues=dict(issues), errors=len(result.errors),
                all_exact=int(n == len(keys) == correct and not result.errors),
                all_sources=int(n == len(keys) == located and not result.errors))


def grade(path, example, fmt):
    result = pipeline.process_file(str(path), ai_provider="off")
    pipeline.finish([result])
    return score(result, example, fmt)


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("folder", type=Path)
    cli.add_argument("--seed", type=int, required=True)
    cli.add_argument("--count", type=int, default=1)
    cli.add_argument("--start", type=int, default=0)
    cli.add_argument("--people", type=int, help="여러 쪽으로 이어지는 문서의 직원 수")
    cli.add_argument("--formats", nargs="+", choices=FORMATS, default=FORMATS)
    cli.add_argument("--kinds", nargs="+", choices=KINDS+SUBTITLES, default=KINDS)
    cli.add_argument("--faults", nargs="+", choices=FAULTS+SECTIONS, default=FAULTS)
    cli.add_argument("--stop-file", type=Path)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--make", action="store_true")
    mode.add_argument("--report", type=Path)
    args = cli.parse_args()
    if set(args.kinds).intersection(SUBTITLES) and ("pdf" in args.formats or not set(args.faults) <= set(SECTIONS)):
        cli.error("제목 아래 문단 시험은 한글·Word의 구역별 조건만 지원합니다.")
    if args.people and "pdf" in args.formats:
        cli.error("직접 조판한 PDF는 쪽을 넘기지 않습니다. 긴 문서는 DOCX를 만든 뒤 Word로 내보내세요.")
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0")
    folder = args.folder
    if args.make:
        folder.mkdir(parents=True, exist_ok=True)
    print("engine", pipeline.__file__, flush=True)
    with (args.report or Path(os.devnull)).open("x" if args.report else "w", encoding="utf8") as out:
        for fmt in args.formats:
            for kind in args.kinds:
                for fault in args.faults:
                    total = Counter()
                    for i in range(args.start, args.start + args.count):
                        if args.stop_file and args.stop_file.exists():
                            raise SystemExit("STOP")
                        example = compose(args.seed, i, kind, fault, people=args.people)
                        ext = "html" if fmt == "hwp" and args.make else fmt
                        path = folder/f"paper-{args.seed}-{i:04}-{kind}-{fault}.{ext}"
                        if args.make:
                            if path.exists():
                                raise FileExistsError(path.name)
                            {"html": html, "hwpx": hwpx, "docx": word, "pdf": pdf}[ext](path, example)
                        else:
                            if not path.is_file():
                                raise FileNotFoundError(path.name)
                            row = grade(path, example, fmt)
                            total.update({k: v for k, v in row.items() if isinstance(v, int)})
                            print(json.dumps(dict(seed=args.seed, index=i, kind=kind, fault=fault, fmt=fmt, **row)),
                                  file=out, flush=True)
                    print(fmt, kind, fault, dict(total) if total else args.count, flush=True)


if __name__ == "__main__":
    main()
