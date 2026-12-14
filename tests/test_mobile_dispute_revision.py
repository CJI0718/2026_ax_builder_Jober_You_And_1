"""직원 이의제기 → 세무사 메일(담당자가 직접) → 수정본 도착 → 이의제기 건의 결과로 이어서 비교 → 바뀐 직원만 정정본.

사용자 outputs/를 건드리지 않도록 임시 폴더에서 돌린다. 메일·알림톡은 모두 모의.
시연 메일함은 데모카페 7·8·9월 + 9월 수정본(윤동우 식대 100,000 → 150,000, 이 테스트에서 만든 가상 파일).
"""
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO = os.path.join(ROOT, "data", "demo")


def _revised_sep(tmp):
    src = os.path.join(DEMO, "데모카페_급여대장_2026-09_시간외수당_다음달.csv")
    s = open(src, encoding="utf-8-sig").read()
    old = '윤동우,02.03.18,시급,"11,000",36,152,28.8,,"1,672,000","316,800",0,"100,000","2,088,800"'
    new = '윤동우,02.03.18,시급,"11,000",36,152,28.8,,"1,672,000","316,800",0,"150,000","2,138,800"'
    assert old in s
    s = s.replace(old, new).replace('"219,480","1,869,320"', '"219,480","1,919,320"')
    s = s.replace('"400,000","8,753,052",,,,,,,"885,020","7,868,032"', '"450,000","8,803,052",,,,,,,"885,020","7,918,032"')
    p = os.path.join(tmp, "데모카페_급여대장_2026-09b_수정본.csv")
    open(p, "w", encoding="utf-8-sig").write(s)
    return p


@pytest.fixture()
def env(tmp_path, monkeypatch):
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
    files = [os.path.join(DEMO, f) for f in ("데모카페_급여대장_2026-07_처음보는헤더.csv", "데모카페_급여대장_2026-08_시간외수당.csv",
                                             "데모카페_급여대장_2026-09_시간외수당_다음달.csv")] + [_revised_sep(tmp)]
    monkeypatch.setattr(mobile, "demo_files", lambda: files)
    return run, mobile, run.app.test_client()


def _press(c, mobile, part):
    for m in reversed(mobile.M().data["messages"]):
        if m["used"]:
            continue
        for ch in m["chips"]:
            if part in ch["label"]:
                c.post("/m/act", data={"action": ch["action"], "args": json.dumps(ch["args"]), "label": ch["label"], "mid": m["id"]})
                return
    raise AssertionError(part)


def test_dispute_then_revision_links_and_corrects_only_that_employee(env):
    run, mobile, c = env
    c.get("/m")
    for lab in ["네, 시작", "내 메일 연결", "네이버", "시연 메일함", "맞아요", "나중에", "시연용 번호", "좋아요"]:
        _press(c, mobile, lab)
    c.post("/m/confirm/2026-07", data={"do": "now"})
    c.post("/m/act", data={"action": "next_mail", "args": "{}"})
    _press(c, mobile, "다음 달부터 자동")
    c.post("/m/confirm/2026-08", data={"do": "now"})
    c.post("/m/act", data={"action": "next_mail", "args": "{}"})
    c.post("/m/confirm/2026-09", data={"do": "now"})
    st = mobile.M().data
    assert "2026-09" in st["sent"]

    # 윤동우가 9월 식대 이의제기 → 담당자에게만
    tok = next(t for t, a in st["alimtalk"].items() if a["period"] == "2026-09" and a["name"] == "윤동우")
    c.post(f"/e/{tok}/dispute", data={"code": "pay", "text": "식대가 덜 들어온 것 같아요"})
    d = mobile.M().data["disputes"][-1]
    assert d["name"] == "윤동우" and not d["to_office"]
    # 세무사 메일은 담당자가 직접 보내고 '보냈어요'만 기록
    c.post(f"/m/dispute/{d['no']}/mail", data={"subject": "확인 요청", "body": "본문"})
    assert mobile.M().dispute(d["no"])["mailed"]

    # 9월 수정본 도착: 이의제기 건의 결과로 묶음 ('문의와 별개로'가 아님)
    c.post("/m/act", data={"action": "next_mail", "args": "{}"})
    st = mobile.M().data
    rev = st["revisions"]["2026-09"][-1]
    assert any(f"이의제기 #{d['no']} 윤동우 님 건이 수정본에서 바뀌었어요: 식대 100,000원 → 150,000원" in t for t in rev["asked"])
    assert [(x["label"], x["old"], x["new"]) for x in rev["disputed"]] == [("식대", "100000", "150000")]
    assert not rev["unasked"]
    card = next(m for m in st["messages"] if m.get("kind") == "revision")
    assert "문의와 별개로" not in card["text"] and "정정본" in card["text"]
    pg = c.get("/m/diff/2026-09").get_data(as_text=True)
    assert "직원 이의제기 건" in pg and "150,000원" in pg and 'class="chg"' in pg

    # 이미 보낸 달 → 바뀐 직원(윤동우)만 정정본, 보내면 이의제기 건은 정정 완료
    assert len(st["corrections"]["2026-09"]) == 1
    n = len(st["alimtalk"])
    c.post("/m/confirm/2026-09", data={"do": "now"})
    st = mobile.M().data
    new = list(st["alimtalk"].values())[n:]
    assert [a["name"] for a in new] == ["윤동우"]
    assert mobile.M().dispute(d["no"])["status"] == "정정 완료"
