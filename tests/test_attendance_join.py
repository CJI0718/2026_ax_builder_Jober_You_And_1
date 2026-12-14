import datetime as dt

from openpyxl import Workbook, load_workbook
import pytest

from jober_payroll import pipeline, review
from jober_payroll.llm import challenge
from jober_payroll.schema import Status


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")


def payroll(book, ym="2026-11", company="가상카페", name="김라윤", hours=None):
    sheet = book.create_sheet(f"{company} {ym}")
    sheet.append([f"{company} 급여대장 (귀속 {ym}, 지급일 {ym}-25)"])
    sheet.append(["성명", "사번", "생년월일", "기본급", "소득세", "지급총액", "공제총액", "실지급액", "근로시간"])
    sheet.append([name, "E012", "1999-05-14", 2500000, 50000, 2500000, 50000, 2450000, hours])
    return sheet


def times(book, month="11월", code="E012", birth="990514", title="", name="김라윤"):
    sheet = book.create_sheet("근태표")
    if title:
        sheet.append([title])
    sheet.append(["직원명", "사원번호", "생년월일", "귀속월", "총근로시간", "근무일수"])
    sheet.append([name, code, birth, month, "174:30", "22일"])
    return sheet


def read(book, tmp_path):
    path = tmp_path / "합성근태.xlsx"
    book.save(path)
    book.close()
    result = pipeline.process_file(str(path))
    pipeline.finish([result])
    assert not result.errors and result.records and result.aux, result.skipped
    return result


@pytest.fixture
def book():
    wb = Workbook()
    wb.remove(wb.active)
    return wb


@pytest.mark.parametrize("month", ["2026년 11월", 202611, dt.date(2026, 11, 7), "2026.11", "11월분", 11])
def test_dates_and_exact_sources(month, book, tmp_path):
    payroll(book)
    times(book, month)
    rec, = read(book, tmp_path).records
    assert rec.attendance["근로시간"].value == 174.5
    src = rec.attendance["근로시간"].source
    assert (src.sheet, src.row, src.col) == ("근태표", 2, 5)
    assert rec.attendance["근무일수"].value == 22


@pytest.mark.parametrize("wrong", [
    {"month": "지난달"}, {"month": None}, {"month": "2025-11"}, {"month": "12월"},
    {"title": "2025년 11월 근태"}, {"title": "2026년 10월 근태"}, {"title": "사업장명: 별빛상점"},
])
def test_unsupported_or_conflicting_dates_and_company(wrong, book, tmp_path):
    payroll(book)
    times(book, **wrong)
    rec, = read(book, tmp_path).records
    assert not rec.attendance


@pytest.mark.parametrize("wrong", [{"code": "E099"}, {"birth": "990515"}, {"birth": "2000-02-31"},
                                   {"name": "E404 김라윤"}])
def test_conflicting_person_goes_to_the_agency(wrong, book, tmp_path):
    payroll(book)
    times(book, **wrong)
    rec, = read(book, tmp_path).records
    assert not rec.attendance and rec.status == Status.REVIEW
    kind = next(review.classify(q) for q in rec.questions if "근태 보조" in q)
    assert kind.code == "attendance_conflict" and kind.form == "none" and kind.owner == review.OWNER_OFFICE


def test_no_fallback_to_visible_name_when_id_is_hidden(book, tmp_path):
    payroll(book)
    aux = times(book, code="E099")
    aux.column_dimensions["B"].hidden = True
    result = read(book, tmp_path)
    assert not result.records[0].attendance
    assert "숨긴" in " ".join(result.skipped)


def test_same_name_and_month_in_two_years(book, tmp_path):
    payroll(book, "2025-11")
    payroll(book, "2026-11")
    times(book, "2026-11")
    old, new = read(book, tmp_path).records
    assert not old.attendance and "근로시간" in new.attendance


def test_undated_sheet_cannot_fill_two_months(book, tmp_path):
    payroll(book, "2026-09")
    payroll(book, "2026-10")
    aux = times(book)
    aux.delete_cols(4)
    assert all(not rec.attendance for rec in read(book, tmp_path).records)


def test_no_first_sheet_wins_or_conflicting_time_override(book, tmp_path):
    payroll(book, hours=171)
    times(book)
    rec, = read(book, tmp_path).records
    assert list(rec.attendance) == ["근로시간"] and rec.attendance["근로시간"].value == 171
    assert any("근로시간 값이 달라" in q for q in rec.questions)


def test_two_auxiliary_sheets_require_review(book, tmp_path):
    payroll(book)
    times(book)
    times(book)["E2"] = 155
    rec, = read(book, tmp_path).records
    assert not rec.attendance and any("근태가 여러 행" in q for q in rec.questions)


def test_same_name_in_payroll_cannot_be_joined(book, tmp_path):
    sheet = payroll(book)
    sheet.append(["김라윤", "E067", "1996-05-10", 2200000, 40000, 2200000, 40000, 2160000])
    times(book)
    result = read(book, tmp_path)
    assert len(result.records) == 2 and all(not rec.attendance for rec in result.records)


def test_no_company_hint_in_multi_company_workbook(book, tmp_path):
    payroll(book)
    payroll(book, company="별빛상점", name="신수빈")
    times(book)
    result = read(book, tmp_path)
    assert len(result.records) == 2 and all(not rec.attendance for rec in result.records)


def test_legend_recovery_joins_auxiliary_only_after_staff_are_known(tmp_path):
    path = next(p for p, d in challenge.make(str(tmp_path)) if d.startswith("C2"))
    book = load_workbook(path)
    name, birth = book.active["A3"].value, book.active["B3"].value
    times(book, "2026-11", name=name, birth=birth, code=None)
    result = read(book, tmp_path)
    assert len(result.records) == 5
    assert result.records[0].attendance["근로시간"].source.sheet == "근태표"
    assert not any(rec.attendance for rec in result.records[1:])


def test_review_points_to_exact_original_time_in_other_sheet(book, tmp_path):
    payroll(book)
    times(book)
    result = read(book, tmp_path)
    rec, = result.records
    win = review.original_window(str(tmp_path / "합성근태.xlsx"), rec, result.tables)
    aux = win["aux"]
    assert (aux["sheet"], aux["name"], aux["row"]) == ("근태표", rec.employee.name, 2)
    assert win["positions"][rec.attendance["근로시간"].source] == "att-2-5"
    assert [(c["col"], c["v"]) for c in aux["cells"]] == [("E", "174:30"), ("F", "22일")]
