"""직원 한 명당 한 명부 행과 한 수신처인지 전체 달에서 확인한다."""
from copy import deepcopy
import random
from types import SimpleNamespace

import pytest

from jober_payroll import delivery as d
from test_delivery import company, payload


@pytest.mark.parametrize("channel,same,distinct", [
    ("이메일", ["test@example.test", " Test@EXAMPLE.test "], "temp@example.test"),
    ("카카오 알림톡", ["010-0000-0011", "010 0000 0011"], "010-1111-0011"),
    ("문자(SMS/LMS)", ["010-0000-0011", "01000000011"], "010-1111-0011")])
def test_pc_duplicate_explicit_targets_do_not_use_mask_or_store_full_address(company, channel, same, distinct):
    run, _, c, records = company
    data = {"rid": [r.record_id for r in records], "channel": channel}
    assert channel in run.CHANNELS
    for rec, addr in zip(records, [*same, distinct, "", ""]):
        data["version_" + rec.record_id] = d.version(rec)
        data["contact_" + rec.record_id] = addr
    result = c.post("/send", data=data, follow_redirects=True)
    assert "같은 받는 곳" in result.text
    log = run.read_log()
    assert len(log) == 5 and all("같은 받는 곳" in entry["result"] for entry in log[:2])
    assert len(d.completed(log)) == 3
    assert all(addr not in str(log) for addr in [*same, distinct])


@pytest.mark.parametrize("kind", ["same_entry", "same_phone"])
def test_mobile_also_checks_other_employee_when_sending_a_correction(company, kind):
    run, mobile, c, records = company
    m = mobile.M()
    roster = m.profile["roster"]
    a, b = records[:2]
    if kind == "same_entry":
        b.employee.name, b.employee.birth = a.employee.name, a.employee.birth
        a.employee.emp_no, b.employee.emp_no = "001", "002"
        roster.pop(1)
        issue = "동명이인·사번 확인"
    else:
        roster[1]["phone"] = roster[0]["phone"].replace("-", "") + " (시연용)"
        issue = "같은 번호 중복"
    m.save()
    assert c.get("/m/confirm/2026-07").text.count(issue) == 2
    assert "2명의 연락처" in c.get("/m").text
    assert not mobile.mock_send(m, "데모카페", "2026-07")
    assert not mobile.mock_send(m, "데모카페", "2026-07", "정정 안내",
                                only={mobile._vkey(a.period, a.employee)})
    assert not run.read_log() and not m.data["alimtalk"]
    if kind == "same_entry":
        roster[0]["emp_no"] = "001"
        roster.append(dict(roster[0], emp_no="002", phone="010-3333-0001"))
    else:
        roster[1]["phone"] = "010-3333-0001"
    assert mobile.mock_send(m, "데모카페", "2026-07") == 5


def test_roster_rejects_truncated_or_repeated_contacts_without_overwriting(company):
    run, mobile, c, _ = company
    old = mobile.M().profile["roster"]
    data = {field: [r[field] for r in old] for field in ("name", "birth", "phone")}
    data["phone"][0] = data["phone"][1].replace("-", " ")
    response = c.post("/m/roster", data=data)
    assert "같은 번호가 여러 줄" in response.text and response.text.count("번호 중복") == 2
    assert mobile.M().profile["roster"] == old
    data["birth"].pop()
    assert c.post("/m/roster", data=data).status_code == 400
    assert mobile.M().profile["roster"] == old


def test_already_delivered_uses_original_receipt_and_does_not_need_new_phone(company):
    run, mobile, c, records = company
    c.post("/send", data=payload(records[0]))
    mst = mobile.M()
    mst.profile["roster"].pop(0)
    mst.save()
    page = c.get("/m/confirm/2026-07").text
    assert "이메일 · p***@example.test" in page and "이번에 보낼 명세서 4명" in page
    assert mobile.mock_send(mst, "데모카페", "2026-07") == 4
    assert len(run.read_log()) == 5


@pytest.mark.parametrize("seed", [216, 26891, 518403])
def test_random_permutations_and_matching_masked_numbers(seed):
    rng = random.Random(seed)
    for _ in range(100):
        size = rng.randrange(4, 31)
        people = []
        roster = []
        for i in range(size):
            name = rng.choice(["김가상", "김가상", "이시연", "최연습"])
            dob = f"199{rng.randint(0, 6)}-08-02"
            emp = f"A{i:04d}"
            people.append(SimpleNamespace(record_id=i, employee=SimpleNamespace(name=name, birth=dob, emp_no=emp)))
            roster.append(dict(name=name, birth=dob, emp_no=emp, phone=f"010-{i:04d}-1234"))
        i, j = rng.sample(range(size), 2)
        broken = deepcopy(roster)
        broken[j]["phone"] = f"010 {i:04d} 1234 (시연용)"
        rng.shuffle(people)
        rng.shuffle(roster)
        rng.shuffle(broken)
        good = d.roster_contacts(people, roster)
        assert len(good) == size and all(x.phone == "010-****-1234" for x in good.values())
        unsafe = d.roster_contacts(people, broken)
        assert {rid for rid, x in unsafe.items() if not x.phone} == {i, j}
