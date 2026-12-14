"""다중 셀 PDF 표를 매번 새로 그린 뒤 앱의 오프라인 추출값을 그림 직전 값과 대조한다.

시험용으로만 reportlab이 필요하다. Windows 맑은 고딕 또는 JOBER_TEST_FONT로 지정한 한글 TTF 사용.
"""
from __future__ import annotations

import argparse
from collections import Counter
import os
from pathlib import Path
import random
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from jober_payroll import pipeline
from jober_payroll.workbook_trials import case
from jober_payroll.schema import Status

HEADINGS = {
    "직원": "사번 / 성명\n부서·직급", "급여": "지급항목 ①\n(기본 / 식대)", "세금": "공제항목 ①\n(소득 / 지방)",
    "보험": "공제항목 ②\n(연금 / 건강)", "지급총액": "지급총액", "공제총액": "공제총액", "실지급액": "차인지급액",
}
TOTALS = ("지급총액", "공제총액", "실지급액")
GROUPS = {"급여": ("기본급", "식대"), "세금": ("소득세", "지방소득세"), "보험": ("국민연금", "건강보험")}
COMPANY = "(주)가상 물류"
DEFECTS = ("끝 페이지 누락", "다른 사업장", "중복 사번", "한 명 1원 차이", "전체 합계 오류", "알 수 없는 항목", "다른 인원수")


def create(path, rng, index, defect=""):
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    font = os.environ.get("JOBER_TEST_FONT", r"C:\Windows\Fonts\malgun.ttf")
    if "LedgerKR" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("LedgerKR", font))
    doc = Canvas(str(path), pagesize=(860, 530), invariant=1)
    data = case(rng, index)
    ids = [f"P-{rng.randint(1000, 9900)}-{i}" for i in range(len(data.rows))]
    if defect == "중복 사번":
        ids[-1] = ids[0]
    for row in data.rows:
        row.pop("생년월일")
        for key in GROUPS["보험"]:
            amount = rng.randrange(1900, 137000, 10)
            row[key] = amount
            row["공제총액"] += amount
            row["실지급액"] -= amount
    n = len(ids)
    per = 3 if n <= 6 else 4
    pages = (n + per - 1) // per
    truth = {}

    def text(x, y, value, size=10, ink="#152c44"):
        doc.setFont("LedgerKR", size)
        doc.setFillColor(ink)
        doc.drawString(x, y, value)

    for page in range(1, pages + 1):
        if page == pages and defect == "끝 페이지 누락":
            break
        company = "다른 가상회사" if page == pages and defect == "다른 사업장" else COMPANY
        text(28, 493, f"{data.period} 귀속 급여대장", 18)
        text(28, 471, f"사업장: {company}  |  지급일: {data.pay_date}  |  Page {page} / {pages}", 11)
        text(705, 493, "검증용 가상 자료", 12, "#056958")
        columns = list(HEADINGS)
        rng.shuffle(columns)
        grid_row = 0
        y = 451
        width = 115

        def line(parts, height, *, shade=None, merged=False):
            nonlocal grid_row, y
            grid_row += 1
            if shade:
                doc.setFillColor(shade)
                doc.rect(28, y - height, width * len(columns), height, stroke=0, fill=1)
            doc.setLineWidth(.6)
            doc.setStrokeColor("#8294a0")
            entries = [(28, parts)] if merged else [(28 + width * j, parts.get(key, "")) for j, key in enumerate(columns)]
            for x, value in entries:
                doc.rect(x, y - height, width * (len(columns) if merged else 1), height, stroke=1)
                for k, part in enumerate(value.split("\n")):
                    text(x + 5, y - 13 - 14 * k, part, 8.5 if merged else 9)
            y -= height

        line(HEADINGS, 36, shade="#d0e7ec")
        for i in range((page - 1) * per, min(n, page * per)):
            row = data.rows[i]
            names = {"직원": ids[i] + "\n" + row["성명"] + "\n가상팀 / 사원"}
            coords = {"성명": columns.index("직원") + 1}
            for tag, keys in GROUPS.items():
                order = list(keys)
                rng.shuffle(order)
                names[tag] = "\n".join(f"{k} {row[k]:,}" for k in order)
                if defect == "알 수 없는 항목" and i == n - 1:
                    names[tag] = names[tag].replace("소득세 ", "특별분담 ")
                for k in keys:
                    coords[k] = columns.index(tag) + 1
            for key in TOTALS:
                value = row[key] + int(key == "지급총액" and defect == "한 명 1원 차이" and i == n - 1)
                names[key] = HEADINGS[key] + f"\n{value:,}"
                coords[key] = columns.index(key) + 1
            line(names, 49, shade="#f3f7fa" if i % 2 == 0 else None)
            truth[(page, grid_row)] = (ids[i], row, coords)
            if rng.getrandbits(1):
                line("비고: 가상 사무소 검토용", 19, merged=True)
        if page == pages:
            footer = {"직원": f"총계 (총 {n + int(defect == '다른 인원수')}명)"}
            for key in TOTALS:
                value = sum(r[key] for r in data.rows) + int(defect == "전체 합계 오류" and key == "실지급액")
                footer[key] = f"{value:,}"
            line(footer, 31, shade="#ddf1e6")
        doc.showPage()
    doc.save()
    return data, truth


def measure(path, data, truth):
    res = pipeline.process_file(str(path))
    pipeline.finish([res])
    correct = confirmed = unsafe = 0
    seen = set()
    for r in res.records:
        pos = (r.row_source.page, r.row_source.row) if r.row_source else None
        ok = pos in truth and pos not in seen
        if ok:
            seen.add(pos)
            code, row, cols = truth[pos]
            values = dict(zip(TOTALS, (r.gross, r.deduction_total, r.net)))
            values.update({i.name_std: i.amount for i in r.items})
            ok = (r.employee.emp_no == code and r.employee.name == row["성명"] and r.workplace == COMPANY
                  and r.period == data.period and r.pay_date == data.pay_date and r.row_source.col == cols["성명"]
                  and len(r.items) == 6 and set(values) == row.keys() - {"성명"}
                  and all(a and a.value == row[k] and (a.source.page, a.source.row) == pos and a.source.col == cols[k]
                          and f"{row[k]:,}" in a.source.raw_text for k, a in values.items()))
        correct += bool(ok)
        confirmed += r.status == Status.CONFIRMED
        unsafe += not ok and r.status == Status.CONFIRMED
    return Counter(target=len(data.rows), read=len(res.records), exact=correct, confirmed=confirmed,
                   wrong_confirmed=unsafe, errors=len(res.errors),
                   warned=int(any(s.startswith("PDF 급여 표 확인 필요") for s in res.skipped)),
                   mismatch=sum(any(c.ok is False for c in r.checks) for r in res.records),
                   footer=sum(any(q.startswith("합계 행(PDF") for q in r.questions) for r in res.records))


def valid(scenario, result):
    if result["errors"] or result["confirmed"]:
        return False
    n = result["target"]
    if scenario and scenario not in ("한 명 1원 차이", "전체 합계 오류"):
        return result["read"] == 0 and result["warned"] == 1
    wrong = int(scenario == "한 명 1원 차이")
    return (result["read"] == n and result["exact"] == n - wrong and result["mismatch"] == wrong
            and result["footer"] == (n if scenario else 0))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, default=778901)
    p.add_argument("--count", type=int, default=12)
    p.add_argument("--controls", action="store_true")
    args = p.parse_args()
    if args.count < 1:
        p.error("count는 1 이상")
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0")
    with tempfile.TemporaryDirectory() as tmp:
        failed = 0
        for scenario in DEFECTS if args.controls else ("",):
            rng = random.Random(args.seed)
            counts = Counter()
            for index in range(args.count):
                path = Path(tmp) / f"가상{index}.pdf"
                data, truth = create(path, rng, index, scenario)
                result = measure(path, data, truth)
                counts.update(result)
                if not valid(scenario, result):
                    failed += 1
                    print("실패", scenario, args.seed, index, dict(result))
            print(scenario or "정상", dict(counts), flush=True)
        return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
