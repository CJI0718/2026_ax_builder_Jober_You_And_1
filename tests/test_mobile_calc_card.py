"""모바일 계산 근거 일괄 검토. 팀 합성 대장과 임시 보관함만 쓴다."""
import io
import json

import pytest
from test_delivery import company, ROOT
from jober_payroll.schema import Status


@pytest.fixture
def mixed(company):
    run, mobile, client, previous = company
    path = next((ROOT/"data/test_ongi_20261215/메일첨부용").glob("03_*"), None)
    if not path:
        pytest.skip("팀 합성 대장 없음")
    client.post("/upload", data={"file":(io.BytesIO(path.read_bytes()),path.name)})
    group = [rec for _, rec in run.STATE["index"].values() if mobile._calc_only(rec)]
    assert len(group) == 4
    wp, period = group[0].workplace, group[0].period
    state = mobile.M()
    state.profile["company"] = wp
    state.profile["roster"] = []
    assert mobile.calc_card(state, wp, period, mobile.company_recs(wp, period))
    msg = state.data["messages"][-1]
    state.save()
    return run, mobile, client, group, msg


def form(msg, action):
    chip = next(c for c in msg["chips"] if c["action"] == action)
    return dict(action=action, mid=msg["id"], args=json.dumps(chip["args"]), label=chip["label"])


@pytest.mark.parametrize("action", ["send_anyway", "ask_office_many"])
def test_group_is_versioned_and_not_applied_twice(mixed, action):
    run, mobile, client, group, msg = mixed
    body = form(msg, action)
    assert mobile._live_q(mobile.M(),msg)
    assert "바로 발송되지 않아요" in msg["text"]
    response = client.post("/m/act",data=body)
    assert response.status_code == 302
    after = [run.STATE["index"][r.record_id][1] for r in group]
    assert all(r.net.value == old.net.value for r,old in zip(after,group))
    if action == "send_anyway":
        assert all(r.status == Status.CONFIRMED and r.confirmed_by == run.RV.WAIVED_BY for r in after)
        assert not mobile.M().data.get("asked")
    else:
        assert all(r.status == Status.REVIEW and r.escalated for r in after)
        assert len(mobile.M().data["asked"]) == len(group)
    assert not mobile._live_q(mobile.M(),msg)
    previous = [run._review_revision(r) for r in after]
    assert client.post("/m/act", data=body).status_code == 302
    assert previous == [run._review_revision(run.STATE["index"][r.record_id][1]) for r in after]
    assert not mobile.M().data["sent"]


@pytest.mark.parametrize("fault", ["changed", "other_month", "no_card", "no_revision", "sent", "new_alert"])
def test_changed_group_stays_held(mixed, fault):
    run, mobile, client, group, msg = mixed
    state = mobile.M()
    body = form(msg, "send_anyway")
    if fault == "changed":
        group[-1].questions.append("실지급액과 다름")
    if fault == "no_card":
        del body["mid"]
    if fault in ("other_month","no_revision"):
        args = json.loads(body["args"])
        if fault == "other_month":
            args["period"] = "2030-09"
        else:
            del args["revision"]
        body["args"] = json.dumps(args)
    if fault == "sent":
        state.data["sent"][group[0].period] = {"when":"2027-04-03"}
    if fault == "new_alert":
        state.data.setdefault("alerts", {})[group[0].period] = {"items":[dict(state="asked",rid=group[0].record_id)]}
    state.save()
    assert client.post("/m/act",data=body).status_code == 302
    assert all(run.STATE["index"][r.record_id][1].status == Status.REVIEW for r in group)


@pytest.mark.parametrize("action", ["send_anyway", "ask_office_many"])
def test_do_not_report_failed_writes_as_success(mixed, action, monkeypatch):
    run, mobile, client, group, msg = mixed
    monkeypatch.setattr(mobile, "_save_review",lambda *a,**kw:False)
    assert client.post("/m/act",data=form(msg,action)).status_code == 302
    state = mobile.M()
    assert not state.data.get("asked") and not state.data["sent"]
    assert any("0명까지 처리" in m["text"] for m in state.data["messages"])
    assert all(run.STATE["index"][r.record_id][1].status == Status.REVIEW for r in group)
