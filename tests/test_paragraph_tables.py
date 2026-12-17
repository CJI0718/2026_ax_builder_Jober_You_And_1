"""표를 그리지 않은 한글과 워드 문서도 성명과 항목 순서를 확인하고 검토용으로만 읽는다."""
import pytest

from jober_payroll import pipeline, review
from jober_payroll.schema import Status
from scripts import bench_paragraphs as P


@pytest.mark.parametrize("delimiter", P.DELIMITERS)
@pytest.mark.parametrize("format", ["docx", "hwpx"])
@pytest.mark.parametrize("fault", P.FAULTS)
def test_delimiters(tmp_path, format, delimiter, fault):
    ex, lines = P.sample(220407, 1, delimiter, fault)
    path = tmp_path/f"연습.{format}"
    P.create(path, lines)
    res = pipeline.process_file(str(path), ai_provider="off")
    pipeline.finish([res])
    if fault in ("broken", "changed"):
        assert not res.records and any("문단" in v for v in res.errors)
        return
    score = P.D.score(res, ex, format)
    assert score["located"] == score["target"] - int(fault == "net")
    assert not res.errors and all(r.status == Status.REVIEW for r in res.records)
    assert all(any(review.classify(q).code == "paragraph" for q in r.questions) for r in res.records)
    if fault == "pending":
        assert all(any(review.classify(q).code == "pending_adjustment" for q in r.questions) for r in res.records)
    who = res.records[1]
    window = review.original_window(str(path), who, res.tables)
    assert [row["location"] for row in window["rows"] if row["is_rec"]] == ["문단 4행"]
    assert who.gross.source in window["positions"]
    values = [c["v"] for row in window["rows"] for c in row["cells"]]
    assert who.employee.name in values
    assert all(r.employee.name not in values for r in res.records if r is not who)


def test_no_guessing_columns_from_spaces(tmp_path):
    _, lines = P.sample(220407, 2, "tabs", "normal")
    path = tmp_path/"급여.docx"
    P.create(path, [line.replace("\t", " ") for line in lines])
    result = pipeline.process_file(str(path), ai_provider="off")
    assert not result.records
