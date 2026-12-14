"""급여 비서의 월 지정, 취소 대상, 직원·월·발송 여부 검색."""
from copy import deepcopy
import json

import pytest

from test_delivery import company, payload
from mobile_form import press_confirm


def say(c, text):
    return c.post("/m/say", data={"text": text}, follow_redirects=False)


@pytest.mark.parametrize("query,cancel", [
    ("7월 예약 취소", "2026-07"), ("2026년 7월 발송 취소", "2026-07"),
    ("2026-07 보내지 마", "2026-07"), ("8월 멈춰", "2026-08"),
    ("멈춰", None), ("취소해 줘", None), ("9월 예약 취소", None), ("7월과 8월 멈춰", None),
    ("0월 취소", None), ("13월 예약 취소", None), ("2025년 7월 예약 취소", None),
    ("7월 발송을 취소하지 마", None), ("8월 취소됐어?", None),
])
def test_only_cancel_the_requested_month(company, query, cancel):
    run, mobile, c, recs = company
    mst = mobile.M()
    reserved = {p: {"wp": recs[0].workplace, "when": "2099-01-01T09:00", "batch": p}
                for p in ("2026-07", "2026-08")}
    mst.data["reserved"] = deepcopy(reserved)
    mst.save()
    assert say(c, query).status_code == 302
    if cancel:
        reserved.pop(cancel)
    assert mobile.M().data["reserved"] == reserved
    assert not run.read_log()


def test_reservation_replaced_after_opening_mobile_home(company):
    run, mobile, c, recs = company
    press_confirm(c, "2026-07", "reserve")
    with run.app.test_request_context("/m"):
        args = mobile.hero(mobile.M())["buttons"][0]["args"]
    mst = mobile.M()
    mst.data["reserved"]["2026-07"]["when"] = "2099-10-27T13:00"
    mst.save()
    c.post("/m/act", data={"action": "stop", "args": json.dumps(args)})
    assert mobile.M().data["reserved"] == mst.data["reserved"]
    say(c, "멈춰")
    assert not mobile.M().data["reserved"] and not run.read_log()


def test_month_request_accepts_year_and_does_not_fall_back_to_another_year(company):
    run, mobile, c, recs = company
    assert say(c, "2026-07 얼마?").location.endswith("/m/month/2026-07")
    assert say(c, "2026년 7월 보내줘").location.endswith("/m/confirm/2026-07")
    for query in ("2025년 7월 보내줘", "2027년 7월 얼마?", "0월 보내줘", "7월과 10월 보여줘"):
        response = say(c, query)
        assert "/m/month/" not in response.location and "/m/confirm/" not in response.location
    assert not run.read_log()


def test_month_employee_status_and_chat_match_pc_log(company):
    run, mobile, c, recs = company
    c.post("/send", data=payload(recs[0]))
    page = c.get("/m/month/2026-07")
    assert page.status_code == 200 and "1/5명 발송" in page.text
    assert page.text.count("명세서 보냄") == 1 and page.text.count("안 보냄") == 4
    assert f'/statement/{recs[0].record_id}' in page.text
    say(c, "7월 얼마?")
    text = mobile.M().data["messages"][-1]["text"]
    assert "1/5명 발송" in text and "아직 안 보냈어요" not in text


@pytest.mark.parametrize("q,expected", [
    ("2026-07", 5), ("202607", 5), ("2026.7", 5), ("2026년 7월", 5), ("2027년 7월", 0),
    ("2026년", 5), ("7월 보낸 명세서", 1), ("미발송", 4), ("안 보낸 명세서", 4), ("발송 완료", 1),
    ("확인 필요", 0), ("8월", 0), ("13월", 0), ("7월 8월", 0),
])
def test_archive_search_counts_current_statements(company, q, expected):
    run, mobile, c, recs = company
    c.post("/send", data=payload(recs[0]))
    page = c.get("/m/archive", query_string={"q": q})
    assert page.status_code == 200 and f"찾은 결과 {expected}건" in page.text
    assert "지우기" in page.text
    if expected == 1:
        assert recs[0].employee.name in page.text and recs[1].employee.name not in page.text

def test_relative_month_is_anchored_to_selected_payroll_not_computer_date(company):
    run, mobile, c, recs = company
    from jober_payroll.assistant import intent
    assert intent("지난달 얼마?", "2027-01") == {"do": "month", "year": "2026", "month": 12}
    assert intent("다음 달 명세서 보내줘", "2026-12") == {"do": "send", "year": "2027", "month": 1}
    assert intent("이 달 8월 예약 취소", "2026-07")["do"] == "ambiguous"
    assert say(c, "이번 달 얼마야?").location.endswith("/m/month/2026-07")
    assert "/m/month/" not in say(c, "지난달 얼마였어?").location
    assert "해당 월 급여대장이 없어요" in mobile.M().data["messages"][-1]["text"]


def test_same_month_in_two_years_needs_year_to_cancel(company):
    run, mobile, c, recs = company
    mst = mobile.M()
    mst.data["reserved"] = {p: {"wp": recs[0].workplace, "when": "2099-11-01T09:00", "batch": p}
                            for p in ("2026-07", "2027-07")}
    mst.save()
    say(c, "7월 명세서 예약 취소")
    assert len(mobile.M().data["reserved"]) == 2
    say(c, "2026년 7월 예약 취소")
    assert list(mobile.M().data["reserved"]) == ["2027-07"] and not run.read_log()
