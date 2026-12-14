"""과거 화면의 시연 버튼과 금액 검토 답변을 새 자료에 재사용하지 않는다."""
import json
import re

import pytest
from test_delivery import company
from jober_payroll.schema import Status


def _next(mobile, client):
    mst = mobile.M()
    mst.data["demo_next"] = 1
    mst.save()
    html = client.get("/m").text
    tokens = re.findall(r'name="action" value="next_mail">\s*<input type="hidden" name="demo_revision" value="(\w+)"', html)
    assert tokens and len(set(tokens)) == 1
    return {"action": "next_mail", "demo_revision": tokens[0]}


def _open_august(mobile, client, rule="on"):
    form = _next(mobile, client)
    response = client.post("/m/act", data=form, follow_redirects=True)
    assert response.status_code == 200
    return _choice(mobile, rule)


def _choice(mobile, rule):
    for m in reversed(mobile.M().data["messages"]):
        if not m["used"]:
            for ch in m["chips"]:
                if ch["action"] == "pick_std" and ch["args"]["rule"] == rule:
                    return {"mid": m["id"], "action": ch["action"], "args": json.dumps(ch["args"])}
    raise AssertionError("시간외수당 분류가 열려 있어야 함")


def test_duplicate_demo_mail(company):
    run, mobile, client, _ = company
    data = _next(mobile, client)
    client.post("/m/act", data=data)
    before = mobile.M().data["messages"]
    page = client.post("/m/act", data=data, follow_redirects=True)
    assert page.status_code == 200 and "이미 처리" in page.text
    assert mobile.M().data["demo_next"] == 2 and mobile.current_period(mobile.M()) == "2026-08"
    assert before == mobile.M().data["messages"]
    assert not run.read_log()


@pytest.mark.parametrize("rule", ["on", ""])
def test_old_allowance_answer_after_pc_edit(company, rule):
    run, mobile, client, _ = company
    form = _open_august(mobile, client, rule)
    args = json.loads(form["args"])
    other = next(r for _, r in mobile.company_recs(args["wp"], args["period"]) if r.record_id != args["rid"])
    change = client.post(f"/review/{other.record_id}/act", data={
        "revision": run._review_revision(other), "op": "set_amount", "target": "net",
        "value": str(int(other.net.value) + 1), "reason": "PC에서 원본 대조"})
    assert change.status_code == 302 and "k=err" not in change.location
    assert len(run.STORE.actions) == 1
    page = client.post("/m/act", data=form, follow_redirects=True)
    assert page.status_code == 200 and "선택을 적용하지 않았어요" in page.text
    assert len(run.STORE.actions) == 1 and not run.STORE.rules
    assert not run.read_log()


def test_missing_row_in_an_old_question(company):
    run, mobile, client, _ = company
    form = _open_august(mobile, client)
    run.STATE["index"].pop(json.loads(form["args"])["rid"])
    response = client.post("/m/act", data=form)
    assert response.status_code == 302
    assert "선택을 적용하지 않았어요" in mobile.M().data["messages"][-1]["text"]
    assert not run.STORE.rules and not run.STORE.actions


def test_only_the_shown_choice_is_allowed(company):
    run, mobile, client, _ = company
    form = _open_august(mobile, client, "")
    changed = dict(json.loads(form["args"]), std="식대")
    response = client.post("/m/act", data=dict(form, args=json.dumps(changed)))
    assert response.status_code == 302 and not run.STORE.actions and not run.STORE.rules
    for _ in range(2):
        client.post("/m/act", data=form)
    assert not run.STORE.rules and len(run.STORE.actions) == 1
    assert run.STORE.actions[0]["op"] == "set_item_std"


def _inquiry(mobile, rec):
    rec.status = Status.REVIEW
    q = "헤더 없는 칸에 숫자 77,777"
    rec.questions = [q]
    employee = rec.employee
    ticket = {"wp": rec.workplace, "period": rec.period, "name": employee.name, "birth": employee.birth,
              "emp_no": employee.emp_no, "q": q, "at": "2026-07-25"}
    key = mobile._asked_key(rec.period, rec, q)
    mst = mobile.M()
    mst.data["asked"] = {key: ticket}
    return mst, key, ticket


@pytest.mark.parametrize("case", ["name_only", "employee_number", "duplicate", "another_company", "closed"])
def test_office_reply_requires_one_matching_open_record(company, case):
    _, mobile, _, rows = company
    rec = rows[0]
    rec.employee.emp_no = "A01"
    if case == "name_only":
        rec.employee.birth = rec.employee.emp_no = None
    mst, key, ticket = _inquiry(mobile, rec)
    if case == "employee_number":
        rec.employee.emp_no = "A02"
    elif case == "duplicate":
        rows[1].employee = rec.employee
    elif case == "another_company":
        ticket["wp"] = "다른 회사"
    elif case == "closed":
        rec.status = Status.CONFIRMED
    assert not mobile.asked_record(mst, key, ticket)


def test_new_reply_replaces_previous_recommendation(company):
    run, mobile, client, rows = company
    mst, key, _ = _inquiry(mobile, rows[0])
    mobile.reply_arrived(mst, key, "메모용입니다.", "가상 사무소")
    old = mst.data["messages"][-1]
    mobile.reply_arrived(mst, key, "지급 누락으로 수정본 보내겠습니다.", "가상 사무소")
    new = mst.data["messages"][-1]
    mst.save()
    assert new["chips"][0]["args"]["pick"] == "missing" and old["chips"][0]["args"]["pick"] == "ignore"
    assert [t["m"]["id"] for t in mobile.todos(mst) if t["type"] == "msg"] == [new["id"]]
    post = {"mid": old["id"], "action": "reply_pick", "args": json.dumps(old["chips"][0]["args"])}
    result = client.post("/m/act", data=post)
    assert result.status_code == 302 and not run.STORE.actions and key in mobile.M().data["asked"]
    assert "선택을 적용하지 않았어요" in mobile.M().data["messages"][-1]["text"]
