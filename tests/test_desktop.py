"""가상 파일로 업무 시작 → 검토, 다중 거래처와 세션 이동 확인."""
import io
from html import unescape
import json
from pathlib import Path
import re
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
DEMO = sorted((ROOT / "data" / "demo").glob("*.csv"))


@pytest.fixture
def desk(tmp_path, monkeypatch):
    import run
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setattr(run, "OUT", str(tmp_path))
    monkeypatch.setattr(run, "UPLOADS", str(tmp_path / "uploads"))
    monkeypatch.setattr(run, "SEND_LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.setattr(run, "REVIEW_DIR", str(tmp_path / "review"))
    monkeypatch.setattr(run, "STORE", run.RV.Store(run.REVIEW_DIR))
    monkeypatch.setattr(run, "PRELOAD_SAMPLES", False)
    monkeypatch.setattr(run, "STATE", {"results": {}, "index": {}, "processed_at": None, "paths": {}})
    return run, run.app.test_client()


def upload(c, *paths, **options):
    return c.post("/upload", data={"file": [(io.BytesIO(p.read_bytes()), p.name) for p in paths],
                                   **options}, follow_redirects=True)


def test_demo_and_scoped_review_do_not_get_stuck_on_previous_month(desk):
    run, c = desk
    assert "8월 · 수당 확인" in c.get("/").text
    assert c.post("/demo", data={"month": "08"}, follow_redirects=True).status_code == 200
    for _ in range(2):
        home = c.post("/demo", data={"month": "07"}, follow_redirects=True)
        assert "5명에게 명세서를 보낼 수 있어요" in home.text
    assert len(run.STATE["results"]) == 2
    assert "거래처 급여 현황" in c.get("/admin").text
    assert c.get("/next-review?scope=all").location.startswith("/review/")
    assert "시간외수당" in c.get("/next-review?scope=all", follow_redirects=True).text
    assert c.post("/demo", data={"month": ".."}).status_code == 400


def test_agency_groups_workplaces_not_files_and_keeps_exceptions(desk):
    run, c = desk
    page = upload(c, DEMO[0], DEMO[1], DEMO[-1], next="admin")
    assert page.status_code == 200
    assert page.text.count('class="client-row"') == 3
    assert page.text.count('data-status="check"') == 1
    assert page.text.count('data-status="office"') == 1
    assert page.text.count('data-status="ready"') == 1
    assert "사업장 1곳" in page.text
    home = c.get("/c/데모카페/2026-12/").text
    assert home.count('class="topic-row"') < 5
    assert "해당 직원 보기" in home and "5명의 급여" in home
    check = c.get("/c/데모카페/2026-12/check?topic=0")
    assert check.status_code == 200 and "확인 사유" in check.text
    assert c.get("/c/데모카페/2026-12/check?topic=old").status_code == 200
    assert "거래처 급여 현황" in c.get("/admin").text


def test_demo_keeps_user_upload_of_same_name(desk):
    run, c = desk
    path = Path(run.UPLOADS) / DEMO[0].name
    path.parent.mkdir()
    path.write_bytes(b"original")
    result = c.post("/demo", data={"month": "07"}, follow_redirects=True)
    assert "같은 이름의 다른 파일" in result.text and path.read_bytes() == b"original"


def test_mixed_upload_recovers_readable_files_and_protects_existing(desk):
    run, c = desk
    original = DEMO[0].read_bytes()
    files = [(io.BytesIO(original), "급여.csv"), (io.BytesIO(original), "급여.csv"),
             (io.BytesIO(b"broken"), "문제.xlsx"), (io.BytesIO(b"x"), "임시.txt")]
    page = c.post("/upload", data={"file": files}, follow_redirects=True)
    assert page.status_code == 200
    assert "1개 파일을 읽었어요" in page.text and "파일을 열지 못했어요" in page.text
    assert "지원하지 않는 파일 1개" in page.text and len(run.STATE["index"]) == 5
    result = c.post("/upload", data={"file": (io.BytesIO(DEMO[1].read_bytes()), "급여.csv")},
                    follow_redirects=True)
    assert "같은 이름의 다른 파일" in result.text
    assert (Path(run.UPLOADS) / "급여.csv").read_bytes() == original
    assert c.post("/upload", data={"file": (io.BytesIO(b"x"), "~$반드시무시.xlsx")}).status_code == 400


def test_replace_checks_file_and_period_before_swapping(desk, monkeypatch):
    run, c = desk
    upload(c, DEMO[0], DEMO[1])
    path = Path(run.UPLOADS) / DEMO[0].name
    old = path.read_bytes()
    key = "upload:" + path.name
    sha = run.STATE["results"][key].sha

    def replace(data, name):
        return c.post(f"/file/{key}/replace", data={"file": (io.BytesIO(data), name)}, follow_redirects=True)

    for data, name, why in [(b"invalid", "파손.xlsx", "직원 표"),
                            (DEMO[1].read_bytes(), path.name, "귀속월"),
                            (old, DEMO[1].name, "파일명")]:
        page = replace(data, name)
        assert page.status_code == 200 and why in page.text and "기존 파일은 그대로" in page.text
        assert path.read_bytes() == old
    with monkeypatch.context() as m:
        m.setattr(run, "finish", lambda *a: (_ for _ in ()).throw(ValueError("fail")))
        assert "기존 파일은 그대로" in replace(old, "새파일.csv").text
        assert path.read_bytes() == old and not (path.parent / "새파일.csv").exists()
    revised = old.replace("하현빈".encode(), "차현빈".encode())
    page = replace(revised, path.name)
    assert "새 버전으로 교체했어요" in page.text and path.read_bytes() == revised
    assert run.STORE.read_log()[-1]["old_sha"] == sha != run.STATE["results"][key].sha
    assert "차현빈" in page.text and len(run.STATE["index"]) == 10


def test_expired_links_and_large_files_explain_recovery(desk, monkeypatch):
    run, c = desk
    page = c.get("/file/upload:stale.xlsx")
    assert page.status_code == 404 and "이전 링크" in page.text
    monkeypatch.setitem(run.app.config, "MAX_CONTENT_LENGTH", 1024 * 1024)
    for url in ("/upload", "/m/upload"):
        page = c.post(url, data={"file": (io.BytesIO(b"x" * 1024 * 1024), "커요.xlsx")})
        assert page.status_code == 413 and "1MB 미만" in page.text
    assert not run.STATE["index"]


def test_mobile_one_tap_starts_at_received_month_and_does_not_send(desk):
    import mobile
    run, c = desk
    upload(c, DEMO[2], DEMO[3], next="admin")
    assert "데모카페로 바로 체험하기" in c.get("/m").text
    old = mobile.M().data["messages"][0]["id"]
    page = c.post("/m/try", follow_redirects=True)
    assert page.status_code == 200 and "2026년 7월 급여" in page.text
    assert "직원 명부" in page.text and 'id="tsplash"' not in page.text
    assert len(mobile.M().data["mails"]) == 1 and not run.read_log()
    c.post("/m/try")
    c.post("/m/act", data={"mid": old, "action": "start"})
    assert mobile.M().stage == "ready" and len(mobile.M().data["mails"]) == 1
    assert "발송 대상 확인" in c.get("/m/confirm/2026-07").text
    assert "2026년 8월 급여" in c.post("/m/act", data={"action": "next_mail"}, follow_redirects=True).text
    assert mobile.current_period(mobile.M()) == "2026-08"
    assert not run.read_log()


def test_mobile_archive_reflects_pc_delivery_and_reservation_minutes(desk):
    import mobile
    import run
    from jober_payroll.delivery import version
    _, c = desk
    c.post("/m/try")
    rec = next(iter(run.STATE["index"].values()))[1]
    c.post("/send", data={"rid": rec.record_id, "version_" + rec.record_id: version(rec)})
    result = c.get("/m/archive", query_string={"q": rec.employee.name}).text
    assert "명세서 보냄" in result and "1/5명 발송" in result
    assert "1명 발송 완료 · 남은 직원 4명" in c.get("/m").text
    assert mobile._when_label("2026-12-15T15:35") == "12/15 오후 3시 35분"
    assert mobile._when_label("2026-12-15T00:00") == "12/15 오전 12시"


def test_file_progress_shows_checked_totals_and_selected_method(desk):
    run, c = desk
    page = upload(c, DEMO[0])
    assert "5 / 5건 일치" in page.text and "기본 규칙" in page.text
    result = next(iter(run.STATE["results"].values()))
    result.llm = {"mode": "cascade", "adopted": True, "solved_by": "react",
                  "source": "모델", "reason": "internal-only"}
    page = c.get("/c/데모카페/2026-07/files")
    assert "Cascade · ReAct" in page.text and "internal-only" not in page.text
    result.llm["source"] = "캐시"
    assert "저장된 배치표" in c.get("/c/데모카페/2026-07/files").text
    result.llm["adopted"] = False
    assert "기본 규칙 유지" in c.get("/c/데모카페/2026-07/files").text


def test_bad_manual_inputs_leave_no_review_history(desk):
    run, c = desk
    upload(c, DEMO[0])
    rid = next(iter(run.STATE["index"]))
    for op, value, extra in [
            ("set_pay_date", "2026-02-29", {}), ("set_period", "2026-00", {}),
            ("set_period", "2026-13", {}), ("set_birth", "2027-02-04", {}),
            ("set_birth", "2001-02-29", {}), ("set_hours", "NaN", {"key": "연장시간"}),
            ("set_hours", "1e-2000", {"key": "연장시간"}),
            ("set_amount", "10,12", {"target": "net"}), ("set_amount", "1원2", {"target": "net"}),
            ("set_amount", "12,000", {"target": "지급:없는 열"}),
            ("set_calc_basis", "", {"item": "공제:소득세", "text": "계약서 확인"})]:
        page = c.post(f"/review/{rid}/act", data={"op": op, "value": value, "reason": "시험", **extra},
                      follow_redirects=True)
        assert page.status_code == 200 and 'class="flash err"' in page.text, (op, value)
    assert not run.STORE.actions and not run.STORE.read_log()


def test_old_review_cannot_overwrite_edits_or_partially_save_sums(desk):
    run, c = desk
    upload(c, DEMO[0])
    rid, (_, rec) = next(iter(run.STATE["index"].items()))
    rev = run._review_revision(rec)
    assert rev in c.get(f"/review/{rid}").text
    data = {"op": "set_amount", "target": "지급:식대", "value": "210,000원", "reason": "가상 자료 확인",
            "revision": rev}
    c.post(f"/review/{rid}/act", data=data)
    assert len(run.STORE.actions) == 1
    old = c.post(f"/review/{rid}/act", data={**data, "value": "220000"}, follow_redirects=True)
    assert "다른 화면에서 내용이 바뀌어" in old.text
    rec = run.STATE["index"][rid][1]
    candidates = run.RV.linked_candidates(rec)
    assert [row["target"] for row in candidates] == ["gross", "net"]
    current = {"op": "apply_linked", "revision": run._review_revision(rec), "pick": ["0", "1"]}
    for i, row in enumerate(candidates):
        current[f"t{i}"] = row["target"]
        current[f"v{i}"] = str(row["new"])
    for val in ("NaN", "100"):
        page = c.post(f"/review/{rid}/act", data={**current, "v1": val}, follow_redirects=True)
        assert 'class="flash err"' in page.text
        assert len(run.STORE.actions) == 1
    c.post(f"/review/{rid}/act", data=current)
    assert len(run.STORE.actions) == 3
    assert run.STATE["index"][rid][1].net.value == rec.net.value + 10000
    another = list(run.STATE["index"])[1]
    c.post(f"/review/{another}/undo/" + run.STORE.actions[0]["id"])
    assert len(run.STORE.actions) == 3


def test_invalid_identity_held_until_valid_input(desk):
    run, c = desk
    raw = DEMO[0].read_bytes().replace(b"80.10.03", b"1999-02-29").replace(b"03.09.05", b"030905")
    c.post("/upload", data={"file": (io.BytesIO(raw), "가상.csv")})
    first, second = [r for k, r in run.STATE["index"].values()][:2]
    assert first.status.value == "보류" and "생년월일 형식" in " ".join(first.questions)
    assert second.employee.birth == "2003-09-05"
    c.post(f"/review/{first.record_id}/act", data={"op": "set_birth", "value": "2000-02-29"})
    first = run.STATE["index"][first.record_id][1]
    assert first.status.value == "확정" and first.employee.birth == "2000-02-29"


def test_weekly_rule_needs_more_than_name_and_uses_employee_no(desk):
    run, c = desk
    upload(c, DEMO[0])
    _, rec = next(iter(run.STATE["index"].values()))
    rec.employee.birth = rec.employee.emp_no = None
    params = {"workplace": rec.workplace, "name": rec.employee.name, "birth": "", "hours": "30"}
    rule = {"params": params, "by": "담당자", "id": "TEST", "at": "2026-12-15"}
    assert not run.RV._rule_weekly(rec, rule)
    rec.employee.emp_no = "002"
    params["emp_no"] = "001"
    assert not run.RV._rule_weekly(rec, rule)
    params["emp_no"] = "002"
    assert run.RV._rule_weekly(rec, rule)


def test_acknowledge_one_specific_question_only(desk):
    run, c = desk
    upload(c, DEMO[0])
    _, rec = next(iter(run.STATE["index"].values()))
    rec.questions = ["원본의 메모 A 확인", "원본의 메모 B 확인"]
    run.STORE.add_action("ack", {"rid": rec.record_id}, {"code": "other", "question": rec.questions[0]},
                         "시연자", "원본 대조")
    run.RV.apply_post([rec], run.STORE)
    assert rec.questions == ["원본의 메모 B 확인"] and rec.status.value == "보류"


def _office_csv(wp, month=7, note=""):
    text = DEMO[month - 7].read_text(encoding="utf-8-sig")
    text = text.replace("데모카페 급여대장 (귀속", f"회사명: {wp} 귀속")
    return io.BytesIO((text + "\n" + note + "\n").encode("utf-8-sig"))


@pytest.mark.parametrize("name", ["커피/공방", "아침//오후", "카페 + 책", "봄&여름 #1", "A'B?", "제과%2F제빵", "원\\투", "~w-2f"])
def test_office_names_survive_switches_and_settings(desk, name):
    import mobile
    run, c = desk
    upload(c, DEMO[0])
    data = {"file": [(_office_csv(name, m), f"본점{m}.csv") for m in (7, 8)]}
    assert c.post("/upload", data=data, follow_redirects=True).status_code == 200
    assert run._companies()[name]["periods"] == ["2026-07", "2026-08"]
    with run.app.test_request_context():
        urls = [run.url_for("co_" + tab, wp=name, period="2026-07")
                for tab in ("home", "files", "check", "insurance", "send", "settings")]
        august = run.url_for("co_home", wp=name, period="2026-08")
        settings = run.url_for("settings", workplace=name)
    assert august in unescape(c.get("/?pick=1").text)
    assert urls[0] in unescape(c.get("/admin").text)
    for url in urls:
        resp = c.get(url)
        assert resp.status_code == 200 and f"<b>{name}</b>" in unescape(resp.text)
        assert f'data-url="{august}"' in unescape(resp.text)
    assert c.get("/").location == urls[0]
    c.get("/c/데모카페/2026-07/")
    assert f"<b>{name}</b>" in unescape(c.get(settings).text)
    assert c.post(settings, data={"display_name": "본점"}).status_code == 302
    assert run.STORE.settings(name)["display_name"] == "본점"
    assert not run.STORE.settings("데모카페")["display_name"]
    mst = mobile.M()
    mst.profile["company"] = name
    mst.set_stage("ready")
    mst.save()
    assert urls[4] in unescape(c.get("/m/month/2026-07").text)


def _draft(desk):
    run, c = desk
    wp, period, key = "커피/공방", "2026-07", "upload:본점.csv"
    c.post("/upload", data={"file": (_office_csv(wp, note="※ 세무사님 확인 부탁"), "본점.csv")})
    with run.app.test_request_context():
        url = run.url_for("co_final", wp=wp, period=period)
    html = c.get(url.removesuffix("final")).text
    assert run._locked_files([key]) and 'value="ask"' in html
    rev = re.search('name="revision" value="([a-f0-9]+)"', html)[1]
    return wp, period, key, url, rev


@pytest.mark.parametrize("action", ["ask", "confirm"])
def test_final_request_applies_only_to_identified_version(desk, action):
    run, c = desk
    wp, period, key, url, rev = _draft(desk)
    form = {"key": key, "do": action, "revision": rev}
    assert c.post(url.replace(period, "2026-11"), data=form).status_code == 404
    for change in ({"revision": ""}, {"do": ""}, {"do": ["ask", "confirm"]}):
        assert c.post(url, data={**form, **change}).status_code == 409
    path = Path(run.STATE["paths"][key])
    path.write_bytes(_office_csv(wp, note="※ 같은 이름의 새 초안").getvalue())
    assert c.post(url, data=form).status_code == 409
    run.load_all()
    response = c.post(url, data=form)
    assert response.status_code == 409 and "현재 파일 확인하기" in response.text
    assert run._locked_files([key]) and not run.STORE.inquiries_for("본점.csv")
    assert not run.STORE.actions and not run.read_log()
    page = c.get(url.removesuffix("final"))
    new = re.search('name="revision" value="([a-f0-9]+)"', page.text)[1]
    assert new != rev
    form["revision"] = new
    assert c.post(url, data=form).status_code == 302
    assert c.post(url, data=form).status_code == 409
    assert bool(run._locked_files([key])) == (action == "ask")
    assert len(run.STORE.inquiries_for("본점.csv")) == int(action == "ask")
    assert len(run.STORE.actions) == int(action == "confirm")
    path.write_bytes(_office_csv(wp, note="※ 두 번째 수정 초안").getvalue())
    run.load_all()
    assert run._locked_files([key]) and 'value="ask"' in c.get(url.removesuffix("final")).text


def test_mobile_draft_question_keeps_same_file_after_ask(desk):
    import mobile
    run, c = desk
    wp, period, key, url, rev = _draft(desk)
    mst = mobile.M()
    mst.profile["company"] = wp
    mst.set_stage("ready")
    with run.app.test_request_context("/m"):
        mobile.review_period(mst, wp, period)
    mst.save()

    def press(msg, action):
        button = next(ch for ch in msg["chips"] if ch["action"] == action)
        assert button["args"]["revision"] == rev
        return c.post("/m/act", data={"action": action, "mid": msg["id"], "args": json.dumps(button["args"])})

    assert press(mst.data["messages"][-1], "final_ask").status_code == 302
    assert run._locked_files([key]) and len(run.STORE.inquiries_for("본점.csv")) == 1
    msg = mobile.M().data["messages"][-1]
    assert [ch["action"] for ch in msg["chips"]] == ["final_ok"]
    assert press(msg, "final_ok").status_code == 302
    assert not run._locked_files([key]) and not run.read_log()


def test_old_mobile_draft_question_cannot_unlock_updated_copy(desk):
    import mobile
    run, c = desk
    wp, period, key, url, rev = _draft(desk)
    mst = mobile.M()
    mst.profile["company"] = wp
    mst.set_stage("ready")
    with run.app.test_request_context("/m"):
        mobile.review_period(mst, wp, period)
    mst.save()
    msg = mst.data["messages"][-1]
    assert mobile._live_q(mst, msg)
    Path(run.STATE["paths"][key]).write_bytes(_office_csv(wp, note="※ 수정 초안").getvalue())
    run.load_all()
    assert not mobile._live_q(mst, msg)
    for ch in msg["chips"]:
        c.post("/m/act", data={"action": ch["action"], "args": json.dumps(ch["args"])})
        assert "처리하지 않았어요" in mobile.M().data["messages"][-1]["text"]
    assert run._locked_files([key]) and not run.STORE.inquiries_for("본점.csv")
    assert not run.STORE.actions and not run.read_log()
