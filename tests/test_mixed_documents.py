"""워드·한글의 표 안의 표, 문단으로 이어진 대장, 뒷표의 누락 경고."""
import pytest

from jober_payroll import pipeline, review
from jober_payroll.schema import Status
from scripts import bench_mixed_documents as M


@pytest.mark.parametrize("ext", ["docx", "hwpx"])
@pytest.mark.parametrize("kind", M.KINDS)
def test_partial_document_never_marks_front_complete(tmp_path, ext, kind):
    ex = M.sample(311907, 0, kind)
    path = tmp_path / f"혼합.{ext}"
    M.create(path, ex, kind)
    res = pipeline.process_file(str(path), ai_provider="off")
    pipeline.finish([res])
    assert not res.errors and len(res.records) == len(ex.data.rows)
    score = M.D.score(res, ex, ext)
    if kind == "contact":
        assert score["all_sources"] and score["confirmed"] == len(res.records)
        return
    assert all(rec.status == Status.REVIEW for rec in res.records)
    code = "doc_incomplete" if kind == "cut" else "mixed_doc"
    assert all(any(review.classify(q).code == code for q in r.questions) for r in res.records)
    if kind == "cut":
        assert score["correct"] == ex.affected
        assert code not in review.ACKABLE
        return
    assert score["all_sources"]
    second = res.records[ex.affected]
    assert review.source_span(second) == ("표2 안쪽 2행" if kind == "nested" else "문단 3행")
    for rec in res.records:
        window = review.original_window(str(path), rec, res.tables)
        assert rec.row_source in window["positions"]
        if rec is second:
            header = "표2 안쪽 1행" if kind == "nested" else "문단 2행"
            assert header in [row["location"] for row in window["rows"] if not row["is_rec"]]
        assert all(a.source in window["positions"] for a in [rec.gross, rec.net, rec.deduction_total])
        visible = {c["v"] for row in window["rows"] for c in row["cells"]}
        assert rec.employee.name in visible and "기본급" in visible
        assert not any(other.employee.name in visible for other in res.records if rec is not other)


def test_ambiguous_nested_document_requests_unwrapped_copy(tmp_path):
    from docx import Document
    ex = M.sample(311907, 0, "nested")
    path = tmp_path/"여러표.docx"
    M.create(path, ex, "nested")
    doc = Document(path)
    doc.tables[-1].cell(0, 0).add_table(rows=2, cols=2)
    doc.save(path)
    res = pipeline.process_file(str(path), ai_provider="off")
    assert not res.records and any("겹친 표" in msg for msg in res.errors)
