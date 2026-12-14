"""실제 메일 연결(IMAP) 흐름 — 가짜 IMAP 서버로 돌린다 (인터넷·실제 계정 없음).

확인하는 것: 받은편지함을 읽기 전용으로 열고(PEEK), 급여대장을 보내는 곳을 찾아 묻고,
첨부는 엔진으로, 본문 특이사항은 원문 그대로 담당자 카드로. 비밀번호는 상태 파일에 남지 않는다.
"""
import json
import os
import sys
from email.message import EmailMessage
from email.utils import format_datetime
from datetime import datetime, timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO = os.path.join(ROOT, "data", "demo")
OFFICE = "tax@example.com"
PW = "app-pass-for-test"


def _demo(name_part):
    fn = next(f for f in os.listdir(DEMO) if name_part in f)
    with open(os.path.join(DEMO, fn), "rb") as f:
        return fn, f.read()


def _mail(n, frm, subject, body, files=(), days_ago=1):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = frm, "owner@naver.com", subject
    m["Message-ID"] = f"<t{n}@example.com>"
    m["Date"] = format_datetime((datetime.now() - timedelta(days=days_ago)).astimezone())
    m.set_content(body)
    for fn, data in files:
        m.add_attachment(data, maintype="application", subtype="octet-stream", filename=fn)
    return m.as_bytes()


class FakeIMAP:
    """imaplib.IMAP4_SSL 대신. 무엇을 불렀는지 기록한다."""
    box = []                  # [(uid, raw)]
    log = []

    def __init__(self, host, port):
        self.log.append(("connect", host))

    def login(self, user, pw):
        self.log.append(("login", user))
        if pw != PW:
            import imaplib
            raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")

    def select(self, box, readonly=False):
        self.log.append(("select", box, readonly))
        return "OK", [str(len(self.box)).encode()]

    def uid(self, cmd, *args):
        self.log.append(("uid", cmd) + tuple(str(a) for a in args))
        if cmd == "search":
            return "OK", [b" ".join(str(u).encode() for u, _ in self.box)]
        if cmd == "fetch":
            u = args[0].decode() if isinstance(args[0], bytes) else str(args[0])
            raw = next(r for x, r in self.box if str(x) == u)
            return "OK", [(f"{u} (BODY[] {{{len(raw)}}}".encode(), raw), b")"]
        raise AssertionError(f"읽기 말고 다른 명령: {cmd}")

    def logout(self):
        self.log.append(("logout",))

    # 쓰기 명령이 불리면 바로 실패
    def store(self, *a):
        raise AssertionError("STORE (읽음 표시·플래그 변경) 금지")

    def expunge(self, *a):
        raise AssertionError("EXPUNGE 금지")


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = str(tmp_path_factory.mktemp("mobile_mail"))
    old_argv = sys.argv
    sys.argv = ["run.py"]
    sys.path.insert(0, os.path.join(ROOT, "app"))
    import run  # noqa: E402
    from jober_payroll import review as RV
    import mobile  # noqa: E402
    import mailconn  # noqa: E402
    saved = (run.OUT, run.UPLOADS, run.SEND_LOG, run.REVIEW_DIR, run.STORE)
    run.OUT, run.UPLOADS = tmp, os.path.join(tmp, "uploads")
    run.SEND_LOG, run.REVIEW_DIR = os.path.join(tmp, "send_log.jsonl"), os.path.join(tmp, "review")
    run.STORE = RV.Store(run.REVIEW_DIR)
    run.STATE["processed_at"] = None
    secrets = {}
    old = (mailconn._connect, mailconn.save_secret, mailconn.load_secret)
    mailconn._connect = FakeIMAP
    mailconn.save_secret = lambda a, p: secrets.__setitem__(a, p)
    mailconn.load_secret = lambda a: secrets.get(a)
    yield run, mobile, run.app.test_client()
    mailconn._connect, mailconn.save_secret, mailconn.load_secret = old
    run.OUT, run.UPLOADS, run.SEND_LOG, run.REVIEW_DIR, run.STORE = saved
    sys.argv = old_argv


def _msgs(mobile):
    return mobile.M().data["messages"]


def _press(c, mobile, label_part):
    for m in reversed(_msgs(mobile)):
        if m["used"]:
            continue
        for ch in m["chips"]:
            if label_part in ch["label"]:
                r = c.post("/m/act", data={"action": ch["action"], "args": json.dumps(ch["args"]),
                                           "label": ch["label"], "mid": m["id"]})
                assert r.status_code == 302
                return ch
    raise AssertionError(f"칩 없음: {label_part}")


def test_mail_connect_pick_office_and_read_body(env):
    run, mobile, c = env
    c.post("/m/reset")
    c.get("/m")
    FakeIMAP.log.clear()
    FakeIMAP.box = [
        (1, _mail(1, "광고 <ad@shop.example>", "12월 특가", "특가 안내", days_ago=5)),
        (2, _mail(2, f"세무법인 테스트 <{OFFICE}>", "데모카페 7월 급여대장 송부",
                  "안녕하세요, 7월 급여대장 보내드립니다.\n하현빈 님 식대는 회사 계산과 10원 차이가 있어 세무법인 자료로 업데이트 필요합니다.\n"
                  "감사합니다.\n\n-----Original Message-----\n이전 메일 인용 하현빈 999원",
                  [_demo("2026-07"), ("4대보험_고지.txt", b"not a payroll")], days_ago=3)),
    ]

    # 시작 → 네이버: 비밀번호는 채팅이 아니라 로그인 화면으로
    _press(c, mobile, "네, 시작")
    _press(c, mobile, "내 메일 연결")
    _press(c, mobile, "네이버")
    last = _msgs(mobile)[-1]
    assert last["link"]["href"].startswith("/m/mail/connect")
    page = c.get(last["link"]["href"]).get_data(as_text=True)
    assert 'type="password"' in page and "IMAP" in page

    # 틀린 비밀번호 → 화면에 이유, 단계 그대로
    r = c.post("/m/mail/connect", data={"provider": "네이버 메일", "addr": "owner@naver.com", "pw": "wrong"})
    assert r.status_code == 200 and "로그인이 안 됐어요" in r.get_data(as_text=True)

    r = c.post("/m/mail/connect", data={"provider": "네이버 메일", "addr": "owner@naver.com", "pw": PW})
    assert r.status_code == 302
    st = mobile.M().data
    assert st["stage"] == "office" and [x["addr"] for x in st["mail_cands"]] == [OFFICE]   # 광고 메일은 후보 아님
    assert PW not in json.dumps(st, ensure_ascii=False)                                     # 비밀번호는 상태 파일에 없음

    # 읽기 전용: SELECT readonly, BODY.PEEK만
    assert ("select", "INBOX", True) in FakeIMAP.log
    assert all("PEEK" in " ".join(x) for x in FakeIMAP.log if x[:2] == ("uid", "fetch"))

    for lab in ["세무법인 테스트", "나중에", "시연용 번호", "좋아요"]:
        _press(c, mobile, lab)
    st = mobile.M().data
    assert st["stage"] == "ready" and st["profile"]["office_addr"] == OFFICE
    assert st["profile"]["office_name"] == "세무법인 테스트"
    assert len(st["mails"]) == 1 and st["mails"][0]["period"] == "2026-07"

    # 본문 특이사항: 원문 그대로 · 인용 부분(999원)은 빼고 · 이름 한 명이면 원본 바로가기
    note = next(m for m in st["messages"] if m.get("kind") == "mailnote")
    assert "10원 차이가 있어 세무법인 자료로 업데이트 필요합니다." in note["text"]
    assert "하현빈 님 이야기 같아요" in note["text"] and "999원" not in note["text"]
    assert "금액을 바꾸지는 않아요" in note["text"]
    assert [ch["label"] for ch in note["chips"]] == ["확인했어요"]
    assert note["link"]["label"] == "하현빈 님 원본 보기" and note["link"]["href"].startswith("/m/row/")
    home = c.get("/m").get_data(as_text=True)
    assert "작성처 메일 본문" in home and "새 메일 확인" in home and "하현빈 님 원본 보기" in home
    assert c.get(note["link"]["href"]).status_code == 200
    _press(c, mobile, "확인했어요")
    assert mobile.M().data["mails"][0]["note"].get("seen")


def test_mail_check_reads_only_new_mail_from_office(env):
    run, mobile, c = env
    FakeIMAP.box.append((3, _mail(3, "다른 사람 <other@example.com>", "8월 급여대장", "남이 보낸 것",
                                  [_demo("2026-08")], days_ago=1)))
    c.post("/m/act", data={"action": "mail_check", "args": "{}"})
    assert len(mobile.M().data["mails"]) == 1                       # 사무소 주소가 아니면 안 읽음
    assert "새로 온 메일이 없어요" in _msgs(mobile)[-1]["text"]

    FakeIMAP.box.append((4, _mail(4, f"세무법인 테스트 <{OFFICE}>", "8월 급여대장", "8월분 보내드립니다.",
                                  [_demo("2026-08")], days_ago=0)))
    c.post("/m/act", data={"action": "mail_check", "args": "{}"})
    st = mobile.M().data
    assert [m["period"] for m in st["mails"]] == ["2026-07", "2026-08"]
    assert any("[메일 도착] 세무법인 테스트에서 8월분" in m["text"] for m in st["messages"])

    c.post("/m/act", data={"action": "mail_check", "args": "{}"})   # 같은 메일 두 번 읽지 않음
    assert len(mobile.M().data["mails"]) == 2


# ───────────────────────── Gmail: 'Google로 계속하기' (OAuth) — 가짜 구글 서버

class FakeGoogle:
    calls = []
    refresh_ok = True

    def __call__(self, method, url, data=None, token=None):
        import base64
        self.calls.append((method, url.split("?")[0], dict(data or {}), token))
        if url.endswith("/token"):
            if data.get("grant_type") == "authorization_code":
                ok = data.get("code") == "good-code"
                return (200, {"access_token": "AT1", "refresh_token": "RT-secret", "expires_in": 3600,
                              "scope": "https://www.googleapis.com/auth/gmail.readonly"}) if ok else (400, {"error": "invalid_grant"})
            return (200, {"access_token": "AT2", "expires_in": 3600}) if self.refresh_ok else (400, {"error": "invalid_grant"})
        assert token in ("AT1", "AT2")
        if url.endswith("/profile"):
            return 200, {"emailAddress": "Owner@gmail.com"}
        if "/messages?" in url:
            return 200, {"messages": [{"id": str(u)} for u, _ in reversed(FakeIMAP.box)]}
        mid = url.split("/messages/")[1].split("?")[0]
        raw = next(r for u, r in FakeIMAP.box if str(u) == mid)
        return 200, {"raw": base64.urlsafe_b64encode(raw).decode().rstrip("=")}


def test_gmail_google_login(env, monkeypatch):
    run, mobile, c = env
    import gmailconn as GC
    fake = FakeGoogle()
    monkeypatch.setattr(GC, "_http", fake)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "test-secret")
    GC._cache.clear()
    c.post("/m/reset")
    c.get("/m")
    FakeIMAP.box = [(11, _mail(11, f"세무법인 테스트 <{OFFICE}>", "데모카페 7월 급여대장", "7월분입니다.", [_demo("2026-07")], days_ago=2))]

    _press(c, mobile, "네, 시작")
    _press(c, mobile, "내 메일 연결")
    _press(c, mobile, "Gmail")
    last = _msgs(mobile)[-1]
    assert last["link"]["label"] == "Google로 계속하기" and "허용" in last["text"]

    r = c.get(last["link"]["href"])                       # → 구글 허용 화면
    loc = r.headers["Location"]
    assert r.status_code == 302 and loc.startswith("https://accounts.google.com/")
    assert "gmail.readonly" in loc and "access_type=offline" in loc
    state = mobile.M().data["oauth_state"]

    # 다른 state(위조·오래된 요청)는 거절
    c.get("/m/mail/google/callback", query_string={"code": "good-code", "state": "wrong"})
    assert "요청이 맞지 않아요" in _msgs(mobile)[-1]["text"] and not mobile.M().profile.get("mail_addr")

    c.get(last["link"]["href"])
    state = mobile.M().data["oauth_state"]
    r = c.get("/m/mail/google/callback", query_string={"code": "good-code", "state": state})
    assert r.status_code == 302
    st = mobile.M().data
    assert st["profile"]["mail_auth"] == "google" and st["profile"]["mail_addr"] == "owner@gmail.com"
    assert st["stage"] == "office" and st["mail_cands"][0]["addr"] == OFFICE
    assert "RT-secret" not in json.dumps(st, ensure_ascii=False) and "AT1" not in json.dumps(st, ensure_ascii=False)
    import mailconn
    assert mailconn.load_secret("google:owner@gmail.com") == "RT-secret"   # keyring(가짜)에만

    for lab in ["세무법인 테스트", "나중에", "시연용 번호", "좋아요"]:
        _press(c, mobile, lab)
    st = mobile.M().data
    assert st["stage"] == "ready" and [m["period"] for m in st["mails"]] == ["2026-07"]

    # 토큰 만료 → refresh token으로 새로 받아 새 메일 확인
    GC._cache.clear()
    FakeIMAP.box.append((12, _mail(12, f"세무법인 테스트 <{OFFICE}>", "8월 급여대장", "8월분", [_demo("2026-08")], days_ago=0)))
    c.post("/m/act", data={"action": "mail_check", "args": "{}"})
    assert [m["period"] for m in mobile.M().data["mails"]] == ["2026-07", "2026-08"]
    assert any(x[2].get("grant_type") == "refresh_token" for x in fake.calls)

    # refresh token도 만료(시험용 구글 앱 7일) → 다시 연결하라고 말함
    GC._cache.clear()
    fake.refresh_ok = False
    c.post("/m/act", data={"action": "mail_check", "args": "{}"})
    assert "다시 연결" in _msgs(mobile)[-1]["text"]


def test_gmail_without_google_app_falls_back(env, monkeypatch):
    run, mobile, c = env
    import gmailconn as GC
    monkeypatch.setattr(GC, "enabled", lambda: False)
    c.post("/m/reset")
    c.get("/m")
    _press(c, mobile, "네, 시작")
    _press(c, mobile, "내 메일 연결")
    _press(c, mobile, "Gmail")
    assert _msgs(mobile)[-1]["link"]["label"] == "로그인 정보 넣기"
    r = c.get("/m/mail/google")
    assert r.status_code == 302 and "nogoogle=1" in r.headers["Location"]
    assert "구글 로그인 연결 준비" in c.get(r.headers["Location"]).get_data(as_text=True)


def test_naver_id_only(env):
    run, mobile, c = env
    c.post("/m/reset")
    c.get("/m")
    FakeIMAP.log.clear()
    _press(c, mobile, "네, 시작")
    _press(c, mobile, "내 메일 연결")
    _press(c, mobile, "네이버")
    assert _msgs(mobile)[-1]["link"]["label"] == "네이버 로그인"
    c.post("/m/mail/connect", data={"provider": "네이버 메일", "addr": "owner", "pw": PW})
    assert mobile.M().profile["mail_addr"] == "owner@naver.com"
    assert ("login", "owner@naver.com") in FakeIMAP.log


def _xlsx_from_csv(csv_bytes, change=None):
    """시연 CSV를 같은 내용의 엑셀로 (change=(행 번호, 열 번호, 값)이면 한 칸 바꿈)."""
    import csv
    import io
    from openpyxl import Workbook
    rows = list(csv.reader(io.StringIO(csv_bytes.decode("utf-8-sig"))))
    if change:
        rows[change[0]][change[1]] = change[2]
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _setup_with(c, mobile, files, n):
    c.post("/m/reset")
    c.get("/m")
    FakeIMAP.box = [(n, _mail(n, f"세무법인 테스트 <{OFFICE}>", "데모카페 7월 급여대장", "7월분입니다.", files, days_ago=1))]
    _press(c, mobile, "네, 시작")
    _press(c, mobile, "내 메일 연결")
    _press(c, mobile, "네이버")
    c.post("/m/mail/connect", data={"provider": "네이버 메일", "addr": "owner@naver.com", "pw": PW})
    for lab in ["세무법인 테스트", "나중에", "시연용 번호", "좋아요"]:
        _press(c, mobile, lab)
    return mobile.M().data


def test_same_ledger_pdf_and_excel_is_one_ledger(env):
    """같은 이름·다른 형식 첨부 = 한 장부: 엑셀 기준으로 한 번만 세고, 나머지는 대조용."""
    run, mobile, c = env
    fn, data = _demo("2026-07")
    st = _setup_with(c, mobile, [("7월_급여대장.xlsx", _xlsx_from_csv(data)), ("7월_급여대장.csv", data)], 21)
    assert [m["file"] for m in st["mails"]] == ["7월_급여대장.xlsx"] and not st["mails"][0].get("revision_of")
    assert st["uploads"] == ["7월_급여대장.xlsx"]
    names = [r.employee.name for _, r in mobile.company_recs(st["profile"]["company"], "2026-07")]
    assert len(names) == len(set(names))                                   # 두 번 세지 않음
    pair = st["mails"][0]["pairs"][0]
    assert pair["same"] is True and pair["file"] == "7월_급여대장.csv"
    assert any(m["text"].startswith("[같은 장부 대조] ") for m in st["messages"])
    assert not any(a["code"].startswith("pair:") for a in mobile.open_alerts(mobile.M(), "2026-07"))


def test_same_ledger_mismatch_blocks(env):
    run, mobile, c = env
    fn, data = _demo("2026-07")
    bad = _xlsx_from_csv(data, change=(2, 20, "2,000,000"))               # 하현빈 세후 지급액만 다르게
    st = _setup_with(c, mobile, [("7월_급여대장.csv", data), ("7월_급여대장.xlsx", bad)], 22)
    assert [m["file"] for m in st["mails"]] == ["7월_급여대장.csv"]       # 같은 순위면 먼저 온 것 기준
    pair = st["mails"][0]["pairs"][0]
    assert pair["same"] is False and "실지급 합계" in pair["detail"]
    al = [a for a in mobile.open_alerts(mobile.M(), "2026-07") if a["code"].startswith("pair:")]
    assert al and "작성처에 확인" in al[0]["detail"]                       # 확인 전에는 보내지 않음


@pytest.mark.parametrize("case", ["swap", "item", "invalid"])
def test_mail_pair_rechecks_each_employee_and_blocks_unreadable_copies(env, case):
    import csv
    import io
    run, mobile, c = env
    _, data = _demo("2026-07")
    rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig"))))
    if case == "swap":
        rows[2][8:], rows[3][8:] = rows[3][8:], rows[2][8:]
    if case == "item":
        rows[2][8], rows[2][11] = "2,910,000", "210,000"
    stream = io.StringIO()
    csv.writer(stream).writerows(rows)
    second = b"invalid" if case == "invalid" else _xlsx_from_csv(stream.getvalue().encode("utf-8-sig"))
    st = _setup_with(c, mobile, [("급여대장.csv", data), ("급여대장.xlsx", second)], 23)
    row = st["mails"][0]["pairs"][0]
    assert row["same"] is (None if case == "invalid" else False)
    if case == "item":
        assert "식대" in row["detail"]
    if case == "swap":
        assert "하현빈" in row["detail"] and "지급총액" in row["detail"]
    mst = mobile.M()
    assert any(x["code"].startswith("pair:") for x in mobile.open_alerts(mst, "2026-07"))
    assert mobile.mock_send(mst, "데모카페", "2026-07") == 0 and not run.read_log()


def test_auto_check_on_open_and_poll(env):
    """앱을 열 때(10분 넘었으면)·주기 확인으로 새 급여대장을 읽는다. 보내지는 않는다. 같은 연결 오류는 한 번만 말한다."""
    run, mobile, c = env
    fn, data = _demo("2026-07")
    st = _setup_with(c, mobile, [(fn, data)], 31)

    # 방금 확인함 → 열어도 다시 안 읽음
    mst = mobile.M(); mst.data["mail_checked_at"] = mobile.AS._now(); mst.save()
    FakeIMAP.box.append((32, _mail(32, f"세무법인 테스트 <{OFFICE}>", "8월 급여대장", "8월분", [_demo("2026-08")], days_ago=0)))
    c.get("/m")
    assert [m["period"] for m in mobile.M().data["mails"]] == ["2026-07"]

    # 11분 지남 → 앱 열 때 읽음 · 담당자 알림(모의) · 보내지는 않음
    mst = mobile.M(); mst.data["mail_checked_at"] = "2000-01-01T00:00:00"; mst.save()
    c.get("/m")
    st = mobile.M().data
    assert [m["period"] for m in st["mails"]] == ["2026-07", "2026-08"]
    assert st["mail_checked_why"] == "앱 열 때" and any("급여대장 메일이 왔어요" in x["text"] for x in st["hr_pings"])
    assert "2026-08" not in st["sent"]
    assert "마지막 " + st["mail_checked_at"][11:16] in c.get("/m").get_data(as_text=True)

    # 주기 확인에서 연결 오류가 계속 나도 채팅에는 한 번만
    import mailconn
    old = mailconn.load_secret
    mailconn.load_secret = lambda a: None
    try:
        for _ in range(3):
            with run.app.test_request_context("/m"):
                mst = mobile.M(); mst.data["mail_checked_at"] = "2000-01-01T00:00:00"
                assert mobile.auto_check(mst, 0, "자동") is None
        errs = [m for m in mobile.M().data["messages"] if "저장된 비밀번호가 없어요" in m["text"]]
        assert len(errs) == 1
    finally:
        mailconn.load_secret = old
