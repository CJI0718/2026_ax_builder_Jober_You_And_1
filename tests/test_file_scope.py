"""같은 달의 일부 직원 자료를 전체 수정본으로 채택하지 않는다."""
import csv
from copy import deepcopy
import io
from pathlib import Path
import random
import re
from types import SimpleNamespace

import pytest

from jober_payroll.schema import Status
from mobile_form import confirm_data, press_confirm
from test_delivery import payload
from test_mobile_dispute_revision import env

WP, MONTH = "데모카페", "2026-07"
SCOPE = f"/m/scope/{WP}/{MONTH}"
HOME = f"/c/{WP}/{MONTH}/"


@pytest.fixture
def current(env, monkeypatch):
    run, app, c = env
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setattr(run, "PRELOAD_SAMPLES", False)
    monkeypatch.setattr(run, "STATE", dict(processed_at=None, results={}, index={}, paths={}))
    c.get("/m")
    c.post("/m/try")
    assert len(run._co_records(WP, MONTH)) == 5
    return env


def sample(app, numbers=(2,), name=None):
    rows = list(csv.reader(io.StringIO(Path(app.demo_files()[0]).read_text(encoding="utf-8-sig"))))
    if name:
        rows[2][0], rows[2][1] = name, "1994-03-24"
    buf = io.StringIO()
    csv.writer(buf).writerows([*rows[:2], *(rows[i] for i in numbers)])
    return buf.getvalue().encode("utf-8-sig")


def upload(app, c, numbers=(2,), name=None, file="추가.csv"):
    res = c.post("/m/upload", data={"file": (io.BytesIO(sample(app, numbers, name)), file)})
    assert res.status_code == 302


def test_dashboard_uses_same_pending_scope_as_delivery(current):
    run, app, c = current
    def row():
        html = c.get("/admin").get_data(as_text=True)
        return next(r for r in re.findall(r'<article class="client-row".*?</article>', html, flags=re.S)
                    if WP in r and MONTH in r)
    before = row()
    assert 'data-ready="5"' in before and 'class="client-payday small"' in before
    assert 'data-deferred="0"' in before
    upload(app, c)
    assert (WP, MONTH) in run.STATE["file_scope"]
    pending = row()
    assert 'data-ready="0"' in pending and 'data-status="check"' in pending
    # 명단 대조 중인 6건은 모두 검토 상태다. 확정 후 발송 대기와 중복 집계하지 않는다.
    assert 'data-hold="6"' in pending and 'data-deferred="0"' in pending
    assert "명단 비교" in pending and "ready-link" not in pending
    assert c.post(SCOPE, data=get_choice(c, "keep")).status_code == 302
    assert 'data-ready="5"' in row() and 'data-deferred="0"' in row()


def test_ready_deferred_and_delivered_partition_confirmed(current):
    run, _, _ = current
    entries = run._co_records(WP, MONTH)
    one, two = entries[0][1], entries[1][1]
    log = [dict(version=run.delivery.version(one), result="모의 발송")]
    for args, expected, cause in [
        ({}, (4, 1, 0), ""),
        ({"history_issue":True}, (0, 1, 4), "발송 이력 확인"),
        ({"repeated":{one.record_id,two.record_id}}, (3, 1, 1), "중복 내역 대조"),
        ({"pending":{(WP, MONTH):True}}, (0, 1, 4), "직원 명단 비교"),
        ({"locked":{entries[0][0]}}, (0, 1, 4), "사무소 확정본 확인"),
    ]:
        rows, counts = run.worklist.clients(run.STATE["results"], args.pop("locked",set()),log,**args)
        row = next(r for r in rows if r["wp"]==WP and r["period"]==MONTH)
        assert (row["ready"], row["sent"], row["deferred"]) == expected
        assert row["defer_reason"] == cause
        assert counts["with_deferred"] == int(bool(expected[2]))


def get_choice(c, action):
    page = c.get(SCOPE)
    assert page.status_code == 200
    return dict(revision=re.search('name="revision" value="(.*?)"', page.text)[1], choice=action)


@pytest.mark.parametrize("numbers", [(2,), (3, 4), (6, 2, 4, 3)])
def test_partial_month_holds_both_channels_even_after_reload(current, numbers):
    run, app, c = current
    old = run._co_records(WP, MONTH)[-1][1]
    send = confirm_data(c, MONTH, "now")
    press_confirm(c, MONTH, "reserve")
    upload(app, c, numbers)
    assert MONTH not in app.M().data["reserved"]
    run.STORE = run.RV.Store(run.REVIEW_DIR)
    run.load_all()
    records = run._co_records(WP, MONTH)
    assert len(records) == 5 + len(numbers) and all(r.status == Status.REVIEW for _, r in records)
    assert "두 파일의 직원 비교" in c.get(HOME).text
    assert "명단 비교 후 파일 선택" in c.get(HOME + "files").text
    assert "명단 비교 후 파일 선택" in c.get("/file/upload:추가.csv").text
    assert "명단 비교 →" in c.get("/admin").text
    for endpoint in ("replace", "remove", "use-original"):
        response = c.post("/file/upload:추가.csv/" + endpoint)
        assert response.status_code == 302 and "/m/scope/" in response.location
    assert "파일 선택 필요" in c.get("/m").text
    assert "추가 자료로 반영" not in c.get(SCOPE).text
    assert c.post(SCOPE, data=get_choice(c, "add")).status_code == 400
    c.post("/send", data=payload(old))
    c.post("/m/confirm/" + MONTH, data=send)
    blocked = run.read_log()
    assert len(blocked) == 1 and blocked[0]["result"].startswith("차단: 같은 달")
    assert not run.delivery.completed(blocked) and c.get(f"/statement/{old.record_id}.pdf").status_code == 403
    assert not app.M().data.get("revisions")
    pick = get_choice(c, "keep")
    assert c.post(SCOPE, data=pick).status_code == 302
    assert c.post(SCOPE, data=pick).status_code == 409
    assert len(run._co_records(WP, MONTH)) == 5 and (Path(run.OUT) / "mobile/versions/추가.csv").exists()
    assert run.read_log() == blocked and MONTH not in app.M().data["reserved"]
    press_confirm(c, MONTH, "now")
    assert len(run.delivery.completed(run.read_log())) == 5


def test_disjoint_file_can_be_confirmed_as_additional(current):
    run, app, c = current
    upload(app, c, name="이추가")
    assert "추가 자료로 반영" in c.get(SCOPE).text
    assert c.post(SCOPE + "?source=pc", data=get_choice(c, "add")).status_code == 302
    run.load_all()
    records = run._co_records(WP, MONTH)
    assert len(records) == 6 and all(r.status == Status.CONFIRMED for _, r in records)
    assert not run.STATE["file_scope"] and len(list(Path(run.UPLOADS).glob("*.csv"))) == 2
    assert "번호" in app._recipients(app.M(), WP, MONTH)[1]
    assert not run.read_log()


def test_roster_suggests_new_contact_without_overwriting_unsaved_changes(current):
    run, app, c = current
    press_confirm(c, MONTH, "now")
    upload(app, c, name="이추가")
    c.post(SCOPE, data=get_choice(c, "add"))
    assert "5명 발송 완료 · 1명의 연락처" in c.get("/m").text
    assert MONTH not in app.M().data["scheduled"]
    path = "/m/roster?period=" + MONTH
    page = c.get(path)
    assert "명부에 없는 직원 1명" in page.text
    assert len(app.M().profile["roster"]) == 5
    revision = re.search('name="revision" value="(.*?)"', page.text)[1]
    old = app.M().profile["roster"]
    new = [*old, dict(name="이추가", birth="1994-03-24", phone="010-0000-4912", emp_no="")]
    data = {k: [(r.get(k) or "").replace(" (시연용)", "") for r in new] for k in new[-1]}
    assert c.post(path, data=dict(data, revision=revision)).status_code == 302
    assert len(app.M().profile["roster"]) == 6
    assert c.post(path, data=dict(revision=revision, name="가나다")).status_code == 409
    assert len(app.M().profile["roster"]) == 6
    assert "이번에 보낼 명세서 1명" in c.get("/m/confirm/" + MONTH).text
    assert len(run.read_log()) == 5
    press_confirm(c, MONTH, "now")
    assert len(run.read_log()) == 6 and run.read_log()[-1]["name"] == "이추가"


def test_different_names_with_shared_id_or_missing_amount_cannot_be_combined(current):
    run, app, c = current
    old = [r for _, r in run._co_records(WP, MONTH)]
    new = deepcopy(old[:1])
    new[0].employee.name = "신규직원"
    new[0].employee.emp_no = "A10"
    old[0].employee.emp_no = "a10"
    assert not app.FS.compare(old, new)["separate"]
    old[0].employee.emp_no = "A11"
    assert app.FS.compare(old, new)["separate"]
    assert not app.FS.compare(old, new * 2)["separate"]
    assert not app._roster_suggestions([{"name": "다른이름", "emp_no": "A10"}], new)
    new[0].net = None
    assert not app.FS.compare(old, new)["separate"]


def test_only_explicitly_queried_unidentified_row_can_be_resolved_by_omission(current):
    run, app, _ = current
    old = [r for _, r in run._co_records(WP, MONTH)]
    row = old[-1]
    row.employee.name, row.employee.emp_no, row.employee.birth = "테스트", None, None
    row.status = Status.REVIEW
    assert not app.FS.compare(old, old[:-1])["full"]
    row.employee.name = "신원미상"
    assert app.FS.compare(old, old[:-1], {row.record_id})["full"]
    assert not app.FS.compare(old, old[:-2], {row.record_id})["full"]


def test_reopening_current_file_cannot_reverse_an_unresolved_choice(current):
    run, app, c = current
    old = app.M().data["mails"][0]["file"]
    upload(app, c)
    pick = get_choice(c, "keep")
    data = (Path(run.UPLOADS) / old).read_bytes()
    c.post("/m/upload", data={"file": (io.BytesIO(data), old)})
    assert get_choice(c, "keep") == pick
    assert c.post(SCOPE, data=pick).status_code == 302
    assert (Path(run.UPLOADS) / old).exists() and len(run._co_records(WP, MONTH)) == 5


def test_matching_pc_attachment_never_archives_a_mobile_file(current):
    run, app, c = current
    old = app.M().data["mails"][0]["file"]
    data = (Path(run.UPLOADS) / old).read_bytes()
    (Path(run.UPLOADS) / "PC.csv").write_bytes(data)
    c.post("/m/upload", data={"file": (io.BytesIO(data), "PC.csv")})
    assert (Path(run.UPLOADS) / old).exists() and (Path(run.UPLOADS) / "PC.csv").exists()
    assert not app.M().data.get("revisions") and not run.read_log()


def test_explicit_whole_replacement_after_send_preserves_old_evidence(current):
    run, app, c = current
    press_confirm(c, MONTH, "now")
    log = run.read_log()
    old = app.M().data["mails"][0]["file"]
    upload(app, c, numbers=(2, 3))
    choice = get_choice(c, "replace")
    assert c.post(SCOPE, data=choice).status_code == 400
    assert c.post(SCOPE, data=dict(choice, confirmed="yes")).status_code == 302
    assert not run.STATE["file_scope"] and len(run._co_records(WP, MONTH)) == 2
    assert len(app.M().data["revisions"][MONTH][-1]["removed"]) == 3
    assert (Path(run.OUT) / "mobile/versions" / old).is_file()
    assert len(log) == 5 and run.read_log() == log


def test_mail_attachment_and_another_pending_document(current):
    run, app, c = current
    mst = app.M()
    msg = SimpleNamespace(files=lambda: [("부서.csv", sample(app, (3, 4)))], msg_id="mail001",
                          from_name="시연사무소", from_addr="test@example.test", subject="추가 자료", body="", date="")
    with run.app.test_request_context("/m"):
        app.mail_ingest(mst, msg)
        mst.save()
    pick = get_choice(c, "keep")
    upload(app, c, numbers=(5,), file="추가2.csv")
    assert c.post(SCOPE, data=pick).status_code == 409
    assert len(run._co_records(WP, MONTH)) == 8
    assert c.post(SCOPE, data=get_choice(c, "keep")).status_code == 302
    assert (WP, MONTH) in run.STATE["file_scope"] and len(run._co_records(WP, MONTH)) == 7
    assert c.post(SCOPE, data=get_choice(c, "keep")).status_code == 302
    assert len(run._co_records(WP, MONTH)) == 5 and not run.read_log()


def test_archive_failure_is_reversible(current, monkeypatch):
    run, app, c = current
    upload(app, c)
    pick = get_choice(c, "keep")
    def fail(*args):
        raise PermissionError("잠긴 파일")
    monkeypatch.setattr(app.os, "rename", fail)
    assert c.post(SCOPE, data=pick).status_code == 409
    assert len(run._co_records(WP, MONTH)) == 6 and get_choice(c, "keep") == pick
    assert not run.read_log()


def test_compare_coverage_under_random_order_and_missing_identifiers(current):
    run, app, _ = current
    old = [r for _, r in run._co_records(WP, MONTH)]
    rng = random.Random(850312)
    for _ in range(50):
        rng.shuffle(old)
        assert app.FS.compare(old, rng.sample(old, len(old)))["full"]
        for n in range(1, len(old)):
            new = deepcopy(rng.sample(old, n))
            case = app.FS.compare(old, new)
            assert not case["full"] and not case["separate"] and case["same"] == n
            new[0].employee.birth = None
            case = app.FS.compare(old, new)
            assert not case["full"] and not case["separate"] and len(case["loose"]) == 1
        new = deepcopy(old)
        new[-1].net = None
        assert not app.FS.compare(old, new)["full"]
