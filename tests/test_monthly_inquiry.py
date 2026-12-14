"""docs/26 · 모바일 사무소 문의는 한 번만 기록하고 검토 항목을 임의 해제하지 않는다."""
import io
import json
from pathlib import Path
import re

import pytest

from test_delivery import company
from test_team_ledgers import DIR, path
from jober_payroll.schema import Status

URL = "/m/office/2026-12"


@pytest.fixture
def office(company):
    if not Path(DIR).is_dir():
        pytest.skip("팀원 시험 파일 없음")
    run, mobile, c, _ = company
    source = Path(path("08"))
    res = c.post("/upload", data={"file": (io.BytesIO(source.read_bytes()), source.name)})
    assert res.status_code == 302
    rows = [r for _, r in run.STATE["index"].values() if r.file == source.name]
    assert len(rows) == 12
    assert c.get(URL).status_code == 404  # 다른 회사 자료가 PC에 있어도 폰에서는 열리지 않음
    m = mobile.M()
    wp = rows[0].workplace
    m.profile.update(company=wp, office="세무법인 시연", office_addr="demo@example.test")
    with run.app.test_request_context("/m"):
        mobile.review_period(m, wp, "2026-12")
    m.save()
    return run, mobile, c, rows


def _form(c):
    text = c.get(URL).get_data(as_text=True)
    return dict(revision=re.search(r'name="revision" value="(\w+)"', text)[1],
                office="세무법인 시연", subject="12월 검토 부탁드립니다", body="검토하고 수정한 초안")


def test_grouped_questions_keep_office_language_and_locations(office):
    run, mobile, c, rows = office
    home = c.get("/m").get_data(as_text=True)
    assert home.count("사무소에 확인할 6가지") == 1 and "참고 · 4대보험 고지액 차이 3건" in home
    assert "12월 급여 · 11명" in home
    assert "초안 데이터" in home and "00_표지_공지사항" in home
    assert not any(x["kind"] == "question" for x in mobile.M().data["messages"])
    text = c.get(URL).get_data(as_text=True)
    for expected in ("2026년 12월 급여대장 확인 요청 (6건)", "세무법인 시연 담당자님께", "6. 색으로 표시한 칸",
                     "오나라 지급총액 2,900,000원 · 항목 합과 100,000원 차이 [L46]", "190,000×14일’ [D55]",
                     "140,000×6일’ [D59]", "2026-12-18 퇴사", "2026-12-14 입사", "-63,400원 [J17]",
                     "이수진 연장근로수당 220,000원 [F16]", "이수진 야간근로수당 84,000원 [F30]",
                     "[참고] 4대보험", "급여 124,720원 / 고지 216,000원", "D10·E10"):
        assert expected in text, expected
    assert text.count("64행") == text.count("50행") == 1
    assert all(x not in text for x in ("유재석", "TEST-999", "NC-112", "2,660,000원 차이", "840,000원 차이",
                                        "확인 처리", "숨긴 행을 제외"))
    assert not run.STORE.data["inquiries"] and "2026-12" not in mobile.M().data.get("scheduled", {})


def test_double_post_one_receipt_no_release(office):
    run, mobile, c, rows = office
    form = _form(c)
    before = [(r.status, list(r.questions)) for r in rows]
    for _ in range(2):
        response = c.post(URL, data=form, follow_redirects=True)
        assert response.status_code == 200
        home = response.get_data(as_text=True)
        assert home.count("문의 기록 보기") == 1 and "사무소에 확인할 6가지" not in home
        assert home.count("답변 확인·직원별 검토") == 1
        assert [(r.status, r.questions) for r in rows] == before
    assert sum(r.status == Status.REVIEW for r in rows) == 11
    assert run._locked_files(run._co_files(rows[0].workplace, rows[0].period))
    assert len(run.STORE.data["inquiries"]) == 1
    entry = run.STORE.data["inquiries"][0]
    assert entry["kind"] == "월별 문의" and entry["revision"] == form["revision"] and entry["n"] == 6
    assert not mobile.M().data.get("asked") and not run.read_log()
    copy = c.get(URL).get_data(as_text=True)
    assert "검토하고 수정한 초안" in copy and 'id="mailto"' not in copy
    run.load_all()
    assert "문의 기록 보기" in c.get("/m").get_data(as_text=True)
    rows = [r for _, r in run.STATE["index"].values() if r.period == "2026-12"]
    rows[0].questions.append("기본급 일할 계산")
    assert "문의 기록 보기" not in c.get("/m").get_data(as_text=True)
    assert "검토하고 수정한 초안" not in c.get(URL).get_data(as_text=True)


@pytest.mark.parametrize("change", ["revision", "contact", "amount", "other", "blank"])
def test_old_and_incomplete_drafts_are_not_recorded(office, change):
    run, mobile, c, rows = office
    form = _form(c)
    m = mobile.M()
    if change == "revision":
        del form["revision"]
    elif change == "amount":
        rows[0].net.value += 1
    elif change == "other":
        m.profile["company"] = "데모카페"
        m.save()
    elif change == "contact":
        m.profile["office_addr"] = "other@example.test"
        m.save()
    elif change == "blank":
        form["body"] = "   "
    assert c.post(URL, data=form).status_code == {"other": 404, "blank": 400}.get(change, 409)
    assert not run.STORE.data["inquiries"] and not mobile.M().data.get("office_months")


def test_advisory_without_holds_does_not_create_todo(company):
    run, mobile, c, rows = company
    rows[0].notice_diffs = [dict(sheet="비교", left="D6", right="E6", label="국민연금", payroll=500, notice=0)]
    home = c.get("/m").get_data(as_text=True)
    assert "참고 · 4대보험 고지액 차이 1건" in home and "사무소에 확인할" not in home
    assert c.get("/m/office/2026-07").status_code == 404
    assert all(r.status == Status.CONFIRMED for r in rows)


def test_individual_follow_up_uses_selected_question_not_grouped_first(company):
    run, mobile, c, rows = company
    r = rows[0]
    r.status = Status.REVIEW
    r.questions = ["연장 10,000원의 계산방법 근거(시간)가 원본에 없음", "헤더 없는 칸에 숫자 77,777"]
    m = mobile.M()
    assert mobile.ask_next(m, r.workplace, r.period, [(None, r)], bundled=True)
    m.save()
    msg = m.data["messages"][-1]
    button = msg["chips"][0]
    assert button["args"]["code"] == "unread_cell"
    c.post("/m/act", data=dict(action=button["action"], args=json.dumps(button["args"]), mid=msg["id"]))
    assert [v["q"] for v in mobile.M().data["asked"].values()] == [r.questions[1]]
