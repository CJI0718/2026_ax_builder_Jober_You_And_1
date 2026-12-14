"""월을 임의로 지급일에서 가져오지 않고 실제 제목으로 대조한다."""
import random

import openpyxl
import pytest

from jober_payroll import context, context_trials as trials, pipeline, review
from jober_payroll.schema import Status


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")


def test_original_context_survives_rule_and_scripted_layouts(tmp_path):
    runs = list(trials.run(tmp_path, 31902, 2))
    assert len(runs) == len(trials.CASES) * 2 * 3
    for row in runs:
        assert row["target"] == row["read"] and not row["exceptions"] and not row["wrong_confirmed"], row
        if row["scenario"] in trials.CLEAR:
            assert row["exact"] == row["target"] and row["blocked"] == 0, row
        else:
            assert row["target"] == row["blocked"] and not row["confirmed"], row
        if row["mode"] != "rule":
            assert not row["confirmed"], row


@pytest.mark.parametrize("text", ["2027년 1월 지급분", "작성일 2027년 1월 3일",
                                 "2027년 1월 5일 지급", "출력일자: 2027년 1월 20일"])
def test_payment_and_print_date_are_not_the_earning_month(text):
    assert context.find_period([("제목", text)])[0] is None
    assert context.find_period([("제목", text), ("제목", "2026년 12월 귀속")])[0] == "2026-12"


def test_same_title_repeated_and_invalid_date():
    texts = [("1행", "회사명: 가상카페 | 귀속 2026년 12월 | 지급일 2027년 1월 5일"),
             ("2행", "상호：가상카페 [귀속월: 202612] [지급일자: 20270105]")]
    assert context.find_workplace(texts, "다른회사.xlsx")[0] == "가상카페"
    assert context.find_period(texts)[0] == "2026-12"
    assert context.find_pay_date(texts)[0] == "2027-01-05"
    assert context.find_pay_date([("제목", "지급일 2026-02-29"), *texts])[0] is None
    assert context.find_period([("제목", "귀속월 202613"), *texts])[0] is None


def test_pay_date_does_not_supply_the_earning_year():
    for text in ("12월분 (2027. 1. 5 지급)", "12월 급여 지급일: 20270105", "작성일 2027년 1월 6일 12월분"):
        period, _, assumed = context.find_period([("제목", text)], default_year=2026)
        assert (period, assumed) == ("2026-12", True)
        assert context.find_period([("제목", text), ("파일명", "카페 급여 2026.xlsx")], 2025)[0] == "2026-12"
    for text in ("2026년 11월 지급대장", "2026년 11월 지급일 2026-12-01", "2026년 12월 귀속연월 2026-11"):
        assert context.find_period([("제목", text)])[0] == "2026-11"


def test_unrelated_date_is_not_used_for_payment():
    for text in ("급여일 미정 작성일 2027년 1월 3일", "(2027.1.3 작성)", "출력일: 2027/1/3 지급일 미정"):
        assert context.find_pay_date([("제목", text)])[0] is None
    for text in ("지급일: 11/25(수)", "11/25 지급", "급여일: 11/25/2026"):
        assert context.find_pay_date([("제목", text)])[0] == "2026-11-25"


@pytest.mark.parametrize("scenario,op,code,value", [
    ("귀속월 충돌", "set_period", "period", "2026-12"),
    ("지급일 충돌", "set_pay_date", "pay_date", "2027-01-04"),
    ("회사명 충돌", "set_workplace", "workplace", "확인한업체")])
def test_conflict_remains_unset_until_a_human_selects_a_value(tmp_path, scenario, op, code, value):
    from jober_payroll.workbook_trials import case
    path = tmp_path / "대장.xlsx"
    data = case(random.Random(13), 13)
    trials.make(path, data, 0, scenario, False, random.Random(35))
    store = review.Store(str(tmp_path / "review"))
    res = pipeline.process_file(str(path), store)
    pipeline.finish([res], store)
    rec = res.records[0]
    assert rec.status == Status.REVIEW
    assert any("근거가 서로 다름" in q and review.classify(q).code == code for q in rec.questions)
    assert not getattr(rec, code) or getattr(rec, code).startswith("(")
    store.add_action(op, {"rid": rec.record_id}, {"value": value}, "담당자", "확정 원본 대조")
    res = pipeline.process_file(str(path), store)
    pipeline.finish([res], store)
    assert getattr(res.records[0], code) == value
    assert res.records[0].status == Status.CONFIRMED
    assert all(r.status == Status.REVIEW for r in res.records[1:])


@pytest.mark.parametrize("split", [False, True])
def test_two_payment_blocks_keep_their_own_dates(tmp_path, split):
    path = tmp_path / "가상카페 급여 2026.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["회사명: 가상카페"])
    for m in [10, 11]:
        ws.append([])
        if split:
            ws.append(["귀속월", f"2026-{m}", "지급일자", f"2026-{m + 1}-10"])
        else:
            ws.append([f"{m}월분 (2026. {m + 1}. 10 지급)"])
        ws.append(["성명", "생년월일", "기본급", "지급총액", "소득세", "공제총액", "실지급액"])
        ws.append(["김가람", "1993-01-02", 2300000, 2300000, 100000, 100000, 2200000])
    wb.save(path)
    wb.close()
    res = pipeline.process_file(str(path))
    assert [(r.period, r.pay_date, r.workplace) for r in res.records] == [
        ("2026-10", "2026-11-10", "가상카페"), ("2026-11", "2026-12-10", "가상카페")]
