"""글자 PDF에서 제목 없는 이어진 쪽을 모두 대조하고 물리 주소를 검사한다."""
import os
from pathlib import Path

import pytest

from jober_payroll import pipeline, review
from jober_payroll.schema import Status
from scripts import bench_documents as D, bench_word as W

pytest.importorskip("reportlab")
pytestmark = pytest.mark.skipif(not Path(os.environ.get("JOBER_TEST_FONT", r"C:\Windows\Fonts\malgun.ttf")).is_file(),
                                reason="한글 PDF 조판용 글꼴 필요")


def check(tmp_path, kind, split, fault="normal", damage=""):
    sample = D.compose(17011, 0, kind, fault)
    path = tmp_path / "continuation.pdf"
    W.page_break(path, sample, split=split, damage=damage)
    res = pipeline.process_file(str(path), ai_provider="off")
    pipeline.finish([res])
    return path, res, sample


@pytest.mark.parametrize("kind,split", [("flat", 5), ("moved", 4), ("repeat", 5),
                                         ("continue", 5), ("stacked", 6), ("stacked", 7)])
@pytest.mark.parametrize("fault", ["normal", "net", "pending"])
def test_cross_page_employee_uses_physical_line_numbers(tmp_path, kind, split, fault):
    path, res, sample = check(tmp_path, kind, split, fault)
    truth = W.exported(path, sample)
    stats = D.score(res, truth, "pdf")
    assert not res.errors and stats["read"] == stats["target"]
    assert stats["located"] == stats["target"] - (fault == "net"), stats
    assert not stats["confirmed"] and not stats["unsafe"]
    for r in res.records:
        codes = {review.classify(q).code for q in r.questions}
        assert "pdf_page" in codes and "pdf_incomplete" not in codes
        assert "block_layout" not in codes
        if fault == "pending":
            assert "pending_adjustment" in codes
    if kind == "stacked" and split == 6:
        r = res.records[1]
        assert review.source_span(r) == "1쪽 6행~2쪽 1행"
        win = review.original_window(str(path), r, res.tables)
        assert [row["location"] for row in win["rows"] if row["is_rec"]] == ["1쪽 6행", "2쪽 1행"]
        assert not any(a.employee.name in str(win["rows"]) for a in res.records if a is not r)


@pytest.mark.parametrize("kind,split", [("moved", 4), ("stacked", 6)])
@pytest.mark.parametrize("damage", ["missing", "shift"])
def test_broken_continuation_prevents_confirmation_of_earlier_people(tmp_path, kind, split, damage):
    _, res, _ = check(tmp_path, kind, split, damage=damage)
    assert res.records or res.errors or res.skipped
    assert all(r.status == Status.REVIEW and any(review.classify(q).code == "pdf_incomplete" for q in r.questions)
               for r in res.records)


@pytest.mark.parametrize("kind,split", [
    ("flat", 2), ("moved", 2), ("stacked", 2), ("stacked", 3), ("stacked", 4),
    ("stacked", 10), ("stacked", 14), ("cards", 2), ("cards", 3), ("cards", 4), ("cards", 30),
])
@pytest.mark.parametrize("fault", ["normal", "net", "pending"])
def test_pagination_on_header_and_last_amount(tmp_path, kind, split, fault):
    sample = D.compose(905453, 0, kind, fault)
    path = tmp_path / "쪽나눔.pdf"
    W.page_break(path, sample, split=split)
    res = pipeline.process_file(str(path), ai_provider="off")
    pipeline.finish([res])
    stats = D.score(res, W.exported(path, sample), "pdf")
    assert stats["read"] == stats["target"] == 5
    assert stats["located"] == 5 - int(fault == "net")
    assert not stats["confirmed"] and not stats["errors"]
    for r in res.records:
        codes = {review.classify(q).code for q in r.questions}
        assert not {"pdf_incomplete", "ocr_scan"} & codes
        assert ("pending_adjustment" in codes) == (fault == "pending")
        view = review.original_window(str(path), r, res.tables)
        assert {r.row_source, r.net.source} <= view["positions"].keys()


@pytest.mark.parametrize("kind", ["flat", "stacked", "cards"])
def test_adjustment_note_printed_alone_requires_review(tmp_path, kind):
    sample = D.compose(905453, 0, kind, "pending")
    path = tmp_path / "정산.pdf"
    W.page_break(path, sample, split=sum(map(len, sample.tables)))
    res = pipeline.process_file(str(path), ai_provider="off")
    pipeline.finish([res])
    assert len(res.records) == 5
    for rec in res.records:
        assert rec.status == Status.REVIEW
        assert "pending_adjustment" in {review.classify(q).code for q in rec.questions}


def test_raster_page_with_a_short_text_footer_still_goes_to_ocr(tmp_path, monkeypatch):
    fitz = pytest.importorskip("pymupdf")
    from jober_payroll import grid
    sample = D.compose(905453, 0, "cards")
    src, dest = tmp_path / "generated.pdf", tmp_path / "mixed.pdf"
    W.page_break(src, sample, split=30)
    with fitz.open(src) as pdf:
        pdf[1].insert_image(fitz.Rect(10, 100, 410, 500), stream=pdf[0].get_pixmap().tobytes())
        pdf.save(dest)
    pages = []

    def scan(path, fname, pno):
        pages.append(pno)
        return grid.Grid(fname, f"p{pno}", kind="ocr")

    monkeypatch.setattr(grid, "_scanned_page", scan)
    grid.load_pdf(str(dest))
    assert pages == [2]


@pytest.mark.parametrize("ending", ["empty", "space", "picture", "line", "annotation", "middle"])
def test_blank_word_page_does_not_split_the_preceding_payroll(tmp_path, monkeypatch, ending):
    fitz = pytest.importorskip("pymupdf")
    from jober_payroll import grid
    src, dest = tmp_path / "generated.pdf", tmp_path / "word.pdf"
    W.page_break(src, D.compose(17011, 0, "flat"), split=5)
    with fitz.open(src) as pdf:
        page = pdf.new_page(pno=1 if ending == "middle" else -1)
        if ending == "space":
            page.insert_text((30, 40), " ")
        elif ending == "picture":
            page.insert_image(fitz.Rect(10, 10, 410, 410), stream=pdf[0].get_pixmap().tobytes())
        elif ending == "line":
            page.draw_line((10, 20), (100, 20))
        elif ending == "annotation":
            page.add_text_annot((30, 30), "memo")
        pdf.save(dest)
    scanned = []

    def scan(path, fname, pno):
        scanned.append(pno)
        return grid.Grid(fname, f"p{pno}", kind="ocr")

    monkeypatch.setattr(grid, "_scanned_page", scan)
    res = pipeline.process_file(str(dest), ai_provider="off")
    pipeline.finish([res])
    if ending in ("empty", "space"):
        stats = D.score(res, W.exported(dest, D.compose(17011, 0, "flat")), "pdf")
        assert stats["all_sources"] and not scanned
        assert all(any("빈 쪽" in note for note in rec.notes) for rec in res.records)
    else:
        assert scanned and set(scanned) == {2 if ending == "middle" else 3}
    assert all(r.status == Status.REVIEW for r in res.records)


@pytest.mark.parametrize("kind,split", [("stacked", 14), ("cards", 30), ("flat", 5)])
def test_final_amount_before_multiple_blank_pages(tmp_path, monkeypatch, kind, split):
    fitz = pytest.importorskip("pymupdf")
    from jober_payroll import grid
    src, dest = tmp_path / "source.pdf", tmp_path / "tail.pdf"
    sample = D.compose(905453, 0, kind)
    W.page_break(src, sample, split=split)
    with fitz.open(src) as pdf:
        pdf.new_page().insert_text((30, 40), " ")
        pdf.new_page()
        pdf.save(dest)
    monkeypatch.setattr(grid, "_scanned_page", lambda *args: pytest.fail("글자 PDF의 마지막 금액을 OCR로 처리함"))
    res = pipeline.process_file(str(dest), ai_provider="off")
    pipeline.finish([res])
    assert D.score(res, W.exported(dest, sample), "pdf")["all_sources"]
    assert all(r.status == Status.REVIEW for r in res.records)
    assert res.records[-1].net.source.page == 2
