"""예약 후 읽지 못한 파일이 도착한 경우. 전화·메일·메시지를 실제로 보내지 않는다."""
from copy import deepcopy
import json

import pytest

from mobile_form import alert_data, press_confirm, revision
from test_mobile_dispute_revision import env

PERIOD = "2026-07"
WP = "데모카페"
ASK = "/m/ask/" + PERIOD + "/_all"


@pytest.fixture
def ready(env, monkeypatch):
    run, mobile, c = env
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setattr(run, "PRELOAD_SAMPLES", False)
    monkeypatch.setattr(run, "STATE", dict(processed_at=None, results={}, index={}, paths={}))
    c.get("/m")
    c.post("/m/try")
    return env


def arrival(run, mobile, title="수정대장.pdf"):
    mst = mobile.M()
    with run.app.test_request_context("/m"):
        mobile.unread_file(mst, [title], "시연사무소", "첨부 파일을 확인해 주세요.")
    mst.save()
    return mst


def draft(c):
    page = c.get(ASK)
    assert page.status_code == 200 and "수정대장.pdf" in page.text
    return {"revision": revision(page.text), "body": "가상 첨부 확인", "subject": "확인 부탁드립니다."}


def test_unread_cancels_reservation_even_after_ack(ready):
    run, mobile, c = ready
    press_confirm(c, PERIOD, "reserve")
    before = mobile.M().data
    assert PERIOD in before["reserved"] and PERIOD in before["scheduled"]
    state = arrival(run, mobile)
    assert PERIOD not in state.data["scheduled"] and PERIOD not in state.data["reserved"]
    assert "예약을 취소" in state.data["messages"][-1]["text"]
    c.post("/m/act", data=alert_data(c.get("/m").text))
    state = mobile.M()
    assert not mobile.open_alerts(state, PERIOD)
    assert not mobile.fire_reservations(state, force=True)
    assert not run.read_log() and not state.data["reserved"]
    press_confirm(c, PERIOD, "reserve")
    state = mobile.M()
    with run.app.test_request_context("/m"):
        assert mobile.fire_reservations(state, force=True) == 5


def test_same_name_is_new_evidence_and_old_form_is_stale(ready):
    run, mobile, c = ready
    arrival(run, mobile)
    stale = alert_data(c.get("/m").text)
    old_draft = draft(c)
    assert "수정대장.pdf" in c.get(ASK).text
    c.post("/m/act", data=stale)
    assert not mobile.open_alerts(mobile.M(), PERIOD)
    arrival(run, mobile)
    assert len(mobile.open_alerts(mobile.M(), PERIOD)) == 1
    c.post("/m/act", data=stale)
    assert len(mobile.open_alerts(mobile.M(), PERIOD)) == 1
    assert c.post(ASK, data=old_draft).status_code == 409
    assert not run.STORE.data["inquiries"] and not run.read_log()
    assert "읽지 못한 파일" in c.get("/m/confirm/" + PERIOD).text


def test_earlier_screen_cannot_approve_another_attachment(ready):
    run, mobile, c = ready
    arrival(run, mobile)
    stale = alert_data(c.get("/m").text)
    for i in range(6):
        arrival(run, mobile, f"미확인{i}.xlsx")
    c.post("/m/act", data=stale)
    home = c.get("/m").text
    assert "미확인5.xlsx" in home
    assert len(mobile.open_alerts(mobile.M(), PERIOD)) == 7
    assert "확인은 위 7건에만 적용" in home
    c.post("/m/act", data=alert_data(home))
    assert not mobile.open_alerts(mobile.M(), PERIOD)
    assert not run.read_log()


def test_draft_checks_receiver_and_saves_once(ready):
    run, mobile, c = ready
    arrival(run, mobile)
    form = draft(c)
    st = mobile.M()
    st.profile["contacts"] = [{"role": "세무사", "office": "시연사무소", "person": "담당자",
                               "phone": "", "email": "demo@example.test"}]
    st.save()
    assert c.post(ASK, data=form).status_code == 409
    assert not run.STORE.data["inquiries"]
    latest = dict(draft(c), office="시연사무소")
    assert c.post(ASK, data=dict(latest, body="  ")).status_code == 400
    assert c.post(ASK, data=latest).status_code == 302
    assert c.post(ASK, data=latest).status_code == 409
    assert len(run.STORE.data["inquiries"]) == 1
    inquiry = run.STORE.data["inquiries"][0]
    assert inquiry["to"] == "시연사무소" and inquiry["revision"] == latest["revision"]
    accept = alert_data(c.get("/m").text, "alert_ok")
    state = arrival(run, mobile)
    assert mobile.waiting(state)[0]["to"] == "시연사무소"
    c.post("/m/act", data=accept)
    assert [x["state"] for x in mobile.open_alerts(mobile.M(), PERIOD)] == ["new"]
    assert not run.read_log()


def test_inbox_is_checked_before_due_time_on_home(ready, monkeypatch):
    run, mobile, c = ready
    press_confirm(c, PERIOD, "reserve")
    mst = mobile.M()
    mst.data["reserved"][PERIOD]["when"] = "2020-01-02T01:00"
    mst.save()

    def fake_check(state, *args):
        mobile.unread_file(state, ["수정대장.pdf"], "시연사무소", "새 첨부")
        state.save()

    monkeypatch.setattr(mobile, "auto_check", fake_check)
    c.get("/m")
    assert not mobile.M().data["reserved"] and not run.read_log()


def test_alert_after_original_send_blocks_even_a_correction(ready):
    run, mobile, c = ready
    press_confirm(c, PERIOD, "now")
    mst = arrival(run, mobile)
    r = run._co_records(WP, PERIOD)[0][1]
    only = [mobile._vkey(PERIOD, r.employee)]
    assert "읽지 못한" in mobile._recipients(mst, WP, PERIOD, only)[1]
    c.post(ASK, data=draft(c))
    assert "작성처 답변 대기" in c.get("/m").text
    assert len(run.read_log()) == 5


def test_hidden_roster_write_and_missing_version_are_rejected(ready):
    run, mobile, c = ready
    mst = mobile.M()
    rec = run._co_records(WP, PERIOD)[0][1]
    origin = deepcopy(mst.profile["roster"])
    mst.data["alerts"][PERIOD]["items"] = [dict(code="new", title="신규", detail="", roster=True,
                                                rid=rec.record_id, state="new")]
    mst.save()
    c.post("/m/act", data={"action": "alerts_ok", "args": json.dumps({"period": PERIOD})})
    assert mobile.open_alerts(mobile.M(), PERIOD)
    c.post("/m/act", data=alert_data(c.get("/m").text))
    assert not mobile.open_alerts(mobile.M(), PERIOD)
    assert mobile.M().profile["roster"] == origin


def test_changed_amount_reopens_review_but_same_amount_preserves_reply(ready):
    _, mobile, _ = ready
    old = dict(code="net", detail="100원 → 200원", title="급여 증감", state="asked", to="시연사무소", asked_at="12월")
    unchanged = dict(code="net", detail=old["detail"], title=old["title"])
    assert not mobile.AR.combine([old], [unchanged]) and unchanged == old
    other = dict(code="net", detail="100원 → 201원", title=old["title"])
    assert mobile.AR.combine([old], [other]) == [other]
    assert other["state"] == "new" and "to" not in other
