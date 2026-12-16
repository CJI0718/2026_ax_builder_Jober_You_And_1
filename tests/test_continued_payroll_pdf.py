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
