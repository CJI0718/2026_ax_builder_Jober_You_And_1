"""표 사이 빈 줄 없이 Word가 한 쪽으로 출력하거나, 쪽이 한 사람 중간에서 바뀌는 PDF."""
import os
from pathlib import Path

import pytest

from jober_payroll import pipeline, review
from jober_payroll.schema import Status
from scripts import bench_word as W


def exported_pdf(path, ex, *, split=None, omit_last=False):
    pytest.importorskip("reportlab")
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen.canvas import Canvas
    font = Path(os.environ.get("JOBER_TEST_FONT", r"C:\Windows\Fonts\malgun.ttf"))
    if not font.is_file():
        pytest.skip("한글 TTF 필요")
    if "WordTest" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("WordTest", str(font)))
    pdf = Canvas(str(path), pagesize=(842, 595), invariant=1)
    pdf.setFont("WordTest", 13)
    pdf.drawString(40, 516, ex.title)
    y = 496
    number = 0
    for table in ex.tables:
        for row in table:
            if split and number == split:
                pdf.showPage()
                y = 510
            number += 1
            cols = [(v or "").split("\n") for v in row]
            if omit_last and row[0] == "실지급액" and table is ex.tables[-1]:
                continue
            for j in range(max(map(len, cols))):
                pdf.setFont("WordTest", 9)
                for i, items in enumerate(cols):
                    if j < len(items) and items[j]:
                        pdf.drawString(40+i*760/len(row), y, items[j])
                y -= 14
    pdf.save()


@pytest.mark.parametrize("kind", W.D.KINDS)
@pytest.mark.parametrize("fault", ["normal", "net", "pending"])
def test_adjacent_exported_tables(tmp_path, kind, fault):
    ex = W.D.compose(197253, 0, kind, fault)
    path = tmp_path/"급여.pdf"
    exported_pdf(path, ex, split=10 if kind=="cards" else None)
    expected = W.exported(path, ex)
    result = pipeline.process_file(str(path), ai_provider="off")
    pipeline.finish([result])
    grade = W.D.score(result, expected, "pdf")
    assert not grade["unsafe"] and not grade["errors"], grade
    assert grade["located"] == grade["target"]-int(fault=="net"), grade
    if kind == "cards":
        assert all(rec.status == Status.REVIEW for rec in result.records)
        selected = result.records[1]
        assert review.source_span(selected) == "1쪽 8행~2쪽 2행"
        view = review.original_window(str(path), selected, result.tables)
        assert selected.net.source in view["positions"]
        assert all(r.employee.name not in str(view["rows"]) for r in result.records if r != selected)
        assert {r["location"].split()[0] for r in view["rows"]} == {"1쪽", "2쪽"}


def test_incomplete_card_on_another_page_requires_new_original(tmp_path):
    ex = W.D.compose(197253, 0, "cards")
    path = tmp_path/"잘린명세.pdf"
    exported_pdf(path, ex, split=24, omit_last=True)
    result = pipeline.process_file(str(path), ai_provider="off")
    pipeline.finish([result])
    assert result.records and all(rec.status == Status.REVIEW for rec in result.records)
    assert all(any(review.classify(q).code == "pdf_incomplete" for q in rec.questions) for rec in result.records)
