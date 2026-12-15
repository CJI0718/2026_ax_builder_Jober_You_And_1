"""모바일 비서 UI 보강 (2026-12-14):
1) 세무사·노무사 연락처 — 메일 서명에서 찾은 값(원문 그대로)만 미리 채우고 저장, 할 일 카드에서 바로 전화
2) 평소와 다른 급여대장 — 달마다 요약 카드 하나 + 선택지 3개(전화 · 메일 보내기 · 확인), 읽지 못한 파일도 같은 카드로
3) 이의제기 → 수정본 비교가 파일 형식·행/열 순서·열 이름·생년월일 유무가 달라도 같은 결과를 내는지

사용자 outputs/를 건드리지 않도록 임시 폴더에서 돌린다. 메일·알림톡·전화는 모두 모의(사람이 직접).
"""
import csv
import io
import json
import os
import sys

import openpyxl
import pytest

from mobile_form import alert_data, press_confirm, revision

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO = os.path.join(ROOT, "data", "demo")
D07 = os.path.join(DEMO, "데모카페_급여대장_2026-07_처음보는헤더.csv")
D08 = os.path.join(DEMO, "데모카페_급여대장_2026-08_시간외수당.csv")
D09 = os.path.join(DEMO, "데모카페_급여대장_2026-09_시간외수당_다음달.csv")


def _rows(path):
    return list(csv.reader(io.StringIO(open(path, encoding="utf-8-sig").read())))


def _xlsx(path, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    for r in rows:
        ws.append([int(v.replace(",", "")) if v.replace(",", "").isdigit() else v for v in r])
    wb.save(path)
    return path


def _revised_09(tmp, kind):
    """9월 수정본: 윤동우 식대 100,000 → 150,000 (지급 계·실지급·합계도 맞춰 고침). kind에 따라 모양만 다르게."""
    rows = _rows(D09)
    title, head, body = rows[0], rows[1], rows[2:]
    for r in body:
        if r[0] == "윤동우":
            r[11], r[12], r[20] = "150,000", "2,138,800", "1,919,320"
        if r[0] == "합계":
            r[11], r[12], r[20] = "450,000", "8,803,052", "7,918,032"
    if kind == "shuffled":                       # 엑셀 · 행 순서 섞고 식대 열을 기본급 앞으로
        idx = list(range(len(head)))
        idx.remove(11)
        idx.insert(8, 11)
        head = [head[i] for i in idx]
        body = [[r[i] for i in idx] for r in body]
        body = [body[4], body[2], body[0], body[3], body[1], body[5]]
    elif kind == "renamed":                      # 엑셀 · 열 이름이 다름
        head = [{"식대": "식대(비과세)", "기본급": "기본 급여", "실수령액": "차인지급액"}.get(h, h) for h in head]
    elif kind == "nobirth":                      # 엑셀 · 생년월일 열이 없음
        head = [h for i, h in enumerate(head) if i != 1]
        body = [[v for i, v in enumerate(r) if i != 1] for r in body]
    return _xlsx(os.path.join(tmp, f"데모카페_급여대장_2026-09b_{kind}.xlsx"), [title, head] + body)


def _month08_as_xlsx(tmp):
    """8월분을 엑셀로 (내용은 7월과 같고 귀속만 8월) → '파일 형식이 평소와 달라요'."""
    rows = _rows(D07)
    rows[0] = [rows[0][0].replace("2026-07", "2026-08")]
    return _xlsx(os.path.join(tmp, "데모카페_급여대장_2026-08_엑셀.xlsx"), rows)


@pytest.fixture()
def boot(tmp_path, monkeypatch):
    tmp = str(tmp_path)
    monkeypatch.setattr(sys, "argv", ["run.py"])
    sys.path.insert(0, os.path.join(ROOT, "app"))
    import run  # noqa: E402
    from jober_payroll import review as RV
    import mobile  # noqa: E402
    monkeypatch.setattr(run, "OUT", tmp)
    monkeypatch.setattr(run, "UPLOADS", os.path.join(tmp, "uploads"))
    monkeypatch.setattr(run, "SEND_LOG", os.path.join(tmp, "send_log.jsonl"))
    monkeypatch.setattr(run, "REVIEW_DIR", os.path.join(tmp, "review"))
    monkeypatch.setattr(run, "STORE", RV.Store(os.path.join(tmp, "review")))
    run.STATE["processed_at"] = None

    def start(files):
        monkeypatch.setattr(mobile, "demo_files", lambda: files)
        return run, mobile, run.app.test_client()
    return tmp, start


def _press(c, mobile, part):
    for m in reversed(mobile.M().data["messages"]):
        if m["used"]:
            continue
        for ch in m["chips"]:
            if part in ch["label"]:
                c.post("/m/act", data={"action": ch["action"], "args": json.dumps(ch["args"]), "label": ch["label"], "mid": m["id"]})
                return ch
    raise AssertionError(part)


def _setup(c, mobile, contacts="나중에"):
    c.get("/m")
    for lab in ["네, 시작", "내 메일 연결", "네이버", "시연 메일함", "맞아요", contacts, "시연용 번호", "좋아요"]:
        _press(c, mobile, lab)
    assert mobile.M().data["stage"] == "ready"


# ───────────────────────── 1) 연락처

def test_find_contact_reads_signature_only():
    sys.path.insert(0, os.path.join(ROOT, "app"))
    import mailconn as MC
    body = ("7월 급여대장 보내드립니다.\n감사합니다.\n\n세무법인 테스트 | 세무사 김정산\n"
            "T. 02-1234-5678  F. 02-1234-5679\nM. 010-9876-5432\n\n-----Original Message-----\n이전 메일 031-000-0000")
    f = MC.find_contact(body)
    assert [p["num"] for p in f["phones"]] == ["02-1234-5678", "010-9876-5432"]      # 팩스·인용 부분은 뺌
    assert f["phones"][1]["kind"] == "휴대폰" and f["person"] == "김정산" and f["title"] == "세무사"
    assert MC.find_contact("번호 없는 메일입니다.") == {"phones": [], "person": "", "title": ""}


def test_contacts_in_setup_and_call_button(boot):
    tmp, start = boot
    run, mobile, c = start([D07])
    _setup(c, mobile, contacts="시연용 연락처로 채우기")
    cs = mobile.M().profile["contacts"]
    assert [x["role"] for x in cs] == ["세무사", "노무사"] and all("시연용" in x["phone"] for x in cs)
    pg = c.get("/m/contacts").get_data(as_text=True)
    assert 'href="tel:0200000000"' in pg and 'href="tel:01000000000"' in pg and "직접 해요" in pg
    assert "세무사·노무사 연락처" in c.get("/m").get_data(as_text=True)               # 메뉴

    # 고치기: 잘못된 번호는 저장하지 않음 → 바른 번호는 저장, 빈 칸 줄은 버림
    form = {"role": ["세무사", "노무사"], "office": ["세무법인 새온결", ""], "person": ["", ""],
            "phone": ["12", ""], "email": ["", ""]}
    assert "형식을 확인" in c.post("/m/contacts", data=form).get_data(as_text=True)
    form["phone"] = ["02-555-1234", ""]
    c.post("/m/contacts", data=form)
    cs = mobile.M().profile["contacts"]
    assert len(cs) == 1 and cs[0]["phone"] == "02-555-1234" and cs[0]["source"] == "직접 입력"
    assert mobile.callable_contacts(mobile.M()) == cs


# ───────────────────────── 2) 평소와 다른 급여대장: 요약 카드 + 선택지 3개

def test_report_card_three_choices(boot):
    tmp, start = boot
    junk = os.path.join(tmp, "급여대장_스캔.pdf")
    open(junk, "wb").write(b"%PDF-1.4 not really a payroll")
    run, mobile, c = start([D07, _month08_as_xlsx(tmp), junk])
    _setup(c, mobile)
    press_confirm(c, "2026-07", "now")

    # 8월이 엑셀로 옴 → 요약 카드 하나, 선택지 3개 (연락처가 없으면 전화 대신 '연락처 넣기')
    c.post("/m/act", data={"action": "next_mail", "args": "{}"})
    rep = [t for t in mobile.todos(mobile.M()) if t["type"] == "report"]
    assert len(rep) == 1 and rep[0]["period"] == "2026-08"
    assert [a["title"] for a in rep[0]["items"]] == ["파일 형식이 평소와 달라요"] and "CSV → 이번 달 XLSX" in rep[0]["items"][0]["detail"]
    home = c.get("/m").get_data(as_text=True)
    assert "평소와 다른 급여대장" in home and "✉️ 메일 보내기" in home and "✓ 확인" in home and "연락처 넣기" in home
    assert "2026-08" not in mobile.M().data["scheduled"]                     # 확인 전에는 보낼 준비로 안 넘어감

    # 확인 → 기록 + 다시 살펴서 보낼 준비
    _press_act = c.post("/m/act", data=alert_data(home))
    assert _press_act.status_code == 302
    st = mobile.M().data
    assert all(x["state"] == "ok" for x in st["alerts"]["2026-08"]["items"]) and "2026-08" in st["scheduled"]
    assert not [t for t in mobile.todos(mobile.M()) if t["type"] == "report"]

    # 연락처 저장 → 카드의 전화 버튼이 바로 tel:
    c.post("/m/contacts", data={"role": ["세무사"], "office": ["세무법인 새온결"], "person": [""], "phone": ["02-555-1234"],
                                "email": ["tax@example.com"]})

    # 읽지 못한 파일 → 같은 카드로 (수정본일 수 있음) → 메일 한 통으로 묻기
    c.post("/m/act", data={"action": "next_mail", "args": "{}"})
    rep = [t for t in mobile.todos(mobile.M()) if t["type"] == "report"]
    assert rep and rep[0]["items"][0]["kind"] == "unread" and "급여대장_스캔.pdf" in rep[0]["items"][0]["title"]
    assert "2026-08" not in mobile.M().data["scheduled"]                     # 이상한 파일이 오면 예약 준비를 멈춤
    home = c.get("/m").get_data(as_text=True)
    assert 'href="tel:025551234"' in home and "세무사에게 전화" in home
    pg = c.get("/m/ask/2026-08/_all").get_data(as_text=True)
    assert "급여대장_스캔.pdf" in pg and "tax@example.com" in pg and "자동으로 보내지 않아요" in pg
    c.post("/m/ask/2026-08/_all", data={"subject": "확인 요청", "body": "본문", "revision": revision(pg)})
    st = mobile.M().data
    assert all(x["state"] in ("ok", "asked") for x in st["alerts"]["2026-08"]["items"])
    assert any("급여대장_스캔.pdf" in w["title"] for w in mobile.waiting(mobile.M()))
    assert not [t for t in mobile.todos(mobile.M()) if t["type"] == "report"]


# ───────────────────────── 3) 이의제기 → 수정본 비교: 모양이 달라도 같은 결과

@pytest.mark.parametrize("kind", ["shuffled", "renamed", "nobirth"])
def test_dispute_revision_any_shape(boot, kind):
    tmp, start = boot
    run, mobile, c = start([D07, D08, D09, _revised_09(tmp, kind)])
    _setup(c, mobile)
    press_confirm(c, "2026-07", "now")
    c.post("/m/act", data={"action": "next_mail", "args": "{}"})
    _press(c, mobile, "다음 달부터 자동")
    press_confirm(c, "2026-08", "now")
    c.post("/m/act", data={"action": "next_mail", "args": "{}"})
    press_confirm(c, "2026-09", "now")
    st = mobile.M().data
    tok = next(t for t, a in st["alimtalk"].items() if a["period"] == "2026-09" and a["name"] == "윤동우")
    c.post(f"/e/{tok}/dispute", data={"code": "pay", "text": "식대가 덜 들어온 것 같아요"})

    c.post("/m/act", data={"action": "next_mail", "args": "{}"})              # 수정본 (엑셀, 모양 다름)
    rev = mobile.M().data["revisions"]["2026-09"][-1]
    assert [(x["label"], x["old"], x["new"]) for x in rev["disputed"]] == [("식대", "100000", "150000")]
    assert not rev["unasked"] and not rev["added"] and not rev["removed"]       # 다른 사람·다른 항목은 '바뀜' 아님
    assert rev["formats"] == ["csv", "xlsx"]
    person = next(iter(rev["people"].values()))
    assert person["name"] == "윤동우" and person["disputed"]
    assert [(r["label"], r["old"], r["new"]) for r in person["rows"] if r["changed"] and not r["total"]] == [("식대", "100000", "150000")]
    pg = c.get("/m/diff/2026-09").get_data(as_text=True)
    assert "이전 판과 나란히" in pg and "CSV → XLSX" in pg and 'class="chg"' in pg and "150,000원" in pg
    if kind == "nobirth":                                                     # 이름으로만 맞춘 건 그렇다고 말함
        assert person["soft"] and any("이름으로만 맞춰 비교" in t for t in rev["asked"]) and "같은 사람인지 확인" in pg
        assert not mobile.M().dispute(1).get("revised")
    else:
        assert not person["soft"] and not rev["soft"]


# ───────────────────────── 4) 초기 설정: 메일 연결 대신 파일 직접 올리기

def test_setup_by_direct_upload(boot):
    tmp, start = boot
    run, mobile, c = start([D07])
    c.get("/m")
    _press(c, mobile, "네, 시작")
    ask = [m for m in mobile.M().data["messages"] if m["who"] == "bot"][-1]
    assert [ch["label"] for ch in ask["chips"]] == ["내 메일 연결하기", "파일을 직접 올릴게요"]
    _press(c, mobile, "직접 올릴게요")
    assert mobile.M().data["stage"] == "upload"
    assert "급여대장 파일 고르기" in c.get("/m").get_data(as_text=True)       # 채팅 안에 파일 고르는 버튼
    # 읽을 수 없는 형식 → 같은 단계에 머묾
    c.post("/m/upload", data={"file": (io.BytesIO(b"x"), "memo.txt")}, content_type="multipart/form-data")
    assert mobile.M().data["stage"] == "upload"
    # 급여대장 올림 → 회사를 찾고 연락처 단계로 (메일 없이)
    c.post("/m/upload", data={"file": (open(D07, "rb"), os.path.basename(D07))}, content_type="multipart/form-data")
    mst = mobile.M()
    assert mst.data["stage"] == "contacts" and mst.profile["mail"] == "직접 올리기" and mst.profile["company"]
    assert any("직원" in m["text"] and "읽었어요" in m["text"] for m in mst.data["messages"])
    for lab in ["시연용 연락처로 채우기", "시연용 번호", "좋아요"]:
        _press(c, mobile, lab)
    mst = mobile.M()
    assert mst.data["stage"] == "ready" and not mst.profile.get("office_addr")
    assert mst.data["mails"][0]["from"] == "직접 올림"
    home = c.get("/m").get_data(as_text=True)
    assert "급여대장 직접 올리기" in home and "mail_check" not in home     # 메뉴: 메일 확인 대신 직접 올리기


def test_setup_upload_can_switch_to_mail(boot):
    tmp, start = boot
    run, mobile, c = start([D07])
    c.get("/m")
    for lab in ["네, 시작", "직접 올릴게요", "메일 연결로 바꿀래요"]:
        _press(c, mobile, lab)
    assert mobile.M().data["stage"] == "mail" and not mobile.M().profile.get("mail")


# ───────────────────────── 5) 회사 전용 주소(CC)는 뺐다 — 메일 수신 서버가 없어 실제로 받을 수 없음 (2026-12-15)

def test_inbox_address_removed(boot):
    tmp, start = boot
    run, mobile, c = start([D07])
    c.get("/m")
    _press(c, mobile, "네, 시작")
    texts = " ".join(m["text"] + " ".join(ch["label"] for ch in m["chips"]) for m in mobile.M().data["messages"])
    assert "전용 주소" not in texts and "참조(CC)" not in texts
    c.post("/m/act", data={"action": "way_inbox", "args": "{}"})              # 버튼을 억지로 눌러도 열리지 않음
    assert not mobile.M().profile.get("inbox_addr") and mobile.M().data["stage"] == "way"
    for lab in ["내 메일 연결", "네이버"]:
        _press(c, mobile, lab)
    last = mobile.M().data["messages"][-1]
    assert "2단계 인증" in last["text"] and all(ch["action"] != "way_inbox" for ch in last["chips"])
    assert c.get("/m/inbox").status_code == 302


def test_multi_month_file_points_to_pc(boot):
    """여러 달이 든 파일은 모바일 초기 설정에서 받지 않고, 이유와 PC 화면 링크를 준다."""
    tmp, start = boot
    f = os.path.join(ROOT, "data", "raw", "바로늘편의점_급여대장_2026년_9-11월.xlsx")
    if not os.path.isfile(f):
        pytest.skip("과제 원본 없음")
    run, mobile, c = start([D07])
    c.get("/m")
    for lab in ["네, 시작", "직접 올릴게요"]:
        _press(c, mobile, lab)
    c.post("/m/upload", data={"file": (open(f, "rb"), os.path.basename(f))}, content_type="multipart/form-data")
    last = mobile.M().data["messages"][-1]
    assert "3개월" in last["text"] and "PC 화면" in last["text"] and last["link"]["href"] == "/?pick=1"
    assert mobile.M().data["stage"] == "upload"


def test_hosted_link_has_no_real_mail(boot):
    """배포 링크(공용 화면)에서는 실제 메일함 연결을 열지 않는다 — 시연 메일함·파일 올리기만."""
    tmp, start = boot
    run, mobile, c = start([D07])
    run.app.config["HOSTED"] = True
    try:
        c.get("/m")
        for lab in ["네, 시작", "내 메일 연결"]:
            _press(c, mobile, lab)
        last = mobile.M().data["messages"][-1]
        assert "실제 메일함을 연결하지 않아요" in last["text"]
        assert [ch["action"] for ch in last["chips"]] == ["connect_demo", "way_upload"]
        assert c.get("/m/mail/connect?provider=네이버 메일").status_code == 403
        assert c.get("/m/mail/google").status_code == 403
        _press(c, mobile, "시연 메일함")
        assert mobile.M().data["stage"] == "office"
    finally:
        run.app.config.pop("HOSTED", None)


# ───────────────────────── 6) 세무사·노무사 색 구분 + 사무소 바꾸기 / 7) 설정 · 고치기

def test_offices_colored_and_switch(boot):
    tmp, start = boot
    run, mobile, c = start([D07, _month08_as_xlsx(tmp)])
    _setup(c, mobile, contacts="시연용 연락처로 채우기")
    offs = mobile.offices(mobile.M())
    assert [(o["role"], o["sender"]) for o in offs] == [("세무사", True), ("노무사", False)]
    assert offs[0]["fg"] != offs[1]["fg"]                                         # 역할마다 다른 색
    press_confirm(c, "2026-07", "now")
    c.post("/m/act", data={"action": "next_mail", "args": "{}"})                 # 8월: 평소와 다른 점 카드
    home = c.get("/m").get_data(as_text=True)
    assert "사무소 전체 ▾" in home and "mbadge" in home and offs[1]["name"] in home
    tax = c.get("/m", query_string={"o": offs[0]["name"]}).get_data(as_text=True)
    labor = c.get("/m", query_string={"o": offs[1]["name"]}).get_data(as_text=True)
    assert "평소와 다른 급여대장" in tax and "평소와 다른 급여대장" not in labor and "관련 할 일은 없어요" in labor
    # 물어보기에서 노무사를 고르면 '답변 대기'가 노무사 쪽으로 간다
    page = c.get("/m/ask/2026-08/_all").get_data(as_text=True)
    assert "누구에게 물을까요?" in page and offs[1]["name"] in page
    c.post("/m/ask/2026-08/_all", data={"office": offs[1]["name"], "subject": "s", "body": "b", "revision": revision(page)})
    labor = c.get("/m", query_string={"o": offs[1]["name"]}).get_data(as_text=True)
    assert f"{offs[1]['name']}에 물어봄" in labor


def test_settings_fix_without_restart(boot):
    tmp, start = boot
    run, mobile, c = start([D07])
    _setup(c, mobile)
    assert "설정 · 고치기" in c.get("/m").get_data(as_text=True)                 # 메뉴에 항상
    page = c.get("/m/settings").get_data(as_text=True)
    for word in ["급여대장 받는 방법", "세무사·노무사 사무소", "직원 알림톡 번호", "보내는 방식", "처음부터 다시"]:
        assert word in page
    # 받는 방법 바꾸기 → 준비 끝 상태 그대로
    assert "전용 주소" not in page
    c.post("/m/settings", data={"do": "way_upload"})
    mst = mobile.M()
    assert mst.data["stage"] == "ready" and mst.profile["mail"] == "직접 올리기"
    # 보내는 방식: 잘못된 값은 저장 안 함, 맞으면 저장
    assert "09:00처럼" in c.post("/m/settings", data={"do": "send", "send_time": "9시", "alert_pct": "10"}).get_data(as_text=True)
    c.post("/m/settings", data={"do": "send", "send_time": "08:30", "alert_pct": "25", "dispute_route": "always_both"})
    P = mobile.M().profile
    assert (P["send_time"], P["alert_pct"], P["dispute_route"]) == ("08:30", 25, "always_both")
    # 직원 번호: 한 줄 고치고, 한 줄 지우고(이름 비움), 한 명 더하기
    ro = P["roster"]
    names = [r["name"] for r in ro]
    phones = [r["phone"] for r in ro]
    names[1] = ""
    phones[0] = "010-1234-5678"
    c.post("/m/roster", data={"name": names + ["새직원"], "birth": [r["birth"] for r in ro] + [""], "phone": phones + ["010-2222-3333"]})
    ro2 = mobile.M().profile["roster"]
    assert len(ro2) == len(ro) and ro2[0]["phone"] == "010-1234-5678" and ro2[-1]["name"] == "새직원"
    bad = c.post("/m/roster", data={"name": ["가"], "birth": [""], "phone": ["12"]}).get_data(as_text=True)
    assert "휴대폰 번호를 확인" in bad and len(mobile.M().profile["roster"]) == len(ro2)
    assert mobile.M().data["stage"] == "ready"
    # 말로 '설정 바꿔줘' → 설정 화면 안내
    c.post("/m/say", data={"text": "연락처 바꾸고 싶어"})
    last = mobile.M().data["messages"][-1]
    assert last["link"]["href"].endswith("/m/settings")


# ───────────────────────── 8) 노트북: 초기 설정 중 파일을 끌어다 놓아도 '직접 올리기'로 이어감

def test_drop_files_during_setup(boot):
    tmp, start = boot
    run, mobile, c = start([D07])
    c.get("/m")
    _press(c, mobile, "네, 시작")                                   # 받는 방법을 고르기 전에 파일을 끌어다 놓음
    home = c.get("/m").get_data(as_text=True)
    assert 'id="mdrop"' in home and "끌어다 놓으면" in home
    c.post("/m/upload", data={"file": [(open(D07, "rb"), os.path.basename(D07)), (open(D08, "rb"), os.path.basename(D08)),
                                       (io.BytesIO(b"x"), "메모.txt")]}, content_type="multipart/form-data")
    mst = mobile.M()
    assert mst.data["stage"] == "contacts" and mst.profile["mail"] == "직접 올리기"
    assert any("8월분" in m["text"] and "읽었어요" in m["text"] for m in mst.data["messages"])   # 가장 최근 달로 이어감
    assert any("메모.txt" in m["text"] and "읽을 수 없는 형식" in m["text"] for m in mst.data["messages"])
    assert len(mst.data["mails"]) == 2
