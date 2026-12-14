"""시간 표기를 근무일수와 구분하고 분·초를 정수 초 기준으로 대조한다."""
import datetime as dt
from decimal import Decimal
import re

from openpyxl import Workbook
import pytest

from jober_payroll import export, normalize, pipeline, review, verify
from jober_payroll.schema import Status


@pytest.mark.parametrize("value", ["１：２０", "1:20:00", "1시간 20분", "1h 20m", "80분", "1시간20분",
                                    dt.time(1, 20), dt.timedelta(minutes=80)])
def test_minute_values_and_labels(value):
    parsed = normalize.parse_hours(value, days=False)
    assert parsed.value == Decimal(4) / 3
    assert verify.hours_text(parsed.value) == "1시간 20분"


@pytest.mark.parametrize("bad", ["1:60", "12:00:61", "12:3:00", "1시간 60분", "2천원", "2일", "8원",
                                 "KRW 4", "4,0", "1h 73m", "-1", -0.5, True, dt.date(2026, 5, 4),
                                 dt.timedelta(seconds=-1), dt.time(1, 0, 0, 1)])
def test_bad_hours_do_not_become_numbers(bad):
    assert normalize.parse_hours(bad, days=False).value is None


def test_manual_review_uses_same_unit_as_selected_field():
    assert review.parse_hours("22일", days=True) == 22
    assert review.parse_hours("1시간 20분") == Decimal(4) / 3
    assert review.parse_hours("1:20") == Decimal(4) / 3
    assert verify.hours_text(Decimal("0.333")) == "0.333시간"
    assert verify.hours_text(normalize.parse_hours("0:01:30").value) == "1분 30초"
    assert verify.hours_text(normalize.parse_hours(dt.timedelta(hours=27, minutes=30)).value) == "27시간 30분"
    for value in ("3시간", "3:00", "90분"):
        with pytest.raises(ValueError):
            review.parse_hours(value, days=True)
    for value in ("4원", "4일", "401:00"):
        with pytest.raises(ValueError):
            review.parse_hours(value)


def _records(tmp_path, monkeypatch, raw, exact):
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")
    book = Workbook()
    ws = book.active
    ws.title = "명부"
    ws.append(["모의상점 급여대장 (귀속 2026-11, 지급일 2026-12-05)"])
    ws.append(["성명", "사번", "시급", "근로시간", "기본급", "야간근로시간", "야간근로수당",
               "소득세", "지급총액", "공제총액", "실지급액"])
    for i, name in enumerate(("이하늘", "김바다")):
        pay = exact - i
        ws.append([name, str(i+1), 12000, 160, 1920000, raw, pay, 30000, 1920000+pay, 30000, 1890000+pay])
    path = tmp_path / "시간.xlsx"
    book.save(path)
    book.close()
    res = pipeline.process_file(str(path))
    pipeline.finish([res])
    assert not res.errors and len(res.records) == 2
    return path, res


@pytest.mark.parametrize("raw,exact", [("0:02", 200), ("1시간 20분", 8000), ("10:05:00", 60500),
                                       (dt.timedelta(hours=26, minutes=5), 156500), (dt.time(0, 5), 500)])
def test_exact_minute_pay_and_one_won_short_are_distinguished(tmp_path, monkeypatch, raw, exact):
    path, res = _records(tmp_path, monkeypatch, raw, exact)
    ok, bad = res.records
    assert ok.status == Status.CONFIRMED and bad.status == Status.REVIEW
    assert all(c.ok for r in res.records for c in r.checks)
    assert ok.attendance["야간시간"].source.cell == "F3"
    assert next(i for i in ok.items if i.name_std == "야간근로수당").calc_basis
    assert not next(i for i in bad.items if i.name_std == "야간근로수당").calc_basis
    if isinstance(raw, dt.timedelta):
        w = review.original_window(str(path), ok, res.tables)
        assert any(c["v"] == "26:05:00" for row in w["rows"] for c in row["cells"])


def test_statement_displays_actual_duration_not_rounded_decimal(tmp_path, monkeypatch):
    _, res = _records(tmp_path, monkeypatch, "1:20", 8000)
    rec = res.records[0]
    html = export.statement_html(rec)
    assert "1.33시간" not in html and html.count("1시간 20분") >= 2
    if export._font():
        import pymupdf
        pdf = str(tmp_path / "time.pdf")
        assert export.write_statement_pdf(rec, pdf)
        with pymupdf.open(pdf) as doc:
            assert len(doc) == 1
            text = re.sub(r"\s+", "", doc[0].get_text())
            assert text.count("1시간20분") >= 2 and "1.33시간" not in text
