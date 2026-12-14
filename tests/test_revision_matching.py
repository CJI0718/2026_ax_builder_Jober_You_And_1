"""모바일 수정본과 이전 판 비교. 원본 셀 판독 이후의 행 순서·동명이인·발송 대상만 시험한다."""
from copy import deepcopy
import csv
from decimal import Decimal
import io
from pathlib import Path
import random
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from jober_payroll import assistant, delivery
from jober_payroll.schema import Amount, Employee, ItemKind, LineItem, PayrollRecord, SourceRef, Status

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import mobile
from mobile_form import confirm_data, press_confirm
from test_mobile_dispute_revision import env

WP, PERIOD = "가상 공방", "2026-11"
CASES = ("행 재배치", "사번만", "생년월일 동일", "사번 변경", "사번과 생일 충돌", "이름만 양쪽", "이름만 두 명",
         "중복 행", "사번 보강", "다른 파일 동시", "연속 두 번", "정정 철회", "지급일 변경", "근태만 변경")


def payroll(rng, i):
    name = f"가상직원{i}"
    source = SourceRef("기존.csv", row=i+2, col=3)
    pay = Decimal(rng.randrange(2100000, 3500000, 100))
    amount = Amount(pay, source)
    return PayrollRecord(f"orig{i}", "기존.csv", "가로표", WP, "표지", PERIOD, "제목",
                         "2026-11-26", "제목", Employee(name, f"1991-04-{i+1:02d}", f"N-{i:03d}"),
                         items=[LineItem(ItemKind.PAY, "기본급", "기본급", amount)], gross=deepcopy(amount),
                         deduction_total=Amount(Decimal(0), source), net=deepcopy(amount), file_sha="old",
                         attendance={"월근로시간": Amount(Decimal(150), source)}, status=Status.CONFIRMED)


def edit(row, delta):
    for amount in [row.items[0].amount, row.gross, row.net]:
        amount.value += delta


def compare(case, seed, tmp_path):
    rng = random.Random(seed)
    initial = [payroll(rng, i) for i in range(rng.randint(4, 10))]
    a, b = initial[:2]
    if case in ("생년월일 동일", "이름만 두 명", "중복 행"):
        b.employee.name = a.employee.name
        b.employee.birth = a.employee.birth
    if case == "중복 행":
        b.employee.emp_no = a.employee.emp_no
    if case == "사번만":
        a.employee.birth = None
    if case == "사번 보강":
        a.employee.emp_no = None
    if case in ("이름만 양쪽", "이름만 두 명"):
        for row in initial[:2 if case == "이름만 두 명" else 1]:
            row.employee.birth = row.employee.emp_no = None
    mst = assistant.MobileStore(str(tmp_path))
    mst.profile.update(company=WP)
    log = [dict(version=delivery.version(r), result="모의 발송 완료") for r in initial]
    mst.data["sent"][PERIOD] = {"at": "2026-11-26", "n": len(initial)}
    state = dict(results={}, paths={}, index={})
    api = SimpleNamespace(STATE=state, STORE=SimpleNamespace(log=lambda row: None), _pkey=lambda r: r.period,
                          read_log=lambda: log)
    delta = rng.randint(1, 99999)
    first = deepcopy(initial)
    if case == "사번 변경":
        first[0].employee.emp_no = "N-900"
    if case == "사번과 생일 충돌":
        first[0].employee.birth = "1994-05-16"
    if case == "사번 보강":
        first[0].employee.emp_no = "N-000"
    if case == "지급일 변경":
        first[0].pay_date = "2026-11-27"
    elif case == "근태만 변경":
        first[0].attendance["월근로시간"].value += 1
    elif case != "행 재배치":
        edit(first[0], delta)
    versions = [first]
    if case == "연속 두 번":
        versions.append(deepcopy(first))
        edit(versions[1][1], delta * 2)
    elif case == "정정 철회":
        versions.append(deepcopy(initial))
    previous = initial
    with patch.object(mobile, "R", api):
        for n, rows in enumerate(versions):
            state["results"]["old"] = SimpleNamespace(records=previous)
            old = mobile.snapshot(WP, PERIOD, "old")
            if len(old) != len(previous):
                return "이전 판 행 소실"
            rng.shuffle(rows)
            for i, row in enumerate(rows):
                row.record_id, row.file, row.file_sha = f"new{i}", f"수정{n}.csv", f"file{n}"
            scope = [("new", row) for row in rows]
            if case == "다른 파일 동시":
                scope.append(("unrelated", payroll(rng, 14)))
            api._co_records = lambda wp, period: scope
            rev = mobile.compare_versions(mst, WP, PERIOD, old, previous[0].file, rows[0].file)
            previous = rows
    if case in ("사번 변경", "사번과 생일 충돌", "중복 행", "이름만 두 명"):
        count = 2 if case in ("중복 행", "이름만 두 명") else 1
        if rev["changed"] or len(rev["removed"]) != count or len(rev["added"]) != count:
            return "사람 혼동"
        return ""
    if rev["removed"] or rev["added"]:
        return "가짜 추가·삭제"
    if case == "이름만 양쪽":
        return "" if rev["soft"] and not mst.data.get("corrections", {}).get(PERIOD) else "이름으로 단정"
    if case == "사번 보강":
        return "" if not rev["soft"] and rev["changed"] else "같은 생일 비교 실패"
    if case == "행 재배치" and rev["changed"]:
        return "행 이동을 변경으로 봄"
    if case == "사번만" and not any(x["label"] == "기본급" for x in rev["changed"]):
        return "변경 누락"
    want = set() if case in ("행 재배치", "정정 철회") else {mobile._vkey(PERIOD, a.employee)}
    if case == "연속 두 번":
        want.add(mobile._vkey(PERIOD, b.employee))
    if set(mst.data.get("corrections", {}).get(PERIOD, [])) != want:
        return "정정본 대상 오류"
    if case in ("지급일 변경", "근태만 변경") and not rev.get("detail_changes"):
        return "변경 내용 누락"
    return ""


@pytest.mark.parametrize("case", CASES)
def test_same_period_replacements_do_not_mix_people_or_lose_unsent_corrections(case, tmp_path):
    for seed in range(52411, 52416):
        assert not (problem := compare(case, seed, tmp_path)), (seed, problem)


def _upload(c, csv_file, label, deltas=(), *, pay=None):
    rows = list(csv.reader(io.StringIO(Path(csv_file).read_text(encoding="utf-8-sig"))))
    if pay:
        rows[0][0] = rows[0][0].replace("2026-07-25", pay)
    for i, delta in deltas:
        for column in ("식대", "세전 급여", "세후 지급액"):
            col = rows[1].index(column)
            for row in (rows[i+2], rows[-1]):
                row[col] = f"{int(row[col].replace(',', '')) + delta:,}"
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    response = c.post("/m/upload", data={"file": (io.BytesIO(buf.getvalue().encode("utf-8-sig")), label + ".csv")})
    assert response.status_code == 302


@pytest.mark.parametrize("case", ["keep", "cancel", "date"])
def test_two_corrections_from_mobile_upload_and_old_confirmation(env, case):
    run, app, c = env
    c.get("/m")
    c.post("/m/try")
    p = "2026-07"
    press_confirm(c, p, "now")
    assert len(run.read_log()) == 5
    demo = app.demo_files()[0]
    _upload(c, demo, "가상1", [(0, 10000)])
    first = confirm_data(c, p, "now")
    assert len(app.M().data["corrections"][p]) == 1
    if case == "keep":
        _upload(c, demo, "가상2", [(0, 10000), (1, 5000)])
    elif case == "cancel":
        _upload(c, demo, "가상2")
    else:
        _upload(c, demo, "가상2", pay="2026-07-24")
    assert c.post("/m/confirm/" + p, data=first).status_code == 302
    assert len(run.read_log()) == 5
    assert c.get("/m").text.count('href="/m/diff/2026-07"') == 1
    assert "최신 비교 보기" in c.get("/m/diff/2026-07?v=1").text
    assert "정정본 보낼 사람 확인" not in c.get("/m/diff/2026-07?v=1").text
    for invalid in ("0", "-1", "3", "broken"):
        assert c.get("/m/diff/2026-07?v=" + invalid).status_code == 404
    pending = app.M().data["corrections"].get(p, [])
    assert len(pending) == {"keep": 2, "cancel": 0, "date": 5}[case]
    if case == "cancel":
        assert "정정본 보내기" not in c.get("/m/confirm/" + p).text
        return
    if case == "date":
        for url in ("/m/diff/" + p, "/m/confirm/" + p):
            assert "2026-07-25" in c.get(url).text and "2026-07-24" in c.get(url).text
    else:
        assert "직전 파일과 같지만" in c.get("/m/confirm/" + p).text
    press_confirm(c, p, "now")
    history = run.read_log()
    assert "정정본 보낼 사람 확인" not in c.get("/m/diff/2026-07").text
    assert "수정본 도착" not in c.get("/m").text
    assert len(history) == 5 + len(pending)
    assert len({h["version"] for h in history}) == len(history)
    if case == "keep":
        assert {h["name"] for h in history if h["kind"] == "정정 안내"} == {"하현빈", "박나우"}
