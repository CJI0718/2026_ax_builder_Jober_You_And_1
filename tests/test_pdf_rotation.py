"""글자 표가 누운 경우와 실제로는 바르게 보이는 가로 방향 문서를 구별한다."""
import os
from pathlib import Path

import pytest

from jober_payroll import pipeline, review
from jober_payroll.llm import views
from jober_payroll.schema import Status

pymupdf = pytest.importorskip("pymupdf")
from scripts import bench_rotation as R


@pytest.fixture
def paper(tmp_path):
    pytest.importorskip("reportlab")
    if not Path(os.environ.get("JOBER_TEST_FONT", r"C:\Windows\Fonts\malgun.ttf")).is_file():
        pytest.skip("한글 PDF 합성용 글꼴 필요")
    return tmp_path/"원본.pdf", tmp_path/"회전.pdf"


def run(path):
    result = pipeline.process_file(str(path), ai_provider="off")
    pipeline.finish([result])
    return result


@pytest.mark.parametrize("kind", ["repeat", "moved", "continue", "cards"])
@pytest.mark.parametrize("angle", [90, 180, 270])
def test_rotated_tail_keeps_physical_page_and_employee_review(paper, angle, kind):
    source, path = paper
    ex = R.D.compose(182201, 0, kind)
    R.D.pdf(source, ex)
    R.rotate(source, path, angle, "last")
    original = path.read_bytes()
    result = run(path)
    assert R.D.score(result, ex, "pdf")["all_sources"]
    for rec in result.records:
        assert rec.status == Status.REVIEW
        assert sum(review.classify(q).code == "pdf_page" for q in rec.questions) == 1
        view = review.original_window(str(path), rec, result.tables)
        assert rec.net.source in view["positions"]
    if kind == "repeat":
        tables = views.views(str(path))
        assert tables["pdftable:p2:t0"].get(1, 1) == "성명"
        assert tables["grid:p2"].get(2, 1) == "성명"
    assert path.read_bytes() == original


@pytest.mark.parametrize("fault", ["pending", "net"])
def test_rotation_keeps_last_page_issues(paper, fault):
    source, path = paper
    ex = R.D.compose(182201, 0, "repeat", fault)
    R.D.pdf(source, ex)
    R.rotate(source, path, 270, "all")
    result = run(path)
    stats = R.D.score(result, ex, "pdf")
    assert stats["read"] == stats["target"] and not stats["confirmed"]
    if fault == "net":
        assert any(c.ok is False for c in result.records[ex.affected].checks)
    else:
        assert all(any(review.classify(q).code == "pending_adjustment" for q in r.questions)
                   for r in result.records)


@pytest.mark.parametrize("display", [0, 90])
def test_rotated_graphics_and_upright_landscape(paper, display):
    source, path = paper
    ex = R.D.compose(182201, 0, "flat")
    R.D.pdf(source, ex)
    with pymupdf.open(source) as doc, pymupdf.open() as dest:
        page = dest.new_page(width=595, height=842)
        page.show_pdf_page(page.rect, doc, 0, rotate=90)
        page.set_rotation(display)
        dest.save(path)
    result = run(path)
    stats = R.D.score(result, ex, "pdf")
    assert stats["all_sources"]
    assert stats["confirmed"] == (stats["target"] if display == 90 else 0)


def test_two_text_directions_request_uncropped_source(paper):
    source, path = paper
    ex = R.D.compose(182201, 0, "repeat")
    R.D.pdf(source, ex)
    with pymupdf.open(source) as doc:
        doc[-1].insert_text((16, 530), "1999-01-02  3,456,780  3,131,110", rotate=90)
        doc.save(path)
    result = run(path)
    assert result.records
    for rec in result.records:
        assert rec.status == Status.REVIEW
        assert any(review.classify(q).code == "pdf_incomplete" and "2쪽" in q for q in rec.questions)
