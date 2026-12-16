"""원본의 표·쪽 위치, 합계, 검토 책임자를 Word, HWPX, PDF에서 함께 확인한다."""
import os
from pathlib import Path

import pytest

from jober_payroll import pipeline, review
from jober_payroll.schema import Status
from scripts import bench_documents as D


def read(tmp_path, ext, kind, fault="normal", index=0, change=None):
    if ext == "pdf":
        pytest.importorskip("reportlab")
        if not Path(os.environ.get("JOBER_TEST_FONT", r"C:\Windows\Fonts\malgun.ttf")).is_file():
            pytest.skip("한글 PDF 합성용 글꼴 필요")
    example = D.compose(17011, index, kind, fault)
    if change:
        change(example)
    path = tmp_path / ("연습." + ext)
    {"pdf": D.pdf, "docx": D.word, "hwpx": D.hwpx}[ext](path, example)
    result = pipeline.process_file(str(path), ai_provider="off")
    pipeline.finish([result])
    return str(path), result, example


@pytest.mark.parametrize("ext", ["docx", "hwpx", "pdf"])
@pytest.mark.parametrize("kind", D.KINDS)
def test_truth_and_original_positions(tmp_path, ext, kind):
    path, res, example = read(tmp_path, ext, kind)
    stats = D.score(res, example, ext)
    assert stats["all_sources"] and not stats["wrong"], stats
    assert len({r.record_id for r in res.records}) == stats["target"]
    if kind in ("cards", "stacked") or (ext == "pdf" and kind == "continue"):
        assert all(r.status == Status.REVIEW for r in res.records)
    for r in res.records:
        window = review.original_window(path, r, res.tables)
        assert window and r.row_source in window["positions"]
        values = [c["v"] for row in window["rows"] for c in row["cells"]]
        assert r.employee.name in values
        assert not any(p.employee.name in values for p in res.records if p is not r)
        if kind in ("cards", "stacked"):
            label = review.source_span(r)
            assert label.startswith(f"{r.row_source.page}쪽 " if ext == "pdf" else "표")
            assert all(row.get("location") for row in window["rows"] if row["is_rec"])


@pytest.mark.parametrize("ext", ["docx", "hwpx", "pdf"])
@pytest.mark.parametrize("kind", ["flat", "wrapped", "cards", "stacked", "continue"])
def test_pending_does_not_disappear_on_last_page(tmp_path, ext, kind):
    _, res, example = read(tmp_path, ext, kind, "pending")
    stats = D.score(res, example, ext)
    assert stats["all_sources"] and not stats["confirmed"], stats
    assert all(any(review.classify(q).code == "pending_adjustment" for q in r.questions) for r in res.records)


@pytest.mark.parametrize("ext", ["docx", "hwpx", "pdf"])
@pytest.mark.parametrize("kind", ["cards", "stacked", "moved", "continue"])
def test_net_mismatch_never_confirmed(tmp_path, ext, kind):
    _, res, example = read(tmp_path, ext, kind, "net", index=1)
    stats = D.score(res, example, ext)
    assert stats["read"] == stats["target"] and stats["located"] == stats["target"]-1
    assert not stats["unsafe"]
    assert any(c.ok is False for c in res.records[example.affected].checks)


def test_second_page_with_unexplained_numbers_holds_first_page(tmp_path):
    def break_id(example):
        example.tables[1][0][1] = "생년미상"
    _, res, example = read(tmp_path, "pdf", "continue", change=break_id)
    assert 0 < len(res.records) < len(example.data.rows)
    assert all(r.status == Status.REVIEW and any(review.classify(q).code == "pdf_incomplete"
                                                for q in r.questions) for r in res.records)


@pytest.mark.parametrize("ext", ["pdf", "docx", "hwpx"])
@pytest.mark.parametrize("kind", ["repeat", "moved", "stacked", "cards"])
@pytest.mark.parametrize("fault", D.SECTIONS)
def test_each_printed_title_only_applies_to_its_employees(tmp_path, ext, kind, fault):
    path, res, ex = read(tmp_path, ext, kind, fault)
    stats = D.score(res, ex, ext)
    assert stats["all_sources"] and not stats["unsafe"], stats
    assert len(set(r.record_id for r in res.records)) == len(ex.data.rows)
    for r in res.records:
        assert review.individual_title(r) == (fault != "same")
        if fault != "same":
            assert r.status == Status.REVIEW
            assert any(review.classify(q).code == "doc_title" for q in r.questions)
        elif kind in ("repeat", "moved"):
            assert r.status == Status.CONFIRMED
    r = res.records[-1]
    if fault == "nodate":
        assert not r.pay_date and any(review.classify(q).code == "pay_date" for q in r.questions)
    win = review.original_window(path, r, res.tables)
    assert r.row_source in win["positions"] and r.net.source in win["positions"]
    assert all(o.employee.name not in str(win["rows"]) for o in res.records[:-1])


@pytest.mark.parametrize("ext", ["docx", "hwpx"])
@pytest.mark.parametrize("kind", D.SUBTITLES)
@pytest.mark.parametrize("fault", D.SECTIONS)
def test_titles_before_units_dates_and_paragraphs(tmp_path, ext, kind, fault):
    path, result, example = read(tmp_path, ext, kind, fault)
    stats = D.score(result, example, ext)
    assert stats["all_sources"] and not stats["unsafe"], stats
    for i, rec in enumerate(result.records):
        assert review.individual_title(rec) == (fault != "same")
        if fault != "same" or kind in ("twoline", "afterpipe"):
            assert rec.status == Status.REVIEW
        else:
            assert rec.status == Status.CONFIRMED
        assert rec.row_source.sheet == ("문서 1구역" if i < example.affected else "문서 2구역")
    last = result.records[-1]
    if kind == "dateline" and fault == "employer":
        assert "문단 4행" in last.workplace_source
        assert "문단 5행" in last.period_source
        assert "문단 6행" in last.pay_date_source
    window = review.original_window(path, last, result.tables)
    assert last.row_source in window["positions"] and last.net.source in window["positions"]
    assert all(o.employee.name not in str(window["rows"]) for o in result.records[:-1])


@pytest.mark.parametrize("kind", ["repeat", "moved", "stacked"])
@pytest.mark.parametrize("fault", D.SECTIONS)
def test_two_payrolls_on_one_pdf_page(tmp_path, kind, fault):
    from scripts import bench_page_sections as pages
    pytest.importorskip("reportlab")
    if not Path(os.environ.get("JOBER_TEST_FONT", r"C:\Windows\Fonts\malgun.ttf")).is_file():
        pytest.skip("한글 PDF 합성용 글꼴 필요")
    ex = pages.sample(901207, 0, kind, fault)
    path = tmp_path/"한쪽에두표.pdf"
    pages.create(path, ex)
    res = pipeline.process_file(str(path), ai_provider="off")
    pipeline.finish([res])
    stats = D.score(res, ex, "pdf")
    assert stats["all_sources"] and not stats["unsafe"], stats
    assert len({rec.record_id for rec in res.records}) == len(ex.data.rows)
    for i, rec in enumerate(res.records):
        if fault != "same" or kind == "stacked":
            assert rec.status == Status.REVIEW
        assert review.individual_title(rec) == (fault != "same")
        if i >= ex.affected:
            assert rec.row_source.page == 1 and rec.row_source.row > len(ex.tables[0])+1
            assert f"1쪽 {len(ex.tables[0])+2}행" in rec.workplace_source
            if fault != "same":
                assert any(f"1쪽 {len(ex.tables[0])+2}행" in q for q in rec.questions)
    last = res.records[-1]
    view = review.original_window(str(path), last, res.tables)
    assert last.net.source in view["positions"] and last.row_source in view["positions"]
    assert all(rec.employee.name not in str(view["rows"]) for rec in res.records[:-1])


@pytest.mark.parametrize("note", [
    "고른결노무법인 | 본 임금대장은 사업주가 제공한 근태자료를 기준으로 작성되었습니다.",
    "※ 본 급여대장은 세무대리인이 출력한 PDF입니다.",
])
def test_footer_mentions_of_the_ledger_are_not_section_titles(note):
    from jober_payroll.printed import titled_sections
    lines = [[{"text": word} for word in text.split()] for text in
             ["가상카페 급여대장", "성명 생년월일 기본급", "왕예진 2001-02-28 123", note]]
    assert titled_sections("합성.pdf", 1, lines, []) is None


@pytest.mark.parametrize("missing", [(0,), (1,), (0, 1)])
def test_never_inherit_first_title_when_same_page_headers_are_unclear(tmp_path, missing):
    from scripts import bench_page_sections as pages
    pytest.importorskip("reportlab")
    if not Path(os.environ.get("JOBER_TEST_FONT", r"C:\Windows\Fonts\malgun.ttf")).is_file():
        pytest.skip("한글 PDF 합성용 글꼴 필요")
    ex = pages.sample(901207, 0, "moved", "employer")
    for n in missing:
        ex.tables[n][0][1] = "불명"
    path = tmp_path/"일부열누락.pdf"
    pages.create(path, ex)
    result = pipeline.process_file(str(path), ai_provider="off")
    assert not result.records and any("회사별로" in e for e in result.errors)


def test_ignore_legacy_file_date_or_blanket_ack_for_mixed_titles(tmp_path):
    from types import SimpleNamespace
    path, res, ex = read(tmp_path, "docx", "repeat", "month")
    target = dict(file=res.file, sha=res.sha)
    recorded = SimpleNamespace(actions=[
        dict(op="set_pay_date", target=target, args={"value": "2027-04-12"}),
        dict(op="ack", target=target, args={"code": "doc_title"}),
    ], rules=[], profiles={})
    result = pipeline.process_file(path, store=recorded, ai_provider="off")
    pipeline.finish([result], store=recorded)
    assert D.score(result, ex, "docx")["all_sources"]
    assert all(r.status == Status.REVIEW and r.stale and not r.actions for r in result.records)


@pytest.mark.parametrize("fault", ["employer", "month", "same"])
def test_layout_ack_cannot_cross_different_titles_even_after_individual_title_review(tmp_path, fault):
    from types import SimpleNamespace
    path, res, ex = read(tmp_path, "hwpx", "twoline", fault)
    actions = []
    for r in res.records:
        for q in r.questions:
            if review.classify(q).code == "doc_title":
                actions.append(dict(id=len(actions), op="ack", target=dict(rid=r.record_id, sha=res.sha),
                                    args=dict(code="doc_title", question=q), reason="소속 대조", by="담당", at="시험"))
    actions.append(dict(id=len(actions), op="ack", target=dict(file=res.file, sha=res.sha),
                        args=dict(code="block_layout"), reason="모든 줄 대조", by="담당", at="시험"))
    saved = SimpleNamespace(actions=actions, rules=[], profiles={})
    result = pipeline.process_file(path, store=saved, ai_provider="off")
    pipeline.finish([result], store=saved)
    assert D.score(result, ex, "hwpx")["all_sources"]
    for r in result.records:
        if fault == "same":
            assert not r.stale and r.status == Status.CONFIRMED
        else:
            assert review.individual_title(r) and r.stale and r.status == Status.REVIEW
            assert [review.classify(q).code for q in r.questions] == ["block_layout"]
            assert len(r.actions) == 1 and r.actions[0]["args"]["code"] == "doc_title"


def test_section_missing_all_employees_keeps_other_sections_under_review(tmp_path):
    def truncate(ex):
        ex.tables[1] = ex.tables[1][:1]
    _, result, ex = read(tmp_path, "docx", "repeat", "same", change=truncate)
    assert len(result.records) == ex.affected
    assert all(r.status == Status.REVIEW and any(review.classify(q).code == "doc_section"
                                                for q in r.questions) for r in result.records)


@pytest.mark.parametrize("ext", ["pdf", "hwp", "hwpx", "docx", "doc"])
def test_truncated_documents_produce_no_payroll(tmp_path, ext):
    path = tmp_path / f"손상.{ext}"
    path.write_bytes(b"corrupt test document")
    res = pipeline.process_file(str(path), ai_provider="off")
    pipeline.finish([res])
    assert not res.records and res.errors


@pytest.mark.parametrize("flag,notice", [(2, "암호"), (4, "배포용")])
def test_protected_hwp_flag_only(tmp_path, flag, notice):
    """공개 더미의 복사본에 보호 표시만 붙여 본문 열기 전에 안내하는지 검사한다."""
    import olefile
    import shutil
    import struct
    source, = (D.ROOT/"tests/data/formats").glob("*.hwp")
    dest = tmp_path/"가상보호.hwp"
    shutil.copyfile(source, dest)
    with olefile.OleFileIO(str(dest), write_mode=True) as ole:
        header = bytearray(ole.openstream("FileHeader").read())
        struct.pack_into("<I", header, 36, flag | struct.unpack_from("<I", header, 36)[0])
        ole.write_stream("FileHeader", bytes(header))
    result = pipeline.process_file(str(dest), ai_provider="off")
    assert not result.records and any(notice in message for message in result.errors)


def test_password_protected_pdf_is_not_processed(tmp_path):
    import pymupdf
    target = tmp_path/"보호.pdf"
    with pymupdf.open() as doc:
        doc.new_page().insert_text((40, 40), "Private test")
        doc.save(target, encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="test-owner", user_pw="test-user")
    result = pipeline.process_file(str(target), ai_provider="off")
    assert not result.records and any("암호가 걸린 PDF" in e for e in result.errors)


def test_mixed_pdf_never_silently_drops_scanned_page(tmp_path, monkeypatch):
    from jober_payroll import grid
    from jober_payroll.ocr import OcrUnavailable
    import pymupdf
    path, _, _ = read(tmp_path, "pdf", "flat")
    dest = tmp_path/"스캔포함.pdf"
    with pymupdf.open(path) as doc:
        image = doc[0].get_pixmap(dpi=80).tobytes()
        page = doc.new_page()
        page.insert_image(page.rect, stream=image)
        doc.save(dest)

    def no_engine(*args):
        raise OcrUnavailable("시험용 OCR 미설치")

    monkeypatch.setattr("jober_payroll.ocr.read_words", no_engine)
    result = pipeline.process_file(str(dest), ai_provider="off")
    assert any(g.kind == "ocr" for g in grid.source_grids(str(dest)))
    assert result.records and all(r.status == Status.REVIEW for r in result.records)
    assert all(any(review.classify(q).code == "pdf_incomplete" for q in r.questions) for r in result.records)


def test_ocr_hints_require_consistent_headers_and_preserve_raw_text():
    from jober_payroll import grid, ocr
    from jober_payroll.schema import SourceRef
    raw = ["성명", "기본급", "소특세", "지급종액", "공제종액", "실지급액"]
    g = grid.Grid("picture.png", "p1", ncols=7, nrows=3, kind="ocr")
    for row, values in enumerate((raw, [*raw, "소득세"], ["소특세", "1,000"]), 1):
        for c, value in enumerate(values, 1):
            g.cells[row, c] = grid.Cell(value, SourceRef(g.file, page=1, row=row, col=c, raw_text=value))
    ocr.header_hints(g)
    assert g.get(1, 3) == "소득세" and g.cell(1, 3).ref.raw_text == "소특세"
    assert g.get(1, 5) == "공제총액" and g.get(2, 5) == "공제종액"
    assert g.get(3, 1) == "소특세" and g.get(3, 2) == "1,000"


def test_only_a_single_low_resolution_full_page_scan_uses_its_native_grid():
    from types import SimpleNamespace
    import pymupdf
    from jober_payroll.grid import _scan_resolution
    rect = pymupdf.Rect(0, 0, 842, 595)
    scan = dict(width=1053, height=744, bbox=tuple(rect))
    images = [scan]
    page = SimpleNamespace(rect=rect, rotation=0, get_image_info=lambda: images)
    assert _scan_resolution(page) == 90
    images.append(scan)
    assert _scan_resolution(page) is None
    images[:] = [dict(scan, bbox=(22, 0, 842, 595))]
    assert _scan_resolution(page) is None
    images[:] = [dict(scan, width=1755, height=1240)]
    assert _scan_resolution(page) is None


@pytest.mark.parametrize("complete", [False, True])
def test_scan_retry_uses_one_whole_page_only(tmp_path, monkeypatch, complete):
    from jober_payroll import grid
    from jober_payroll.schema import SourceRef
    import pymupdf
    path = tmp_path/"재판독.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.save(path)
    attempts = []

    def simulated(name, page, image, **kwargs):
        g = grid.Grid(name, "p1", ncols=7, nrows=2, kind="ocr")
        first = not attempts
        labels = ("누락" if first else "성명", "생년월일", "기본급", "소득세", "지급총액", "공제총액",
                  "실지급액" if complete or first else "불명")
        for c, label in enumerate(labels, 1):
            g.cells[1, c] = grid.Cell(label, SourceRef(name, page=1, row=1, col=c))
        g.cells[2, 3] = grid.Cell("10" if first else "20", SourceRef(name, page=1, row=2, col=3))
        attempts.append(g)
        return g

    monkeypatch.setattr(grid, "ocr_grid", simulated)
    actual = grid._scanned_page(path, path.name, 1)
    assert len(attempts) == 2
    assert actual is attempts[int(complete)]
    assert actual.get(2, 3) == ("20" if complete else "10")


@pytest.mark.parametrize("ext", ["tiff", "tif"])
def test_partial_tiff_cannot_accept_only_first_scan(tmp_path, monkeypatch, ext):
    from jober_payroll import grid
    from PIL import Image
    from jober_payroll.formats import load_docx
    original, _, _ = read(tmp_path, "docx", "flat")
    frame = load_docx(original)[0]
    frame.kind, frame.sheet = "ocr", "p1"
    from dataclasses import replace
    for pos, cell in list(frame.cells.items()):
        frame.cells[pos] = replace(cell, ref=replace(cell.ref, sheet="", page=1))
    path = tmp_path/("두쪽."+ext)
    Image.new("RGB", (100, 100), "black").save(path, save_all=True,
                                              append_images=[Image.new("RGB", (100, 100), "white")])
    monkeypatch.setattr(grid, "ocr_grid", lambda name, p, image: frame if p == 1 else grid.Grid(name, "p2", kind="ocr"))
    result = pipeline.process_file(str(path), ai_provider="off")
    pipeline.finish([result])
    assert result.records
    for rec in result.records:
        assert rec.status == Status.REVIEW
        assert {"pdf_incomplete", "ocr_scan"} <= {review.classify(q).code for q in rec.questions}
        assert any("p2에 빠진" in q for q in rec.questions)
