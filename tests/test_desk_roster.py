"""한 회사·한 달의 명부 일괄 대조. 한 번 확인한 화면에만 모의 발송을 허용한다."""
import csv
from io import BytesIO, StringIO
import re

import openpyxl
import pytest

from jober_payroll import delivery
from jober_payroll.schema import Status
from test_delivery import company, payload

BASE = "/c/데모카페/2026-07/roster"


def roster(records):
    return [[r.workplace, r.period, r.employee.name, r.employee.birth or "", r.employee.emp_no or "",
             f"010-{i:04d}-5555"] for i, r in enumerate(records, 1)]


def compare(client, rows, base=BASE):
    data = StringIO()
    writer = csv.writer(data)
    writer.writerow(["사업장명", "귀속월", "이름", "생년월일", "사번", "휴대폰"])
    writer.writerows(rows)
    return client.post(base, data={"roster": (BytesIO(data.getvalue().encode("utf-8-sig")), "명부.csv")})


def form(page, records):
    return dict(preview=re.search('name="preview" value="(.+?)"', page.text)[1],
                rid=[r.record_id for r in records], channel="카카오 알림톡")


def test_template_excludes_money_locks_strings_and_uses_only_pt_examples(company, monkeypatch):
    run, _, c, recs = company
    recs[0].employee.name = "=1+2"
    recs[1].employee.emp_no = "005"
    for pt in (False, True):
        monkeypatch.setitem(run.app.config, "PT_MODE", pt)
        for example in (False, True):
            file = c.get(BASE + ".xlsx" + ("?example=1" if example else ""))
            assert file.status_code == 200 and file.headers["Cache-Control"] == "no-store"
            ws = openpyxl.load_workbook(BytesIO(file.data)).active
            assert ws.max_column == 6 and ws.max_row == 6
            assert not any(cell.data_type == "f" for row in ws for cell in row)
            assert "=1+2" in [cell.value for cell in ws["C"]]
            assert "005" in [cell.value for cell in ws["E"]]
            assert bool(ws["F2"].value) == (pt and example)
            result = c.post(BASE, data={"roster": (BytesIO(file.data), "명부.xlsx")})
            assert ("발송 가능 5명" if pt and example else "발송 가능 0명") in result.text
    assert not run.read_log()


def test_pc_preview_matches_despite_same_mask_and_no_raw_addresses_or_overwritten_mobile(company):
    run, mobile, c, recs = company
    old = mobile.M().profile["roster"]
    rows = roster(recs)
    page = compare(c, rows[::-1])
    assert "발송 가능 5명" in page.text and page.text.count("010-****-5555") == 5
    assert page.headers["Cache-Control"] == "no-store"
    assert not run.read_log()
    assert all(row[-1] not in page.text + str(run.STATE["desk_rosters"]) for row in rows)
    data = form(page, recs[1:3])
    data["channel"] = "문자(SMS/LMS)"
    done = c.post(BASE + "/send", data=data, follow_redirects=True)
    assert "모의 발송 2건 완료" in done.text
    assert c.post(BASE + "/send", data=data, follow_redirects=True).status_code == 409
    assert "발송 가능 3명" in compare(c, rows).text
    assert mobile.M().profile["roster"] == old
    log = run.read_log()
    assert [x["name"] for x in log] == [r.employee.name for r in recs[1:3]]
    assert all(x["contact"] == "010-****-5555" and x["channel"] == data["channel"] for x in log)
    assert all(row[-1] not in str(log) for row in rows)


def test_bad_contacts_do_not_fall_back_to_generated_numbers(company):
    run, _, c, recs = company
    rows = roster(recs)
    rows[1][-1] = rows[0][-1].replace("-", "")
    rows[2][-1] = ""
    rows[3][3] = ""
    result = compare(c, rows)
    assert result.text.count("같은 번호 중복") == 2
    assert "번호 확인 필요" in result.text and "명부와 불일치" in result.text
    assert "발송 가능 1명" in result.text
    refused = c.post(BASE + "/send", data=form(result, recs), follow_redirects=True)
    assert refused.status_code == 409 and not run.read_log()
    good = compare(c, rows)
    c.post(BASE + "/send", data=form(good, recs[4:]))
    log = run.read_log()
    assert len(log) == 1 and log[0]["name"] == recs[4].employee.name


def test_coincident_name_and_birth_require_distinct_staff_numbers(company):
    run, _, c, recs = company
    recs[0].employee.name = recs[1].employee.name
    recs[0].employee.birth = recs[1].employee.birth
    recs[0].employee.emp_no, recs[1].employee.emp_no = "A", "B"
    rows = roster(recs)
    assert "발송 가능 5명" in compare(c, rows).text
    rows[0][4] = ""
    del rows[1]
    result = compare(c, rows)
    assert "발송 가능 3명" in result.text and result.text.count("동명이인·사번 확인") == 2


@pytest.mark.parametrize("action", ["replaced", "badfile", "amount", "extra_staff", "hold", "period", "reset",
                                     "phone", "email", "expired", "duplicate", "already_sent", "scope", "token"])
def test_recheck_before_each_batch(company, action, monkeypatch):
    run, _, c, recs = company
    rows = roster(recs)
    data = form(compare(c, rows), recs[:1])
    if action == "replaced":
        rows[0][-1] = "010-9999-4321"
        compare(c, rows)
    elif action == "badfile":
        c.post(BASE, data={"roster": (BytesIO(b"not a workbook"), "명부.xlsx")})
    elif action == "amount":
        recs[0].net.value += 1
    elif action == "extra_staff":
        recs[1].employee.birth = recs[0].employee.birth
        recs[1].employee.name = recs[0].employee.name
    elif action == "hold":
        recs[0].status = Status.REVIEW
    elif action == "period":
        recs[0].period = "2026-08"
    elif action == "reset":
        run.load_all()
    elif action == "phone":
        data["contact_" + recs[0].record_id] = "010-1234-9999"
    elif action == "email":
        data["channel"] = "이메일"
    elif action == "expired":
        import desk_roster
        from types import SimpleNamespace
        monkeypatch.setattr(desk_roster, "time", SimpleNamespace(monotonic=lambda: float("inf")))
    elif action == "duplicate":
        data["rid"] *= 2
    elif action == "already_sent":
        c.post("/send", data=payload(recs[2]))
    elif action == "scope":
        run.STATE["file_scope"][("데모카페", "2026-07")] = dict(wp="데모카페", period="2026-07")
    elif action == "token":
        data["preview"] = "other"
    before = list(run.read_log())
    sent = c.post(BASE + "/send", data=data, follow_redirects=True)
    assert sent.status_code in (400, 409)
    assert run.read_log() == before


@pytest.mark.parametrize("col,value", [(0, "카페"), (1, "2026-06"), (0, ""), (1, "")])
def test_another_company_month_or_blank_context_blocks_import(company, col, value):
    run, _, c, recs = company
    rows = roster(recs)
    rows[2][col] = value
    page = compare(c, rows)
    assert "4행" in page.text and "발송 가능" not in page.text and not run.read_log()


def test_short_unscoped_roster_remains_usable_and_keeps_zero_padded_staff_numbers(company):
    run, _, c, recs = company
    recs[0].employee.emp_no = "0008"
    input_csv = "사번,성명,연락처\n0008," + recs[0].employee.name + ",010-1000-0002"
    page = c.post(BASE, data={"roster": (BytesIO(input_csv.encode()), "명부.csv")})
    assert "발송 가능 1명" in page.text and "010-****-0002" in page.text
    c.post(BASE + "/send", data=form(page, recs[:1]))
    assert set(delivery.completed(run.read_log())) == {delivery.version(recs[0])}
