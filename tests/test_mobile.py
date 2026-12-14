"""모바일 급여 비서(/m, /e/<token>) 흐름 테스트.

사용자의 outputs/ 시연 상태를 건드리지 않도록 run 모듈의 저장 경로를 임시 폴더로 바꿔서 돌린다.
메일·알림톡은 모두 모의(실제 발송 없음).
"""
import io
import json
import os
import sys

import pytest

from mobile_form import press_confirm, revision

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = str(tmp_path_factory.mktemp("mobile"))
    old_argv = sys.argv
    sys.argv = ["run.py"]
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
                assert c.get("/m").status_code == 200
                return
    raise AssertionError(f"칩 없음: {label_part}")


def _say(c, text, voice=False):
    c.post("/m/say", data={"text": text, "voice": "1" if voice else ""})
    assert c.get("/m").status_code == 200


def _last_bot(mobile):
    return next(m for m in reversed(_msgs(mobile)) if m["who"] == "bot")["text"]


def test_mobile_full_flow(env):
    run, mobile, c = env
    assert c.get("/m").status_code == 200
    assert "초기 설정" in _msgs(mobile)[0]["text"]

    # 초기 설정: 시작 → 메일 → 사무소 → 직원 연락처 → 보내기 규칙
    for lab in ["네, 시작", "내 메일 연결", "네이버", "시연 메일함", "맞아요", "나중에", "시연용 번호", "좋아요"]:
        _press(c, mobile, lab)
    st = mobile.M().data
    assert st["stage"] == "ready" and st["profile"]["roster"]

    # 7월: 모두 확정 → '발송 대상 확인'만 알림 (앱이 알아서 보내지 않음) → 사람이 지금 보내기
    assert "2026-07" in st["scheduled"] and "2026-07" not in st["sent"]
    assert not any(ch["action"] == "send" for m in st["messages"] for ch in m["chips"])
    press_confirm(c, "2026-07", "now")
    assert "2026-07" in mobile.M().data["sent"]

    # 8월: 모르는 항목 질문 → 규칙으로 저장 → 음성으로 보내기
    c.post("/m/act", data={"action": "next_mail", "args": "{}"})
    _press(c, mobile, "다음 달부터 자동")
    assert any(r["type"] == "column_std" for r in run.STORE.rules)
    r = c.post("/m/say", data={"text": "8월 명세서 보내줘", "voice": "1"})   # 말로는 바로 안 보내고 확인 화면으로
    assert r.headers["Location"].endswith("/m/confirm/2026-08") and "2026-08" not in mobile.M().data["sent"]
    press_confirm(c, "2026-08", "now")
    assert "2026-08" in mobile.M().data["sent"]

    # 9월: 규칙 자동 적용 → 멈춰 → 말로 보내기
    c.post("/m/act", data={"action": "next_mail", "args": "{}"})
    assert any("규칙" in m["text"] for m in _msgs(mobile)[-4:])
    # 9월: 사람이 '오전 9시에 보내기'로 예약 → 멈춰(예약 취소) → 다시 예약 → 시각이 되면 보냄
    press_confirm(c, "2026-09", "reserve")
    st = mobile.M().data
    assert "2026-09" in st["reserved"] and st["reserved"]["2026-09"]["when"][11:16] == "09:00"
    assert "2026-09" not in st["sent"]
    _say(c, "멈춰")
    assert "2026-09" not in mobile.M().data.get("reserved", {}) and "2026-09" not in mobile.M().data["sent"]
    press_confirm(c, "2026-09", "reserve")
    c.post("/m/act", data={"action": "reserve_due", "args": "{}"})          # 시연: 예약 시각이 됐다고 치기
    assert "2026-09" in mobile.M().data["sent"] and not mobile.M().data["reserved"]

    # 질문·도움말
    _say(c, "8월 얼마 나갔어?")
    assert "8월" in _last_bot(mobile)
    _say(c, "안녕")
    assert "이렇게 말해 보세요" in _last_bot(mobile)

    # 직원 알림톡 → 명세서 → 이의제기
    toks = [t for t, a in mobile.M().data["alimtalk"].items() if a["period"] == "2026-09"]
    assert len(toks) >= 2
    assert c.get("/m/sent/2026-09").status_code == 200
    page = c.get(f"/e/{toks[0]}").get_data(as_text=True)
    assert "실지급액" in page
    page = c.get(f"/e/{toks[0]}?v=dispute").get_data(as_text=True)
    assert "담당자에게만 전달돼요" in page and "동시에" not in page

    # 이의제기는 유형과 관계없이 담당자에게만 (사무소로 바로 가지 않음)
    n_inq = len(run.STORE.data["inquiries"])
    c.post(f"/e/{toks[0]}/dispute", data={"code": "tax", "text": "소득세가 지난달보다 많아요"})
    d1 = mobile.M().data["disputes"][-1]
    assert not d1["to_office"] and len(run.STORE.data["inquiries"]) == n_inq
    assert "담당자에게 전달" in c.get(f"/e/{toks[0]}?v=done").get_data(as_text=True)

    # 근무시간 유형 → 확인 중 → 정정 완료(재알림). 채팅에 '사무소에도 보내기'는 없다
    c.post(f"/e/{toks[1]}/dispute", data={"code": "hours", "text": "9/14 근무가 빠졌어요"})
    assert not any("에도 보내기" in ch["label"] for m in _msgs(mobile) for ch in m["chips"])
    _press(c, mobile, "확인 중")
    _press(c, mobile, "정정 완료")
    d2 = mobile.M().data["disputes"][-1]
    assert not d2["to_office"] and d2["status"] == "정정 완료"
    assert "정정 완료" in c.get(f"/e/{toks[1]}").get_data(as_text=True)
    assert len(run.STORE.data["inquiries"]) == n_inq
    # 채팅의 '세무사 메일 초안 보기' → 초안 화면으로
    m, ch = next((m, ch) for m in reversed(_msgs(mobile)) for ch in m["chips"] if ch["action"] == "dispute_mail")
    r = c.post("/m/act", data={"action": ch["action"], "args": json.dumps(ch["args"]), "label": ch["label"], "mid": m["id"]})
    assert "/m/dispute/" in r.headers["Location"]

    # 월 블록: 발송 완료 + 처리 중 이의 건수 (정정 완료는 빼고 1건)
    blocks = mobile.blocks(mobile.M())
    sep = next(b for b in blocks if b["label"] == "9월")
    assert "발송 완료" in sep["state"] and "이의 1" in sep["state"]

    # PC 화면도 그대로 동작
    for u in ["/?pick=1", "/log", "/rules"]:
        assert c.get(u).status_code in (200, 302), u

    # 처음부터: 모바일 상태·업로드·규칙 정리
    c.post("/m/reset")
    assert len(_msgs(mobile)) <= 1
    assert not run.STORE.rules


def test_intent_parsing():
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from jober_payroll.assistant import intent, route_for
    assert intent("12월 명세서 보내줘") == {"do": "send", "month": 12}
    assert intent("멈춰")["do"] == "stop"
    assert intent("10월 얼마 나갔어?")["do"] == "month"
    assert intent("이의제기 보여줘")["do"] == "disputes"
    assert not any(route_for(c) for c in ["tax", "pay", "hours", "other"])   # 담당자 먼저, 사무소 자동 전달 없음


def test_home_cards_month_upload_and_mail_draft(env):
    run, mobile, c = env
    c.post("/m/reset")
    c.get("/m")
    for lab in ["네, 시작", "내 메일 연결", "네이버", "시연 메일함", "맞아요", "나중에", "시연용 번호", "좋아요"]:
        _press(c, mobile, lab)

    # 평소 화면: 채팅 대신 이번 달 카드 + 할 일
    home = c.get("/m").get_data(as_text=True)
    assert "mhero" in home and "새로 확인할 내용이 없어요" in home and "발송 대상 확인" in home and 'class="mbubble"' not in home
    assert "대화 기록" in home and "급여대장 직접 올리기" in home        # 메뉴
    chat = c.get("/m?v=chat").get_data(as_text=True)
    assert 'class="mbubble"' in chat and "초기 설정을 시작할까요" in chat

    # 홈 카드 → 발송 대상 확인 화면 → 사람이 '이대로 보내기' (예약 메시지 버튼도 꺼짐, 결과는 알림 한 번)
    h = mobile.hero(mobile.M())
    assert h["link"]["href"].endswith("/m/confirm/2026-07")
    pg = c.get("/m/confirm/2026-07").get_data(as_text=True)
    assert "지금 보내기" in pg and "에 보내기 (예약)" in pg and "번호 ✓" in pg
    press_confirm(c, "2026-07", "now")
    page = c.get("/m").get_data(as_text=True)
    note = 'class="mnote" role="status">보냈어요'                         # 위쪽 알림 띠 (PC 오른쪽 '최근 말' 칸과 별개)
    assert note in page and "발송 완료" in page
    assert note not in c.get("/m").get_data(as_text=True)              # 알림은 한 번만
    assert not mobile.todos(mobile.M())
    # 같은 판은 같은 직원에게 두 번 보내지 않는다 (파일 지문 기준)
    sv = mobile.M().data["sent_versions"]
    assert len([k for k in sv if k.startswith("2026-07|")]) == 5
    assert mobile.mock_send(mobile.M(), "데모카페", "2026-07") == 0

    # 이미 보낸 7월에 수정본(한 사람 식대 +10,000) → 그 직원만 '정정본 준비', 나머지는 다시 안 보냄
    import csv as _csv
    from jober_payroll.grid import read_text
    text, _ = read_text(mobile.demo_files()[0])
    rows = list(_csv.reader(io.StringIO(text)))
    hdr = rows[1]
    who = rows[2][0]
    for col in ("식대", "세전 급여", "세후 지급액"):
        k = hdr.index(col)
        rows[2][k] = f"{int(rows[2][k].replace(',', '')) + 10000:,}"
        for tot in rows:                                       # 사무소가 고친 수정본이면 합계 행도 같이 고쳐져 있다
            if tot and "합계" in tot[0] and tot[k].replace(',', '').isdigit():
                tot[k] = f"{int(tot[k].replace(',', '')) + 10000:,}"
    buf = io.StringIO()
    _csv.writer(buf).writerows(rows)
    r = c.post("/m/upload", data={"file": (io.BytesIO(buf.getvalue().encode("utf-8-sig")), "데모카페_급여대장_2026-07_정정.csv")},
               content_type="multipart/form-data")
    st = mobile.M().data
    rev = st["revisions"]["2026-07"][-1]
    assert {x["name"] for x in rev["changed"]} == {who} and rev["sent_affected"]
    assert len(st["corrections"]["2026-07"]) == 1
    pg = c.get("/m/confirm/2026-07").get_data(as_text=True)
    assert "정정본 보내기" in pg and who in pg
    press_confirm(c, "2026-07", "now")
    st = mobile.M().data
    assert "2026-07" not in st.get("corrections", {})
    fixed = [a for a in st["alimtalk"].values() if a["period"] == "2026-07" and a.get("kind") == "정정 안내"]
    assert [a["name"] for a in fixed] == [who]
    _press(c, mobile, "확인했어요")                                       # 수정본 카드 닫기
    # 옛 판 알림톡 링크도 열린다: 바뀐 직원 → 정정 안내로, 그대로인 직원 → 지금 판의 같은 사람
    for t, a in list(mobile.M().data["alimtalk"].items()):
        if a["period"] == "2026-07" and a["kind"] == "명세서":
            r = c.get(f"/e/{t}")
            assert r.status_code in (200, 302), a["name"]

    # 직접 올리기: 8월 파일 → 질문이 할 일 카드로
    p8 = mobile.demo_files()[1]
    with open(p8, "rb") as f:
        r = c.post("/m/upload", data={"file": (f, os.path.basename(p8))}, content_type="multipart/form-data")
    assert r.status_code == 302
    st = mobile.M().data
    assert st["mails"][-1]["from"] == "직접 올림"
    todo = mobile.todos(mobile.M())
    assert todo and todo[0]["type"] == "msg" and "시간외수당" in todo[0]["m"]["text"]
    # 형식이 다른 파일은 거절
    c.post("/m/upload", data={"file": (io.BytesIO(b"x"), "memo.txt")}, content_type="multipart/form-data")
    assert "읽을 수 없는 형식" in _last_bot(mobile)

    # 지난 달 카드를 누르면 이번 달 카드와 같은 모양으로 크게 뜸 (보내지 않은 달이면 '발송 대상 확인' 버튼)
    home = c.get("/m").get_data(as_text=True)
    assert 'href="/m?p=2026-07"' in home or "/m?p=2026-07" in home
    pg = c.get("/m?p=2026-07").get_data(as_text=True)
    assert "이번 달로" in pg and "2026년 7월 급여" in pg and 'class="mhero' in pg

    # 월 상세: 직원 목록 + 이 달에 있었던 일
    pg = c.get("/m/month/2026-07").get_data(as_text=True)
    assert "이 달에 있었던 일" in pg and "알림톡 5명 발송" in pg
    # 말로 'n월 얼마' → 그 달 화면으로
    r = c.post("/m/say", data={"text": "7월 얼마 나갔어?"})
    assert r.headers["Location"].endswith("/m/month/2026-07")

    # 이의제기 → 할 일 카드 → 세무사 메일 초안 (원본 금액·출처·직원이 말한 항목)
    tok = next(t for t, a in mobile.M().data["alimtalk"].items() if a["period"] == "2026-07")
    c.post(f"/e/{tok}/dispute", data={"code": "tax", "text": "소득세가 너무 많이 나간 것 같아요"})
    d = mobile.M().data["disputes"][-1]
    assert any(t["type"] == "dispute" for t in mobile.todos(mobile.M()))
    mail = mobile.draft_mail(mobile.M(), d)
    _, rec = run.STATE["index"][d["rid"]]
    tax = next(i for i in rec.deduction_items() if (i.name_std or i.name_raw) == "소득세")
    assert f"소득세 {tax.amount.value:,}원" in mail["body"] and "직원이 말한 항목" in mail["body"]
    assert "소득세가 너무 많이" in mail["body"] and d["name"] in mail["subject"]
    assert "원본" in mail["body"]
    pg = c.get(f"/m/dispute/{d['no']}/mail").get_data(as_text=True)
    assert "메일 앱에서 열기" in pg and "자동으로 보내지 않아요" in pg
    n_inq = len(run.STORE.data["inquiries"])
    c.post(f"/m/dispute/{d['no']}/mail", data={"subject": mail["subject"], "body": mail["body"]})
    d = mobile.M().dispute(d["no"])
    assert d["mailed"] and d["status"] == "확인 중"
    assert len(run.STORE.data["inquiries"]) == n_inq + 1
    c.post("/m/reset")


def test_alerts_and_archive(env):
    run, mobile, c = env
    c.post("/m/reset")
    c.get("/m")
    for lab in ["네, 시작", "내 메일 연결", "네이버", "시연 메일함", "맞아요", "나중에", "시연용 번호", "좋아요"]:
        _press(c, mobile, lab)
    assert mobile.detect_alerts(mobile.M(), "데모카페", "2026-07") == []      # 첫 달: 비교 대상 없음
    press_confirm(c, "2026-07", "now")
    for _ in range(2):                                                          # 8월(질문→규칙), 9월
        c.post("/m/act", data={"action": "next_mail", "args": "{}"})
        if any(t["type"] == "msg" for t in mobile.todos(mobile.M())):
            _press(c, mobile, "다음 달부터 자동")
    assert not mobile.M().data.get("alerts", {}).get("2026-09", {}).get("items")  # 이름만 바뀐 열은 질문, 특이점 아님

    # 10월: 새 지급 항목 '연차수당' → 특이점 + 담당자 알림톡(모의)
    c.post("/m/act", data={"action": "next_mail", "args": "{}"})
    st = mobile.M().data
    codes = [x["code"] for x in st["alerts"]["2026-10"]["items"]]
    assert any(cd.startswith("item:") for cd in codes) or any("연차" in x["title"] for x in st["alerts"]["2026-10"]["items"])
    assert st["hr_pings"] and "평소와 다른 점" in st["hr_pings"][-1]["text"]
    home = c.get("/m").get_data(as_text=True)
    assert "평소와 다른 점" in home

    # 같은 연차수당을 두 카드로 묻지 않는다: 사실로 묻고("어떤 돈인가요?") 법 근거는 '왜 묻나요'로 그대로 보여 줌
    todo = mobile.todos(mobile.M())
    card = next(t["m"] for t in todo if t["type"] == "msg" and "어떤 돈인가요" in t["m"]["text"])
    assert "하현빈 연차수당 100,000원" in card["text"] and "지난달엔 없던 항목" in card["text"]
    assert "시행령 제27조의2 제5호" in card["why"]
    assert not any(t["type"] == "report" and any("연차" in a["title"] for a in t["items"]) for t in todo)
    assert "왜 묻나요" in home and "매달 주는 고정 수당이에요" in home and "남은 연차를 돈으로 준 거예요" in home
    # 남은 연차: 일수 × 1일 통상임금이 원본 금액과 맞을 때만 계산방법으로 적음
    rid = card["link"]["href"].rsplit("/", 1)[1]
    for value in ("NaN", "Infinity", "2,5", "1e999999"):
        pg = c.post(f"/m/annual/{rid}", data={"days": value, "daily": "25000"})
        assert pg.status_code == 200 and "숫자로 넣어" in pg.text
    pg = c.post(f"/m/annual/{rid}", data={"days": "4", "daily": "25000", "revision": "old"})
    assert "급여 내역이 바뀌었어요" in pg.text
    pg = c.post(f"/m/annual/{rid}", data={"days": "3", "daily": "30000"}).get_data(as_text=True)
    assert "달라요" in pg
    c.post(f"/m/annual/{rid}", data={"days": "4", "daily": "25,000"})
    rec = run.STATE["index"][rid][1]
    assert any(i.calc_basis and "25,000원 × 미사용 연차 4일" in i.calc_basis for i in rec.pay_items())
    assert rec.status.value != "보류" or not any("연차" in q for q in rec.questions)
    assert not any(x["state"] == "new" and "연차" in x["title"] for x in mobile.M().data["alerts"]["2026-10"]["items"])

    # 11월: 사번·생년월일 없는 '테스트' 행 → '새 직원'이 아니라 '명세서에 넣을 행인지' 카드 하나
    c.post("/m/act", data={"action": "next_mail", "args": "{}"})
    items = mobile.M().data["alerts"]["2026-11"]["items"]
    assert not any(x["code"].startswith("new:") for x in items)
    t = next(x for x in items if x["code"] == "noid:테스트")
    assert "포함해야 할지" in t["title"] and "사번과 생년월일" in t["detail"]
    home = c.get("/m").get_data(as_text=True)
    assert "원본 한 줄 보기" in home and "메일 보내기" in home and "✓ 확인" in home and "세무사·노무사" in home
    # 원본 한 줄: 열 제목 + 그 행(앞뒤 한 줄)
    pg = c.get(f"/m/row/{t['rid']}").get_data(as_text=True)
    assert "성명" in pg and "테스트" in pg and 'class="me"' in pg
    # 작성처 문의 초안: 정해진 문구 + 원본 위치 → '보냈어요'는 기록만, 카드는 답변 대기로
    pg = c.get(f"/m/ask/2026-11/{t['code']}").get_data(as_text=True)
    assert "명세서 발급 대상인지 확인 부탁드립니다" in pg and "사번(또는 생년월일)이 포함된 수정본" in pg
    n = len(run.STORE.data["inquiries"])
    c.post(f"/m/ask/2026-11/{t['code']}", data={"subject": "확인 요청", "body": "본문", "revision": revision(pg)})
    assert len(run.STORE.data["inquiries"]) == n + 1 and run.STORE.data["inquiries"][-1]["kind"] == "특이점"
    assert not any(x["type"] == "report" and any(a["code"] == t["code"] for a in x["items"]) for x in mobile.todos(mobile.M()))
    assert any("테스트" in w["title"] for w in mobile.waiting(mobile.M()))
    assert "작성처 답변 대기" in c.get("/m").get_data(as_text=True)

    # 11월 수정본 도착: 문의한 행은 빠짐 + 묻지 않은 식대 변경을 따로 알려 줌
    assert mobile._demo_label(mobile.M().data["demo_next"]).endswith("수정본")
    c.post("/m/act", data={"action": "next_mail", "args": "{}"})
    st = mobile.M().data
    rev = st["revisions"]["2026-11"][-1]
    assert rev["asked"] == ["문의했던 ‘테스트’ 행은 수정본에서 빠졌어요."]
    assert [x["name"] for x in rev["removed"]] == ["테스트"] and not rev["added"]
    meal = next(x for x in rev["unasked"] if x["label"] == "식대")
    assert meal["name"] == "윤동우" and (meal["old"], meal["new"]) == ("100000", "150000") and meal["src"]
    card = next(m for m in st["messages"] if m.get("kind") == "revision")
    assert "11월 수정본이 왔어요" in card["text"] and "문의와 별개로 식대가 바뀐 직원" in card["text"]
    assert card["link"]["label"] == "바뀐 식대와 원본 보기"
    assert not mobile.waiting(mobile.M()) and "noid:테스트" not in [x["code"] for x in st["alerts"]["2026-11"]["items"]]
    pg = c.get("/m/diff/2026-11").get_data(as_text=True)
    assert "100,000원" in pg and "150,000원" in pg and "수정본에서 빠진 행" in pg
    assert any(f.endswith("잘못들어간값.csv") for f in os.listdir(os.path.join(run.OUT, "mobile", "versions")))

    # 박나우 77,777 → 작성처에 물음 → 파일 없이 말로만 답장 → 비서가 읽고 추천 → 담당자가 OK해야 처리
    assert mobile.read_reply("메모용 숫자라 넣지 않으셔도 됩니다") == "ignore"
    assert mobile.read_reply("식대가 누락됐네요, 수정본 보낼게요") == "missing"
    assert mobile.read_reply("메모인데 누락도 있어요") is None and mobile.read_reply("확인해 볼게요") is None
    assert mobile.read_reply("매달 고정으로 드리는 금액입니다", "annual") == "fixed"
    assert mobile.read_reply("남은 연차 3일 정산분이에요", "annual") == "unused"
    assert [c for c, _, _ in mobile.reply_choices("amount")] == ["missing"]       # 금액 차이는 확인으로 닫지 않음
    card = next(t["m"] for t in mobile.todos(mobile.M()) if t["type"] == "msg" and "박나우" in t["m"]["text"])
    ask = next(ch for ch in card["chips"] if "물어" in ch["label"])
    c.post("/m/act", data={"action": ask["action"], "args": json.dumps(ask["args"]), "label": ask["label"], "mid": card["id"]})
    assert any("박나우" in w["title"] for w in mobile.waiting(mobile.M()))
    assert "세무사 답장 도착" in c.get("/m").get_data(as_text=True)
    c.post("/m/act", data={"action": "demo_reply", "args": "{}"})
    rep = next(t["m"] for t in mobile.todos(mobile.M()) if t["type"] == "msg" and t["m"].get("kind") == "reply")
    assert mobile.todos(mobile.M())[0]["m"] is not None and "메모용" in rep["text"] and "이렇게 처리할까요" in rep["text"]
    assert rep["chips"][0]["dark"] and rep["chips"][0]["label"].startswith("맞아요")
    rid = rep["link"]["href"].rsplit("/", 1)[1]
    assert any("헤더" in q for q in run.STATE["index"][rid][1].questions)          # OK 전에는 아무것도 바뀌지 않음
    _press(c, mobile, "맞아요")
    rec = run.STATE["index"][rid][1]
    assert not any("헤더" in q for q in rec.questions)
    assert not mobile.M().data["asked"]
    acts = [x for x in run.STORE.data["actions"] if x.get("op") == "ack" and "메모용" in x.get("reason", "")]
    assert acts and "담당자 확인" in acts[-1]["reason"]

    # 사람이 예약해 둔 뒤 확인할 것이 생기면, 예약 시각이 돼도 보내지 않고 예약을 푼다
    press_confirm(c, "2026-09", "reserve")
    assert "2026-09" in mobile.M().data["reserved"]
    st = mobile.M()
    st.data["alerts"]["2026-09"] = {"items": [{"code": "net", "title": "시험", "detail": "", "state": "new"}], "at": ""}
    st.save()
    c.post("/m/act", data={"action": "reserve_due", "args": "{}"})
    st = mobile.M().data
    assert "2026-09" not in st["sent"] and "2026-09" not in st["reserved"]
    assert any("예약 발송을 멈췄어요" in m["text"] for m in st["messages"][-3:])

    # 특이점이 남아 있으면 확정이어도 예약하지 않는다
    st = mobile.M()
    st.data["alerts"]["2026-09"] = {"items": [{"code": "net", "title": "시험", "detail": "", "state": "new"}], "at": ""}
    st.save()
    mobile.review_period(st, "데모카페", "2026-09", fresh_mail=False)
    assert "2026-09" not in st.data["scheduled"]

    # 보관함: 연도 폴더, 달 이름 검색, 연말정산 칸
    pg = c.get("/m/archive").get_data(as_text=True)
    assert "2026년" in pg and "연말정산" in pg and "7월" in pg
    pg = c.get("/m/archive?q=하현빈 8월").get_data(as_text=True)
    assert "찾은 결과 1건" in pg
    assert mobile.is_yearend([], ["데모카페_2027-02_연말정산.xlsx"])
    c.post("/m/reset")


def test_setup_done_splash_and_tour(env):
    """설정 끝 → 홈 카드로 바로 넘어가며 '설정 끝' 화면 + 기능 소개. 한 번 보면 다시 안 뜸, 메뉴에서 다시 보기."""
    run, mobile, c = env
    c.post("/m/reset")
    c.get("/m")
    for lab in ["네, 시작", "내 메일 연결", "네이버", "시연 메일함", "맞아요", "나중에", "시연용 번호"]:
        _press(c, mobile, lab)
    m = next(x for x in reversed(_msgs(mobile)) if any(ch["label"] == "좋아요" for ch in x["chips"]))
    ch = next(ch for ch in m["chips"] if ch["label"] == "좋아요")
    r = c.post("/m/act", data={"action": ch["action"], "args": json.dumps(ch["args"]), "label": ch["label"], "mid": m["id"], "back": "chat"})
    assert r.headers["Location"].endswith("/m")                    # 대화 기록이 아니라 홈 카드로
    home = c.get("/m").get_data(as_text=True)
    assert 'id="tsplash"' in home and "설정 끝!" in home and 'id="ttip"' in home
    assert 'data-tour="hero"' in home and 'data-tour="chat"' in home and 'data-tour="say"' in home
    assert c.post("/m/tour/done").status_code == 204
    home = c.get("/m").get_data(as_text=True)
    assert 'id="ttip"' not in home and "기능 소개 다시 보기" in home
    again = c.get("/m?tour=1").get_data(as_text=True)
    assert 'id="ttip"' in again and 'id="tsplash"' not in again
