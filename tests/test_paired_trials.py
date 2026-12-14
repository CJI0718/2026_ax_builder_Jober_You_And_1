"""한 셀에 합쳐 적은 두세 항목의 순서와 오독 방지."""
import random

import openpyxl
import pytest

from jober_payroll import context, paired_trials as trials, pipeline
from jober_payroll.llm import layout, views
from jober_payroll.schema import Status
from jober_payroll.verify import verify_all


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")


def test_scrambled_parts_and_headers_with_equal_sums(tmp_path):
    rows = list(trials.run(tmp_path, 15739, 4))
    assert len(rows) == 4 * len(trials.CASES) * 3
    for row in rows:
        assert row["read"] == row["exact"] == row["target"], row
        assert not row["exceptions"] and not row["confirmed"]


@pytest.mark.parametrize("defect", ["금액 초과", "금액 누락", "검산 불일치", "합계 오류"])
def test_invalid_block_never_released(tmp_path, defect):
    path = tmp_path / "예시.xlsx"
    _, spec, truth, _ = trials.make(path, random.Random(562), 0, "세 값", defect=defect)
    result = pipeline.process_file(str(path))
    pipeline.finish([result])
    assert not result.errors
    assert not any(r.status == Status.CONFIRMED for r in result.records)
    if defect == "합계 오류":
        assert len(result.records) == len(truth)
        assert all(any("직원 금액 합이 다름" in q for q in r.questions) for r in result.records)
    else:
        assert not any(r.layout == "한 칸 여러 금액" for r in result.records)
    model = layout.apply(spec, views.views(str(path)))
    verify_all(model.records)
    assert model.records and all(r.status == Status.REVIEW for r in model.records)


@pytest.mark.parametrize("defect", ["숨김", "중복사번", "수식", "누락", "추가 항목", "알 수 없는 항목", "소계 아래 직원"])
def test_no_guess_when_repetition_or_evidence_breaks(tmp_path, defect):
    from jober_payroll.patterns import _paired

    path = tmp_path / "확인.xlsx"
    _, spec, rows, origin = trials.make(path, random.Random(781), 0, "줄바꿈")
    book = openpyxl.load_workbook(path)
    ws = book.active
    top = min(rows)
    dr, c = origin["소득세"]
    if defect == "숨김":
        ws.row_dimensions[top + dr].hidden = True
    elif defect == "중복사번":
        ws.cell(top + spec["block_height"], origin["사번"][1]).value = rows[top]["사번"]
    elif defect == "수식":
        ws.cell(top + dr, c).value = "=1+2"
    elif defect == "누락":
        ws.cell(top + dr, c).value = None
    elif defect == "추가 항목":
        ws.cell(top + dr, 13, 10000)
    elif defect == "알 수 없는 항목":
        ws.cell(top + dr - spec["block_height"], c).value = "소득세 / 추정공제"
    elif defect == "소계 아래 직원":
        ws.cell(ws.max_row + 1, origin["성명"][1], "홍길동")
    book.save(path)
    v = views.views(str(path))
    vid = spec["views"][0]
    assert not _paired(v[vid], vid)


@pytest.mark.parametrize("company", ["(주)산들", "(유)봄날", "한빛(주)", "본사 (강북 지점)"])
def test_company_name_keeps_corporate_form(company):
    source = f"사업장: {company} (000-12-34567)"
    name, evidence = context.find_workplace([("A1", source)], "사무소.xlsx")
    assert evidence.startswith("A1") and name == company
    assert not context.missing_workplace(name)
    assert context.missing_workplace("(사업장명 확인 필요)")
    other, conflict = context.find_workplace([("A1", source), ("A2", source.replace("000-", "111-"))], "사무소.xlsx")
    assert context.missing_workplace(other) and "서로 다름" in conflict
