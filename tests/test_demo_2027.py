"""최종 시연 대본(2027년 1~6월, data/demo2027)이 처음부터 끝까지 그대로 도는지.

세무사 메일 도착 → 확인 → 발송(사람이 누름) → 일부러 틀린 달: 3월 실수령액 오타 · 4월 신입·동명이인 ·
5월 식대 누락(직원 이의제기 → 수정본 → 정정본) · 6월 '테스트' 줄. 알림톡·메일은 모두 모의.
"""
import json
import os
import sys

import pytest
from mobile_form import press_confirm, alert_data, revision

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = str(tmp_path_factory.mktemp("demo2027"))
    old = {k: os.environ.get(k) for k in ("JOBER_DEMO_DIR", "JOBER_DEMO_OFFICE_PHONE")}
    os.environ["JOBER_DEMO_DIR"] = os.path.join("data", "demo2027")
    os.environ["JOBER_DEMO_OFFICE_PHONE"] = "010-0000-9999"
    old_argv, sys.argv = sys.argv, ["run.py"]
    sys.path.insert(0, os.path.join(ROOT, "app"))
    import run  # noqa: E402
    from jober_payroll import review as RV
    import mobile  # noqa: E402
    saved = (run.OUT, run.UPLOADS, run.SEND_LOG, run.REVIEW_DIR, run.STORE)
    run.OUT, run.UPLOADS = tmp, os.path.join(tmp, "uploads")
    run.SEND_LOG, run.REVIEW_DIR = os.path.join(tmp, "send_log.jsonl"), os.path.join(tmp, "review")
    run.STORE = RV.Store(run.REVIEW_DIR)
    run.STATE["processed_at"] = None
    yield run, mobile, run.app.test_client()
    run.OUT, run.UPLOADS, run.SEND_LOG, run.REVIEW_DIR, run.STORE = saved
    sys.argv = old_argv
    for k, v in old.items():
        os.environ[k] = v if v is not None else ""


def _press(c, mobile, label):
    for m in reversed(mobile.M().data["messages"]):
        if m["used"]:
            continue
        for ch in m["chips"]:
            if label in ch["label"]:
                c.post("/m/act", data={"action": ch["action"], "args": json.dumps(ch["args"]), "label": ch["label"], "mid": m["id"]})
                return
    raise AssertionError(f"칩 없음: {label}")


def _act(c, action, **args):
    c.post("/m/act", data={"action": action, "args": json.dumps(args)})


def _bots(mobile, n=8):
    return "\n".join(m["text"] for m in mobile.M().data["messages"][-n:] if m["who"] == "bot")


def test_demo_2027_full_story(env):
    run, mobile, c = env
    c.get("/m")
    for lab in ["네, 시작", "전용 주소로", "첫 메일 도착", "맞아요", "시연용 연락처", "시연용 번호", "좋아요"]:
        _press(c, mobile, lab)
    st = mobile.M().data
    assert st["stage"] == "ready"
    assert st["profile"]["contacts"][0]["phone"] == "010-0000-9999"           # 세무사 번호는 .env/환경변수에서
    # 1월: 평소대로 → 사람이 눌러 보냄
    assert "2027-01" in st["scheduled"] and "2027-01" not in st["sent"]
    press_confirm(c, "2027-01", "now")
    # 2월: 처음 보는 열 → 한 번 정하면 다음 달부터
    _act(c, "next_mail")
    _press(c, mobile, "다음 달부터 자동")
    press_confirm(c, "2027-02", "now")
    # 3월: 박나우 실수령액 오타 → 박나우만 보류, 숫자로 설명
    _act(c, "next_mail")
    assert "5명 중 4명은 확정" in _bots(mobile)
    assert "1,497,350원인데, 급여대장 실지급액 칸은 1,502,350원" in _bots(mobile)
    assert _bots(mobile).count("규칙대로 처리") == 1                           # 규칙 안내는 처음 한 번만
    draft_url = "/m/office/2027-03"
    home = c.get("/m").text
    assert draft_url in home and "1,502,350원" in home
    mail = c.get(draft_url)
    assert mail.status_code == 200 and "박나우" in mail.text
    for stamp, expected in [("old", 409), (revision(mail.text), 302)]:
        response = c.post(draft_url, data={"subject": "확인", "body": "박나우 실지급액 확인 요청", "revision": stamp})
        assert response.status_code == expected
        assert len(mobile.M().data.get("asked", {})) == int(expected == 302)
    with open(run.STORE.log_path, encoding="utf8") as f:
        assert "박나우 실지급액 확인 요청" in f.read()
    _act(c, "next_mail")                                                       # 3월 수정본
    assert "박나우 님 건은 수정본에서 해결" in _bots(mobile)
    assert "규칙대로 처리" not in _bots(mobile, 4)
    press_confirm(c, "2027-03", "now")
    assert mobile.M().data["sent"]["2027-03"]["n"] == 5
    # 4월: 신입 + 동명이인 (이름만 같으면 묶지 않음)
    _act(c, "next_mail")
    titles = [x["title"] for x in mobile.M().data["alerts"]["2027-04"]["items"]]
    assert "새 직원 정다온" in titles and "새 직원 김영우 (동명이인)" in titles
    kims = [r for _, r in mobile.company_recs("데모카페", "2027-04") if r.employee.name == "김영우"]
    assert len(kims) == 2 and len({r.employee.birth for r in kims}) == 2
    c.post("/m/act", data=alert_data(c.get("/m").text))
    # 확인 버튼은 신규 직원 번호를 저장하지 않는다. 명부에서 빈 두 줄을 대조한 다음 저장한다.
    assert len(mobile.M().profile["roster"]) == 5
    address = "/m/roster?period=2027-04"
    page = c.get(address)
    assert "신입 2명 시연용 번호 채우기" in page.text
    old = mobile.M().profile["roster"]
    new = mobile._roster_suggestions(old, [r for _, r in mobile.company_recs("데모카페", "2027-04")])
    assert {r["name"] for r in new} == {"김영우", "정다온"}
    for n, row in enumerate(new, 6):
        row["phone"] = f"010-0000-000{n}"
    form = {k: [r[k] for r in new + old] for k in ("name", "birth", "emp_no", "phone")}
    assert c.post(address, data=dict(form, revision=revision(page.text))).status_code == 302
    press_confirm(c, "2027-04", "now")
    assert mobile.M().data["sent"]["2027-04"]["n"] == 7
    # 5월: 윤동우 식대 누락 — 검산은 맞아서 그대로 보냄 → 직원이 알림톡 보고 이의제기
    _act(c, "next_mail")
    import re
    for url in ["/m/month/2027-05", "/c/데모카페/2027-05/"]:
        section = c.get(url).text.split('id="month-compare">')[1].split("</details>")[0]
        assert "윤동우 · 식대" in section and "지난 두 달 매월 100,000원" in section
        assert "지급 항목 변동 1건" in section and "-100,000원" in section
        links = re.findall(r'href="([^"]+)"', section)
        assert len(links) == 3
        for href in links:
            page = c.get(href.replace("&amp;", "&"))
            assert page.status_code == 200 and "윤동우" in page.text
    assert len(run.read_log()) == 22 and not mobile.todos(mobile.M())
    press_confirm(c, "2027-05", "now")
    page = c.get("/m/sent/2027-05").get_data(as_text=True)
    assert page.count("임금명세서 발급 안내") == 7 and "지급일 : 2027-05-25" in page
    tok = next(t for t, a in mobile.M().data["alimtalk"].items() if a["period"] == "2027-05" and a["name"] == "윤동우")
    assert "식대" not in c.get(f"/e/{tok}").get_data(as_text=True)
    c.post(f"/e/{tok}/dispute", data={"code": "pay", "text": "5월 식대 10만원이 빠졌어요."})
    d = mobile.M().data["disputes"][-1]
    assert d["name"] == "윤동우" and not d["to_office"]                         # 담당자에게만
    mail = c.get(f"/m/dispute/{d['no']}/mail").get_data(as_text=True)
    assert "식대 이번 달 없음 (지난달 100,000원)" in mail
    _act(c, "next_mail")                                                       # 5월 수정본
    assert "식대 0원 → 100,000원" in _bots(mobile)
    assert "윤동우 · 식대" not in c.get("/m/month/2027-05").text
    assert c.get(links[-1]).status_code == 409
    corr = mobile.M().data["corrections"]["2027-05"]
    assert len(corr) == 1 and "윤동우" in corr[0]
    press_confirm(c, "2027-05", "now")
    st = mobile.M().data
    assert [a["kind"] for a in st["alimtalk"].values() if a["period"] == "2027-05" and a["name"] == "윤동우"] == ["명세서", "정정 안내"]
    assert st["disputes"][-1]["status"] == "정정 완료"
    page = c.get("/m/sent/2027-05").get_data(as_text=True)
    assert "정정 임금명세서 재발급 안내" in page and page.count("지급일 : 2027-05-25") == 8   # 수정본 뒤에도 옛 알림톡이 행을 잃지 않음
    # 6월: '테스트' 줄 → 묻기 → 수정본에서 빠짐 → 7명 보냄
    _act(c, "next_mail")
    al = mobile.M().data["alerts"]["2027-06"]["items"][0]
    assert al["code"] == "noid:테스트"
    ask = f"/m/ask/2027-06/{al['code']}"
    c.post(ask, data={"subject": "s", "body": "b", "revision": revision(c.get(ask).text)})
    _act(c, "next_mail")
    assert "‘테스트’ 행은 수정본에서 빠졌어요" in _bots(mobile)
    press_confirm(c, "2027-06", "now")
    assert {k: v["n"] for k, v in mobile.M().data["sent"].items()} == {
        "2027-01": 5, "2027-02": 5, "2027-03": 5, "2027-04": 7, "2027-05": 7, "2027-06": 7}
    _act(c, "next_mail")
    assert "더 온 메일이 없어요" in _bots(mobile, 2)
    assert not mobile.todos(mobile.M())                                        # 끝나면 할 일 없음
