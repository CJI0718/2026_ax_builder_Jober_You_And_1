"""영문 사원정보와 한글 열 제목, 요약표를 교차 대조한다."""
import random

import openpyxl
import pytest

from jober_payroll import bilingual_trials as trials, context, pipeline, review
from jober_payroll.schema import Status


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")


@pytest.mark.parametrize("scenario", trials.NORMAL + trials.CONFLICT)
def test_employee_details_and_injected_swaps(tmp_path, scenario):
    path = tmp_path / "05_ERP_시연.xlsx"
    case = trials.make(path, random.Random(123), 13, scenario)
    for mode in ("rule", "cascade", "react"):
        row = trials.measure(tmp_path, path, case, scenario, mode)
        assert row["target"] == row["read"] > 0
        assert not row["wrong_confirmed"] and not row["exceptions"]
        if scenario in trials.CONFLICT:
            assert row["blocked"] == row["target"] and not row["confirmed"]
        else:
            assert row["exact"] == row["target"], row
            if mode != "rule" or "요약" in scenario:
                assert not row["confirmed"]


@pytest.mark.parametrize("defect", ["숨김", "누락", "부서", "월", "지급일", "중복", "인원열 숨김"])
def test_do_not_take_erp_vendor_or_unverified_entity(tmp_path, defect):
    path = tmp_path / "05_ERP_영문급여대장.xlsx"
    trials.make(path, random.Random(32), 1, "앞 요약")
    wb = openpyxl.load_workbook(path)
    sheet = wb["Summary"]
    if defect == "숨김":
        sheet.sheet_state = "hidden"
    elif defect == "누락":
        wb.remove(sheet)
    elif defect == "부서":
        sheet["A4"] = "CC-999"
    elif defect == "월":
        sheet["A1"] = "MONTHLY PAYROLL SUMMARY (2023-01)"
    elif defect == "지급일":
        sheet["A2"] = f"Entity: {trials.COMPANY} | Pay Date: 2023-05-10"
    elif defect == "인원열 숨김":
        sheet.column_dimensions["B"].hidden = True
    else:
        wb.copy_worksheet(sheet)
    wb.save(path)
    wb.close()
    result = pipeline.process_file(str(path))
    assert not result.errors and result.records
    for r in result.records:
        assert context.missing_workplace(r.workplace) and r.status == Status.REVIEW
        assert "workplace" in {review.classify(q).code for q in r.questions}


@pytest.mark.parametrize("date_label", ["Pay Date", "Payment Date"])
def test_date_is_not_attribution(date_label):
    title = context.title_fields(["Legal Entity", "Demo Korea", date_label, "2027-01-10", "Currency", "KRW"])
    source = [("제목", title)]
    assert context.find_workplace(source, "")[0] == "Demo Korea"
    assert context.find_pay_date(source)[0] == "2027-01-10"
    assert context.find_period(source)[0] is None
    assert context.find_period(source + [("제목", "Payroll Month: 2026-12")])[0] == "2026-12"
    assert context.find_period([("제목", "Attribution: 2026-13")])[0] is None
    assert context.find_pay_date([("제목", "Last Payment Date: 2026-11-25")])[0] is None
    assert context.find_unit(source + [("제목", "단위: 천원")])[1].startswith("금액 단위 표기가 서로 다름")


def test_original_conflict_requires_corrected_header(tmp_path):
    path = tmp_path / "급여.xlsx"
    trials.make(path, random.Random(12), 0, "보험 뒤바뀜")
    result = pipeline.process_file(str(path))
    assert result.records
    for r in result.records:
        assert any(review.classify(q).code == "translation_conflict" and review.classify(q).form == "none"
                   for q in r.questions)
