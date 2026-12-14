"""PC와 모바일이 공유하는 발송 상태. 임시 폴더와 가상 파일만 쓴다."""
import copy
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import sys

import pytest
import openpyxl

from jober_payroll import delivery as D
from jober_payroll.schema import Status
from mobile_form import confirm_data, press_confirm

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))


@pytest.fixture
def company(tmp_path, monkeypatch):
    import run
    import mobile
    monkeypatch.setenv("JOBER_LLM", "0")
    for name, path in {"OUT": tmp_path, "UPLOADS": tmp_path / "uploads", "SEND_LOG": tmp_path / "log.jsonl",
                       "REVIEW_DIR": tmp_path / "review"}.items():
        monkeypatch.setattr(run, name, str(path))
    monkeypatch.setattr(run, "STORE", run.RV.Store(run.REVIEW_DIR))
    monkeypatch.setattr(run, "PRELOAD_SAMPLES", False)
    monkeypatch.setattr(run, "STATE", {"results": {}, "index": {}, "processed_at": None, "paths": {}})
    c = run.app.test_client()
    path = sorted((ROOT / "data" / "demo").glob("*.csv"))[0]
    resp = c.post("/upload", data={"file": (io.BytesIO(path.read_bytes()), path.name)}, follow_redirects=True)
    assert resp.status_code == 200
    recs = [r for _, r in run.STATE["index"].values()]
    assert len(recs) == 5 and all(r.status == Status.CONFIRMED for r in recs)
    mst = mobile.M()
    mst.profile["company"] = recs[0].workplace
    mst.profile["roster"] = [{"name": r.employee.name, "birth": r.employee.birth, "phone": f"010-0000-000{i}"}
                             for i, r in enumerate(recs, 1)]
    mst.set_stage("ready")
    mst.save()
    return run, mobile, c, recs


def payload(r):
    return {"rid": [r.record_id, r.record_id], "version_" + r.record_id: D.version(r),
            "wp": r.workplace, "period": r.period, "channel": "이메일",
            "contact_" + r.record_id: "person@example.test"}


@pytest.mark.parametrize("stage", ["upload", "ready"])
def test_partial_pdf_requires_all_pages_and_does_not_change_company(company, stage):
    import pymupdf
    team = ROOT / "data" / "test_ledgers_20261214" / "엔진입력_8종"
    if not team.is_dir():
        pytest.skip("팀원 시험 파일 없음")
    run, mobile, c, _ = company
    mst = mobile.M()
    original_company = mst.profile["company"]
    mst.set_stage(stage)
    mst.save()
    with pymupdf.open(next(team.glob("07_*.pdf"))) as doc, pymupdf.open() as partial:
        partial.insert_pdf(doc, from_page=0, to_page=0)
        short = partial.tobytes()
    response = c.post("/m/upload", data={"file": (io.BytesIO(short), "한쪽.pdf")}, follow_redirects=True)
    assert response.status_code == 200
    assert "PDF에 적힌 쪽 번호와 파일의 실제 페이지가 다름" in response.get_data(as_text=True)
    for url in ("/m?v=chat", "/admin", "/?pick=1"):
        assert "PDF에 적힌 쪽 번호와 파일의 실제 페이지가 다름" in c.get(url).get_data(as_text=True)
    assert mobile.M().profile["company"] == original_company
    assert not any(x["file"] == "한쪽.pdf" for x in mobile.M().data["mails"])
    assert len(run.STATE["index"]) == 5 and not run.read_log()


@pytest.mark.parametrize("broken", [b'{"at":', b"\xff", b"[]", b"{}", b'{"version":[],"result":null}'])
def test_corrupt_log_keeps_good_rows_and_blocks_pc_mobile_and_reset(company, broken):
    run, mobile, c, recs = company
    log = Path(run.SEND_LOG)
    c.post("/send", data=payload(recs[0]))
    valid = log.read_bytes()
    c.post("/send", data=payload(recs[1]))
    good = log.read_bytes()
    original = valid + broken + b"\n" + good[len(valid):]
    log.write_bytes(original)
    for path in ("/admin", "/sent", "/c/데모카페/2026-07/", "/c/데모카페/2026-07/send",
                 "/statement/" + recs[2].record_id, "/m/confirm/2026-07"):
        result = c.get(path)
        assert result.status_code == 200 and "발송 이력" in result.text and "잠시" in result.text, path
    assert "2행" in c.get("/sent").text and len(D.completed(run.read_log())) == 2
    assert "지금 보내기 (모의)" not in c.get("/m/confirm/2026-07").text
    assert "이 명세서 발송 (모의)" not in c.get("/statement/" + recs[2].record_id).text
    assert c.post("/send", data=payload(recs[2])).status_code == 409
    for action in ("now", "reserve"):
        c.post("/m/confirm/2026-07", data={"do": action})
    mst = mobile.M()
    assert not mst.data["alimtalk"] and not mst.data.get("reserved")
    assert c.post("/m/reset").status_code == 409
    assert log.read_bytes() == original and len(mobile.M().profile["roster"]) == 5
    log.write_bytes(good)
    assert "이번에 보낼 명세서 3명" in c.get("/m/confirm/2026-07").text
    press_confirm(c, "2026-07", "now")
    assert len(D.completed(run.read_log())) == 5 and len(mobile.M().data["alimtalk"]) == 3


def test_history_line_missing_final_newline_is_preserved_and_separated(company):
    run, _, c, recs = company
    log = Path(run.SEND_LOG)
    c.post("/send", data=payload(recs[0]))
    valid = log.read_bytes().rstrip()
    log.write_bytes(valid)
    c.post("/send", data=payload(recs[1]))
    assert log.read_bytes().startswith(valid) and len(D.completed(run.read_log())) == 2


def test_bad_history_stops_reservation_and_cannot_issue_a_link(company):
    run, mobile, c, recs = company
    press_confirm(c, "2026-07", "reserve")
    mst = mobile.M()
    assert mst.data["reserved"]
    log = Path(run.SEND_LOG)
    log.write_bytes(b'{"at":')
    assert not mobile.fire_reservations(mst, force=True)
    assert not mst.data["reserved"] and not mst.data["alimtalk"] and not mst.data["sent"]
    assert log.read_bytes() == b'{"at":'


def test_unversioned_legacy_history_and_bad_amount_are_not_completed(company):
    run, _, c, recs = company
    c.post("/send", data=payload(recs[0]))
    old, = run.read_log()
    del old["version"]
    log = Path(run.SEND_LOG)
    log.write_text(json.dumps(old) + "\n", encoding="utf-8")
    assert not run.send_history().problem and not D.completed(run.read_log())
    assert "이전 기록" in c.get("/sent").text
    invalid = dict(old, net="NaN")
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps(invalid) + "\n")
    assert "2행" in c.get("/sent").text and run.read_log() == [old]


def test_write_failure_cannot_issue_links_or_complete_a_partial_batch(company, monkeypatch):
    import os
    run, mobile, c, recs = company
    c.post("/send", data=payload(recs[0]))
    log = Path(run.SEND_LOG)
    before = log.read_bytes()
    original_replace = os.replace
    def refused(src, dst):
        if Path(dst) == log:
            raise PermissionError
        return original_replace(src, dst)
    monkeypatch.setattr(os, "replace", refused)
    for path, args in (("/send", payload(recs[1])), ("/m/confirm/2026-07", confirm_data(c, "2026-07", "now"))):
        response = c.post(path, data=args)
        assert response.status_code == 409 and "저장하지 못했어요" in response.text
        assert log.read_bytes() == before
    assert not mobile.M().data["alimtalk"] and not mobile.M().data["sent"]
    assert not list(log.parent.glob("tmp*"))


def test_competing_history_change_keeps_newer_log(company):
    run, _, c, recs = company
    old_view = run.send_history()
    c.post("/send", data=payload(recs[0]))
    row, = run.read_log()
    with pytest.raises(run.HistoryError, match="이력이 바뀌었어요"):
        with old_view.batch() as entries:
            entries.append(row)
    assert run.read_log() == [row]


@pytest.mark.parametrize("when", ["2026-11-31T14:45", "2026-01-01", "24:96", None, {}])
def test_reservation_with_broken_time_does_not_fire(company, when):
    run, mobile, c, _ = company
    press_confirm(c, "2026-07", "reserve")
    mst = mobile.M()
    mst.data["reserved"]["2026-07"]["when"] = when
    mst.save()
    assert c.get("/m/confirm/2026-07").status_code == 200
    assert c.get("/m").status_code == 200
    assert not mobile.M().data["reserved"] and not mobile.M().data["alimtalk"] and not run.read_log()


def test_invalid_clock_does_not_turn_booking_into_immediate_send(company):
    run, mobile, c, _ = company
    mst = mobile.M()
    mst.profile["send_time"] = "잘못된 설정"
    mst.save()
    assert "예약 시각을 읽지 못했어요" in c.get("/m/confirm/2026-07").text
    c.post("/m/confirm/2026-07", data={"do": "reserve"})
    assert not mobile.M().data.get("reserved") and not run.read_log()


def test_due_reservation_after_pc_sent_all_does_not_create_blank_receipt(company):
    run, mobile, c, recs = company
    press_confirm(c, "2026-07", "reserve")
    for rec in recs:
        c.post("/send", data=payload(rec))
    mst = mobile.M()
    assert not mobile.fire_reservations(mst, force=True)
    assert len(run.read_log()) == 5 and not mst.data["reserved"] and not mst.data["alimtalk"]
    assert not mst.data["sent"] and "다시 보내지 않았어요" in mst.data["messages"][-1]["text"]


def test_concurrent_pc_and_mobile_use_one_completed_delivery_per_version(company):
    run, mobile, _, recs = company

    def pc_submit(r):
        return run.app.test_client().post("/send", data=payload(r)).status_code

    def phone_submit():
        with mobile.LOCK, run.app.test_request_context("/m"):
            mst = mobile.M()
            mobile.mock_send(mst, recs[0].workplace, recs[0].period)
            mst.save()

    with ThreadPoolExecutor(max_workers=6) as pool:
        first = pool.submit(pc_submit, recs[0])
        phone = pool.submit(phone_submit)
        statuses = list(pool.map(pc_submit, recs * 2))
        phone.result()
        assert [first.result(), *statuses] == [302] * 11
    done = [x for x in run.read_log() if x["result"].startswith("모의 발송 완료")]
    assert len(done) == 5 and {x["version"] for x in done} == {D.version(r) for r in recs}


def test_mobile_reset_keeps_pc_files_actions_and_sent_history(company):
    run, mobile, c, recs = company
    path = next(Path(run.UPLOADS).glob("*.csv"))
    raw = path.read_bytes()
    c.post("/send", data=payload(recs[0]))
    for _ in range(2):
        assert c.post("/m/upload", data={"file": (io.BytesIO(raw), path.name)}).status_code == 302
    assert not mobile.M().data["uploads"] and len(mobile.M().data["mails"]) == 1
    assert c.post("/m/reset").status_code == 302
    assert path.read_bytes() == raw and len(run.STATE["index"]) == 5
    assert len(D.completed(run.read_log())) == 1


def test_uploaded_statement_pair_requires_current_review_then_archives_pdf(company):
    import re
    run, _, c, _ = company
    pdf, xlsx = sorted((ROOT / "data" / "raw").glob("말랑솔분식_급여대장_2026-11.*"))
    c.post("/upload", data={"file": [(io.BytesIO(p.read_bytes()), p.name) for p in (pdf, xlsx)]})
    path = "/file/upload:" + pdf.name
    page = c.get(path)
    assert "4명의 생년월일이나 사번" in page.text
    co_path = "/c/말랑솔분식/2026-11/"
    assert "중복 확인 후 표시" in c.get(co_path).text
    assert "급여 내역 8건이 겹쳐서" in c.get(co_path + "send").text
    both = run._co_records("말랑솔분식", "2026-11")
    assert len(both) == 8 and all(run._repeated(r) for _, r in both)
    r = next(r for k, r in both if r.status == Status.CONFIRMED)
    c.post("/send", data=payload(r))
    assert not D.completed(run.read_log()) and "중복 확인" in run.read_log()[-1]["result"]
    token = re.search(r'name="revision" value="([a-f0-9]+)"', page.text)[1]
    url = path + "/use-original"
    data = dict(revision=token, identity="checked")
    assert c.post(url, data={"revision": token}).status_code == 400
    assert c.post(url, data=dict(data, revision="old")).status_code == 409
    source = Path(run.UPLOADS) / pdf.name
    source.write_bytes(b"changed")
    assert c.post(url, data=data).status_code == 409
    source.write_bytes(pdf.read_bytes())
    assert c.post(url, data=data).status_code == 302
    archived, = (Path(run.REVIEW_DIR) / "paired").rglob("*.pdf")
    assert not source.exists() and archived.read_bytes() == pdf.read_bytes()
    assert (Path(run.UPLOADS) / xlsx.name).read_bytes() == xlsx.read_bytes()
    assert "식별 정보 직접 대조 4명" in run.STORE.read_log()[-1]["reason"]
    assert "중복 확인 후 표시" not in c.get(co_path).text
    assert "4명에게 명세서를 보낼 수 있어요" in c.get(co_path).text


def test_mobile_duplicate_rows_pause_month_until_only_one_source_remains(company):
    run, mobile, c, recs = company
    raw = next(Path(run.UPLOADS).glob("*.csv")).read_bytes()
    c.post("/upload", data={"file": (io.BytesIO(raw), "추가.csv")})
    assert len(run._co_records("데모카페", "2026-07")) == 10
    assert "중복 내역 대조" in c.get("/admin").text
    for path in ["/m", "/m/archive", "/m/month/2026-07", "/m/confirm/2026-07"]:
        page = c.get(path)
        assert page.status_code == 200 and "중복 확인" in page.text
        assert "15,736,064" not in page.text
    c.post("/m/confirm/2026-07", data={"do": "now"})
    assert not run.read_log()
    assert c.post("/file/upload:추가.csv/remove").status_code == 302
    assert "7,868,032" in c.get("/m").text
    assert mobile.mock_send(mobile.M(), "데모카페", "2026-07") == 5


def test_mobile_same_name_revision_retains_source_and_checks_before_replace(company):
    run, mobile, c, recs = company
    path = sorted((ROOT / "data" / "demo").glob("*.csv"))[1]
    raw = path.read_bytes()
    name = "수당.csv"

    def post(data):
        assert c.post("/m/upload", data={"file": (io.BytesIO(data), name)}).status_code == 302

    post(raw)
    post(raw)
    assert len(mobile.M().data["mails"]) == 1
    post(b"broken")
    first = Path(run.UPLOADS) / name
    assert first.read_bytes() == raw
    changed = raw.replace("시간외수당".encode(), "연장수당".encode())
    assert changed != raw
    post(changed)
    m = mobile.M().data["mails"][-1]
    assert m["revision_of"] == name and m["file"] != name
    assert not first.exists() and (Path(run.OUT) / "mobile" / "versions" / name).read_bytes() == raw
    second = Path(run.UPLOADS) / m["file"]
    assert second.read_bytes() == changed and len(run._co_records("데모카페", "2026-08")) == 5
    # PC에서 같은 파일을 다시 교체했으면 초기화 대상에서 제외한다.
    second.write_bytes(raw)
    assert c.post("/m/reset").status_code == 302
    assert second.read_bytes() == raw


def test_mobile_does_not_merge_two_months_from_one_workbook(company):
    import csv
    run, mobile, c, _ = company
    book = openpyxl.Workbook()
    book.remove(book.active)
    for path in sorted((ROOT / "data" / "demo").glob("*.csv"))[1:3]:
        sheet = book.create_sheet()
        for row in csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))):
            sheet.append(row)
    data = io.BytesIO()
    book.save(data)
    data.seek(0)
    assert c.post("/m/upload", data={"file": (data, "여러달.xlsx")}).status_code == 302
    assert not mobile.M().data["mails"] and not mobile.M().data["scheduled"]
    assert len(run.STATE["results"]["upload:여러달.xlsx"].records) == 10
    assert "PC 화면" in mobile.M().data["messages"][-1]["text"]


def test_single_click_duplicate_post_and_updated_statement(company):
    run, mobile, c, recs = company
    r = recs[0]
    data = payload(r)
    assert "모의 발송 1건 완료" in c.post("/send", data=data, follow_redirects=True).text
    assert "모의 발송 0건 완료" in c.post("/send", data=data, follow_redirects=True).text
    first, second = run.read_log()
    assert first["contact"] == "p***@example.test" and second["result"].startswith("차단")
    assert "person@" not in c.get("/sent").text
    assert "발송 완료 · 이력 보기" in c.get("/statement/" + r.record_id).text
    r.net.value += 1
    assert "화면을 연 뒤" in c.post("/send", data=data, follow_redirects=True).text
    assert "이전 기록" in c.get("/sent").text
    assert len(D.completed(run.read_log())) == 1
    assert c.post("/send", data={"rid": r.record_id, "channel": "없는 채널"}).status_code == 400


def test_same_statement_sent_once_across_devices(company):
    run, mobile, c, recs = company
    c.post("/send", data=payload(recs[0]))
    assert "이번에 보낼 명세서 4명" in c.get("/m/confirm/2026-07").text
    press_confirm(c, "2026-07", "now")
    assert len(mobile.M().data["alimtalk"]) == 4
    assert len(D.completed(run.read_log())) == 5
    assert "이미 발송" in c.post("/send", data=payload(recs[1]), follow_redirects=True).text
    assert "새로 보낼 명세서" in c.get("/c/데모카페/2026-07/send").text
    assert len(D.completed(run.read_log())) == 5


def test_mobile_cannot_send_missing_duplicate_or_unidentified(company):
    run, mobile, c, recs = company
    r = recs[0]
    mst = mobile.M()
    roster = mst.profile["roster"]
    assert D.roster_phone(r, roster) and not D.roster_phone(r, roster * 2)
    roster[0]["phone"] = ""
    mst.save()
    assert "직원 번호 고치기" in c.get("/m/confirm/2026-07").text
    c.post("/m/confirm/2026-07", data={"do": "now"})
    c.post("/m/confirm/2026-01", data={"do": "now"})
    assert run.read_log() == [] and not mobile.M().data["sent"]
    r.employee.birth = None
    roster[0]["birth"] = None
    roster[0]["phone"] = "010-0000-0001"
    assert not D.roster_phone(r, roster)


def test_reservation_rechecks_phone_and_excludes_non_wages(company):
    run, mobile, c, recs = company
    recs[0].status = Status.EXCLUDED
    assert "이번에 보낼 명세서 4명" in c.get("/m/confirm/2026-07").text
    press_confirm(c, "2026-07", "reserve")
    mst = mobile.M()
    assert mst.data["reserved"]
    mst.profile["roster"][2]["phone"] = "010-0000-0123"
    assert not mobile.fire_reservations(mst, force=True)
    assert not mst.data["reserved"] and run.read_log() == []


@pytest.mark.parametrize("bad", ["empty", "no_action", "no_batch", "unknown", "duplicate", "other_action", "other_batch"])
def test_mobile_requires_explicit_displayed_choice(company, bad):
    run, mobile, c, _ = company
    data = confirm_data(c, "2026-07", "now")
    if bad == "empty":
        data.clear()
    elif bad == "no_action":
        del data["do"]
    elif bad == "no_batch":
        del data["batch"]
    elif bad == "unknown":
        data["do"] = "later"
    elif bad == "duplicate":
        data["do"] = ["now", "reserve"]
    elif bad == "other_action":
        data["do"] = "reserve"
    elif bad == "other_batch":
        data["batch"] = [data["batch"], "old"]
    page = c.post("/m/confirm/2026-07", data=data, follow_redirects=True)
    st = mobile.M().data
    assert not run.read_log() and not st["sent"] and not st["alimtalk"] and not st.get("reserved")
    assert page.status_code == 200 and "다시 확인해 주세요" in page.text


@pytest.mark.parametrize("action", ["reserve", "now"])
def test_mobile_reconfirms_if_pc_sent_to_one_person(company, action):
    run, mobile, c, recs = company
    data = confirm_data(c, "2026-07", action)
    c.post("/send", data=payload(recs[0]))
    page = c.post("/m/confirm/2026-07", data=data, follow_redirects=True)
    assert len(run.read_log()) == 1 and not mobile.M().data.get("reserved")
    assert "이번에 보낼 명세서 4명" in page.text and "다시 확인해 주세요" in page.text
    press_confirm(c, "2026-07", action)
    if action == "reserve":
        with run.app.test_request_context("/m"):
            assert mobile.fire_reservations(mobile.M(), force=True) == 4
    assert len(run.read_log()) == 5


def test_mobile_reconfirms_booking_time_and_double_press_is_safe(company):
    run, mobile, c, _ = company
    old = confirm_data(c, "2026-07", "reserve")
    mst = mobile.M()
    mst.profile["send_time"] = "12:34"
    mst.save()
    page = c.post("/m/confirm/2026-07", data=old, follow_redirects=True)
    assert not mobile.M().data.get("reserved")
    assert "다시 확인해 주세요" in page.text and "오후 12시 34분" in page.text
    fresh = confirm_data(c, "2026-07", "reserve")
    c.post("/m/confirm/2026-07", data=fresh)
    first = mobile.M().data
    assert first["reserved"]["2026-07"]["when"].endswith("12:34")
    c.post("/m/confirm/2026-07", data=fresh)
    assert mobile.M().data == first and not run.read_log()


@pytest.mark.parametrize("period", ["garbage", "2026-00", "2026-13", "2026-1", "미상"])
def test_invalid_period_links_do_not_send_or_crash(company, period):
    run, mobile, c, _ = company
    data = confirm_data(c, "2026-07", "now")
    for tab in ["month", "sent", "confirm", "diff"]:
        page = c.get(f"/m/{tab}/{period}", follow_redirects=True)
        assert page.status_code in (200, 404)
    c.post(f"/m/confirm/{period}", data=data)
    assert not run.read_log() and not mobile.M().data.get("reserved")


def test_old_link_cannot_display_replaced_row_or_namesake(company):
    run, mobile, c, recs = company
    recs[1].employee.name = recs[0].employee.name
    mst = mobile.M()
    mst.profile["roster"][1]["name"] = recs[0].employee.name
    assert mobile.mock_send(mst, "데모카페", "2026-07") == 5
    mst.save()
    token = next(iter(mst.data["alimtalk"]))
    assert c.get("/e/" + token).status_code == 200
    recs[0].net.value += 1
    assert c.get("/e/" + token).status_code == 404
    assert c.post("/e/" + token + "/dispute", data={"code": "tax"}).status_code == 404


@pytest.mark.parametrize("ext", ["xlsx", "csv"])
def test_roster_preview_needs_explicit_save(company, ext):
    run, mobile, c, recs = company
    original = copy.deepcopy(mobile.M().profile["roster"])
    table = [["사원명", "사번", "생년월일", "휴대폰 번호"], ["김가온", "E29", "19991201", "010-0000-0029"]]
    data = io.BytesIO()
    if ext == "xlsx":
        wb = openpyxl.Workbook()
        for row in table:
            wb.active.append(row)
        wb.save(data)
    else:
        data.write("\n".join(",".join(row) for row in table).encode("utf-8-sig"))
    data.seek(0)
    page = c.post("/m/roster", data={"do": "import", "roster": (data, "명부." + ext)})
    assert "1행을 읽었어요" in page.text and "1999-12-01" in page.text and "E29" in page.text
    assert mobile.M().profile["roster"] == original
    assert len(list(Path(run.UPLOADS).iterdir())) == 1

def _file_dispute(company, namesakes=False):
    run, mobile, c, recs = company
    mst = mobile.M()
    if namesakes:
        recs[1].employee.name = recs[0].employee.name
        mst.profile["roster"][1]["name"] = recs[0].employee.name
    assert mobile.mock_send(mst, "데모카페", "2026-07") == 5
    mst.save()
    token = next(iter(mst.data["alimtalk"]))
    page = c.post(f"/e/{token}/dispute", data={"code": "tax", "text": "개인문의 원문"}, follow_redirects=True)
    assert page.status_code == 200 and "개인문의 원문" in page.text
    return token


def _mark_corrected(c, status="정정 완료"):
    return c.post("/m/act", data={"action": "dispute_status", "args": json.dumps({"no": 1, "status": status})},
                  follow_redirects=True)


def test_follow_up_alert_opens_a_statement_and_duplicate_press_is_safe(company):
    run, mobile, c, recs = company
    token = _file_dispute(company)
    _mark_corrected(c)
    messages = mobile.M().data["alimtalk"]
    alert, latest = list(messages.items())[-1]
    assert latest["kind"] == "정정 안내" and alert != token
    page = c.get(f"/e/{alert}")
    assert page.status_code == 200 and "정정 완료" in page.text and "개인문의 원문" in page.text
    assert f"/e/{alert}" in c.get("/m/month/2026-07").text
    _mark_corrected(c)
    _mark_corrected(c, "확인 중")
    assert mobile.M().data["alimtalk"] == messages
    assert mobile.M().dispute(1)["status"] == "정정 완료" and len(run.read_log()) == 5


def test_dispute_follows_employee_when_rows_move_and_never_a_namesake(company):
    run, mobile, c, recs = company
    token = _file_dispute(company, namesakes=True)
    other = list(mobile.M().data["alimtalk"])[1]
    a, b = recs[:2]
    a.record_id, b.record_id = b.record_id, a.record_id
    for rec in (a, b):
        key, _ = run.STATE["index"][rec.record_id]
        run.STATE["index"][rec.record_id] = (key, rec)
    assert "개인문의 원문" not in c.get("/e/" + other).text
    assert "개인문의 원문" in c.get("/e/" + token).text
    draft = c.get("/m/dispute/1/mail")
    assert draft.status_code == 200 and a.employee.birth in draft.text and b.employee.birth not in draft.text
    _mark_corrected(c)
    latest = list(mobile.M().data["alimtalk"].values())[-1]
    assert latest["version"] == D.version(a) and latest["rid"] == a.record_id


@pytest.mark.parametrize("remove", [True, False])
def test_unavailable_disputed_statement_does_not_make_mail_or_close_ticket(company, remove):
    run, mobile, c, recs = company
    token = _file_dispute(company)
    if remove:
        run.STATE["index"].pop(recs[0].record_id)
        for result in run.STATE["results"].values():
            result.records.remove(recs[0])
    else:
        recs[0].net.value += 100
    old = copy.deepcopy(run.STORE.data["inquiries"])
    for response in (c.get("/m/dispute/1/mail"), c.post("/m/dispute/1/mail", data={"subject": "이전 초안"})):
        assert response.status_code == 409 and "접수 당시" in response.text
    assert old == run.STORE.data["inquiries"]
    _mark_corrected(c)
    assert len(mobile.M().data["alimtalk"]) == 5 and mobile.M().dispute(1)["status"] == "접수"
    for url in ("/m/month/2026-07", "/m/sent/2026-07"):
        assert f'href="/e/{token}"' not in c.get(url).text


def test_resending_correction_does_not_close_namesake_dispute(company):
    run, mobile, c, recs = company
    _file_dispute(company, namesakes=True)
    mst = mobile.M()
    mst.dispute(1)["revised"] = "급여수정.csv"
    for r in recs[:2]:
        r.net.value += 100
    for i, state in ((1, "접수"), (0, "정정 완료")):
        keys = [mobile._vkey("2026-07", recs[i].employee)]
        assert mobile.mock_send(mst, "데모카페", "2026-07", kind="정정 안내", only=keys) == 1
        assert mst.dispute(1)["status"] == state
        mst.save()
        notice = list(mst.data["alimtalk"])[-1]
        assert ("개인문의 원문" in c.get("/e/" + notice).text) == (i == 0)

def test_dispute_comparison_skips_skipped_month_and_conflicting_id(company):
    run, mobile, c, recs = company
    rec = recs[0]
    current = copy.deepcopy(rec)
    current.period = "2026-09"
    assert mobile._prev_same_person(current, rec.workplace, current.period)[0] is None
    current.period = "2026-08"
    assert mobile._prev_same_person(current, rec.workplace, current.period)[0] is rec
    current.employee.emp_no = "E-32"
    rec.employee.emp_no = "E-17"
    assert mobile._prev_same_person(current, rec.workplace, current.period)[0] is None
    rec.employee.emp_no = "E-32"
    recs[1].employee = copy.deepcopy(rec.employee)
    assert mobile._prev_same_person(current, rec.workplace, current.period)[0] is None
