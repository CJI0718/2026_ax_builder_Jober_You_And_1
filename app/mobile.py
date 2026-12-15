"""모바일 급여 비서 화면 (/m) · 직원 명세서·이의제기 (/e/<token>).

run.py가 register(app_module)로 붙인다. 엔진·검토·사무소 기능은 run.py 것을 그대로 쓴다.
메일 연결: 실제 메일함(IMAP, 읽기 전용 — mailconn.py) 또는 시연 메일함 = data/demo/*.csv (데모카페 7~12월).
알림톡·음성은 모의 (실제로 보내지 않음).
"""
from __future__ import annotations

import glob
import json
import os
import secrets
import shutil
import sys
import threading
import time
import datetime as dt
from decimal import Decimal
from urllib.parse import quote

from flask import Blueprint, abort, redirect, render_template, request, url_for

from jober_payroll import assistant as AS
from jober_payroll import offices as OF
from jober_payroll.schema import Status

import gmailconn as GC
import mailconn as MC
import rosterfile as RF

bp = Blueprint("mobile", __name__)
R = None                      # run 모듈 (register에서 받음)
DEMO_SENDER = "세무법인 새온결 (시연용)"
OFFICE_NAME = "세무법인 새온결"
UPLOAD_WAY = "직접 올리기"            # 초기 설정에서 메일 연결 대신 파일을 직접 올리는 방식
UPLOAD_SENDER = "직접 올림"
SETUP_DROP = ("start", "way", "upload", "inbox", "mail")   # 이 단계에서 파일을 올리면 '직접 올리기'로 이어감
SETTING_WORDS = ("설정", "바꾸", "바꿔", "고치", "고쳐", "수정", "변경", "연락처", "번호", "사무소")
INBOX_WAY = "전용 주소"              # 회사마다 하나씩 주는 '급여대장 받는 주소' — 세무사가 참조(CC)로 넣으면 앱이 받음
INBOX_DOMAIN = "in.jober-demo.test"  # 시제품: 실제로 메일을 받지 않는 예시 도메인(.test). 실서비스는 메일 수신 서버 필요
COLORS = ["#ECFE75", "#75FBA2", "#96AFF9", "#F3AC6B", "#CEADF9"]


def register(run_module):
    global R
    R = run_module
    run_module.app.register_blueprint(bp)
    if "pytest" not in sys.modules and os.environ.get("JOBER_MAIL_POLL_MIN", "30") != "0":
        threading.Thread(target=_poll_loop, args=(run_module.app,), daemon=True, name="mail-poll").start()


# ───────────────────────── 메일 자동 확인 — 앱 열 때 + 켜져 있는 동안 주기적으로. 보내기는 하지 않는다 (사람이 누름)

LOCK = threading.RLock()                 # 자동 확인과 화면 요청이 상태 파일을 동시에 고치지 않게
OPEN_GAP_MIN = 10                         # 앱을 열 때: 마지막 확인이 이보다 오래됐으면 확인


@bp.before_request
def _hold():
    LOCK.acquire()


@bp.teardown_request
def _release(exc=None):
    try:
        LOCK.release()
    except RuntimeError:
        pass


def _poll_min():
    try:
        return max(1, int(os.environ.get("JOBER_MAIL_POLL_MIN", "30")))
    except ValueError:
        return 30


def auto_check(mst, gap_min, why):
    """연결된 실제 메일함을 확인한다 (gap_min분 안에 확인했으면 건너뜀). 받은 급여대장 수, 건너뛰면 None."""
    P = mst.profile
    if mst.stage != "ready" or not P.get("office_addr") or P.get("mail_auth") not in ("imap", "google"):
        return None
    last = mst.data.get("mail_checked_at")
    if last and (dt.datetime.now() - dt.datetime.fromisoformat(last)).total_seconds() < gap_min * 60:
        return None
    mst.data["mail_checked_at"] = AS._now()
    mst.data["mail_checked_why"] = why
    n = mail_receive(mst, quiet=True)
    if n:
        mst.data.setdefault("hr_pings", []).append({"at": AS._now(), "period": None,
                                                    "text": f"[자버 급여] {P.get('office_name')}에서 급여대장 메일이 왔어요. 앱에서 확인해 주세요."})
    mst.save()
    return n


def _poll_loop(app):
    """앱이 켜져 있는 동안 JOBER_MAIL_POLL_MIN분(기본 30)마다 확인."""
    while True:
        time.sleep(_poll_min() * 60)
        try:
            with LOCK, app.test_request_context("/m"):
                auto_check(M(), _poll_min() - 1, "자동")
        except Exception as e:                       # 자동 확인이 죽어도 앱은 계속
            print(f"[메일 자동 확인] 실패: {type(e).__name__}")


def real():
    """실사용 모드 (app/serve_real.py, JOBER_REAL=1): 시연 메일함·시연용 번호·시연 조작을 숨기고 실제 메일·실제 파일만 쓴다.
    알림톡은 여전히 모의 화면까지만 (실제 발송 없음)."""
    return os.environ.get("JOBER_REAL") == "1"


# 실사용 모드에서 숨기는 버튼: 가상 메일함·가상 번호·시간 흉내, 그리고 메일 수신 서버가 있어야 하는 '전용 주소'
DEMO_ACTIONS = {"connect_demo", "upload_demo", "inbox_demo", "way_inbox", "contacts_demo", "next_mail", "demo_reply", "reserve_due"}


class _Store(AS.MobileStore):
    def say(self, text, chips=None, who="bot", kind="", link=None):
        if real() and chips:
            chips = [c for c in chips if c["action"] not in DEMO_ACTIONS]
        return super().say(text, chips, who=who, kind=kind, link=link)


def M():
    return _Store(os.path.join(R.OUT, "mobile"))


@bp.app_context_processor
def _real_ctx():
    return {"real_mode": real()}


def _cfg(name, default=""):
    """환경변수, 없으면 저장소 .env (git 제외) — 시연용 개인 설정(예: 세무사 전화번호)은 저장소에 넣지 않는다."""
    from jober_payroll.llm.config import _env
    return _env(name, default) or default


def demo_files():
    """시연 메일함. JOBER_DEMO_DIR=data/demo2027 이면 최종 시연용 2027년 1~6월."""
    d = _cfg("JOBER_DEMO_DIR", os.path.join("data", "demo"))
    return sorted(glob.glob(os.path.join(R.ROOT, d, "*.csv")))


# ───────────────────────── 엔진 연결

def _internal(path, data):
    """기존 검토 화면 동작을 그대로 쓴다 (같은 검증·기록)."""
    c = R.app.test_client()
    c.set_cookie("reviewer", "담당자")
    return c.post(path, data=data)


def ingest(mst, path, sender):
    """메일 첨부 → 올린 파일로 저장 → 다시 읽기. (회사, 귀속월, 파일 key) 반환."""
    os.makedirs(R.UPLOADS, exist_ok=True)
    name = os.path.basename(path)
    shutil.copy(path, os.path.join(R.UPLOADS, name))
    return _after_saved(mst, name, sender)


def _after_saved(mst, name, sender):
    """UPLOADS에 저장된 파일을 읽고 '받은 메일/파일'로 기록한다."""
    if name not in mst.data["uploads"]:
        mst.data["uploads"].append(name)
    R.load_all()
    key = R._key("upload", name)
    res = R.STATE["results"].get(key)
    recs = [r for r in res.records] if res else []
    wp = recs[0].workplace if recs else None
    period = max((R._pkey(r) for r in recs), default=None)
    # 같은 회사·같은 달 급여대장이 이미 있으면 '수정본': 이전 판을 기억해 두고(값·원본 줄) 목록에서 뺀 뒤 비교한다
    olds = [x["file"] for x in mst.data["mails"] if x["company"] == wp and x["period"] == period and x["file"] != name
            and os.path.exists(os.path.join(R.UPLOADS, x["file"]))] if wp else []
    rev = None
    if olds:
        old_key = R._key("upload", olds[-1])
        snap = snapshot(wp, period, old_key)
        vdir = os.path.join(R.OUT, "mobile", "versions")
        os.makedirs(vdir, exist_ok=True)
        shutil.move(os.path.join(R.UPLOADS, olds[-1]), os.path.join(vdir, olds[-1]))
        R.load_all()
        rev = compare_versions(mst, wp, period, snap, olds[-1], name)
    mst.data["mails"].append({"at": AS._now(), "from": sender, "file": name, "company": wp, "period": period,
                              "revision_of": olds[-1] if olds else None})
    mst.data["last_rev"] = rev
    return wp, period, key


# ───────────────────────── 실제 메일 (IMAP, 읽기 전용) — 첨부는 엔진으로, 본문은 원문 그대로 담당자에게

MAIL_DIR = "mail_files"         # 같이 온 첨부 중 급여대장이 아닌 것 (R.OUT 아래)


def _mail_fetch(P, **kw):
    """연결 방식에 따라: Gmail 구글 로그인(OAuth) 또는 IMAP. kw = sender, skip, days, limit."""
    if P.get("mail_auth") == "google":
        return GC.fetch(P["mail_addr"], **kw)
    pw = MC.load_secret(P["mail_addr"])
    if not pw:
        raise MC.MailError("저장된 비밀번호가 없어요. 메일을 다시 연결해 주세요.")
    return MC.fetch(P["mail"], P["mail_addr"], pw, P.get("mail_host", ""), **kw)


def _safe_name(n, data):
    n = os.path.basename(n).replace("/", "_").replace("\\", "_").strip() or "첨부"
    base, ext = os.path.splitext(n)
    i = 1
    while os.path.exists(os.path.join(R.UPLOADS, n)):
        with open(os.path.join(R.UPLOADS, n), "rb") as f:
            if f.read() == data:
                return n, False             # 같은 파일이 이미 있음
        i += 1
        n = f"{base} ({i}){ext}"
    return n, True


PAIR_RANK = {".xlsx": 0, ".xlsm": 0, ".xls": 0, ".csv": 0, ".hwpx": 1, ".docx": 1, ".hwp": 1, ".pdf": 2}   # 칸 위치가 정확한 형식 먼저


def _keep_aside(n, data):
    """급여대장으로 쓰지 않는 첨부: R.OUT/mail_files 에 보관만."""
    d = os.path.join(R.OUT, MAIL_DIR)
    os.makedirs(d, exist_ok=True)
    base, ext = os.path.splitext(n)
    i, out = 1, n
    while os.path.exists(os.path.join(d, out)):
        with open(os.path.join(d, out), "rb") as f:
            if f.read() == data:
                return os.path.join(d, out)
        i += 1
        out = f"{base} ({i}){ext}"
    with open(os.path.join(d, out), "wb") as f:
        f.write(data)
    return os.path.join(d, out)


def _cross_check(main_recs, path):
    """같은 메일에 같이 온 같은 이름의 다른 형식 파일(PDF↔엑셀)로 대조만 한다. 금액은 바꾸지 않는다.
    → {"file", "same": True/False/None(못 읽음), "detail"}"""
    from jober_payroll.extract import extract_file
    name = os.path.basename(path)
    try:
        other = [r for r in extract_file(path).records if r.status != Status.EXCLUDED]
    except Exception:
        other = []
    main = [r for r in main_recs if r.status != Status.EXCLUDED]
    if not other:
        return {"file": name, "same": None, "detail": f"{name}은(는) 엔진이 직원을 읽지 못해서 대조하지 못했어요 (보관만)."}
    net = lambda rs: sum((r.net.value for r in rs if r.net and r.net.value is not None), Decimal(0))
    n_main, n_oth = sorted(r.employee.name for r in main), sorted(r.employee.name for r in other)
    s_main, s_oth = net(main), net(other)
    if n_main == n_oth and s_main == s_oth:
        return {"file": name, "same": True,
                "detail": f"같이 온 {name}과(와) 직원 {len(main)}명·실지급 합계 {AS.won(s_main)}원이 같아요 (대조용으로 보관)."}
    diff = []
    if n_main != n_oth:
        only_m = sorted(set(n_main) - set(n_oth))
        only_o = sorted(set(n_oth) - set(n_main))
        diff.append(f"직원 {len(main)}명 vs {len(other)}명"
                    + (f" (엑셀에만: {', '.join(only_m[:3])})" if only_m else "") + (f" ({name}에만: {', '.join(only_o[:3])})" if only_o else ""))
    if s_main != s_oth:
        diff.append(f"실지급 합계 {AS.won(s_main)}원 vs {AS.won(s_oth)}원")
    return {"file": name, "same": False, "detail": f"같이 온 {name}과(와) 내용이 달라요: " + " · ".join(diff) + "."}


def mail_ingest(mst, m):
    """메일 하나: 읽을 수 있는 첨부를 엔진에 넣는다. 직원이 나온 파일만 '급여대장', 나머지는 같이 온 파일로 따로 둔다.
    이름이 같고 형식만 다른 첨부(예: 급여대장.pdf + 급여대장.xlsx)는 **한 장부**: 엑셀을 기준으로 읽고 나머지는 대조용으로만."""
    os.makedirs(R.UPLOADS, exist_ok=True)
    got, other, pairs = [], [], []
    groups = {}
    for name, data in m.files():
        groups.setdefault(os.path.splitext(os.path.basename(name))[0].strip().lower(), []).append((name, data))
    for files in groups.values():
        files.sort(key=lambda x: PAIR_RANK.get(os.path.splitext(x[0])[1].lower(), 3))
        main_key = None
        rest = []
        for name, data in files:
            if main_key:                    # 같은 장부의 다른 형식 → 대조용
                rest.append((name, data))
                continue
            n, new = _safe_name(name, data)
            if new:
                with open(os.path.join(R.UPLOADS, n), "wb") as f:
                    f.write(data)
            wp, period, key = _after_saved(mst, n, m.from_name)
            if wp:
                entry = mst.data["mails"][-1]
                entry.update({"msg_id": m.msg_id, "subject": m.subject, "mail_at": m.date})
                got.append((wp, period, mst.data.pop("last_rev", None), entry))
                main_key = key
            else:                           # 국민연금 고지서 등: 급여대장이 아님 → 목록에서 빼고 보관
                mst.data["mails"].pop()
                mst.data["uploads"].remove(n)
                with open(os.path.join(R.UPLOADS, n), "rb") as f:
                    raw = f.read()
                os.remove(os.path.join(R.UPLOADS, n))
                _keep_aside(n, raw)
                other.append(n)
        for name, data in rest:
            p = _keep_aside(os.path.basename(name), data)
            res = R.STATE["results"].get(main_key)
            c = _cross_check(res.records if res else [], p)
            got[-1][3].setdefault("pairs", []).append(c)
            pairs.append(c)
    if got:
        _hide_samples(mst, {wp for wp, *_ in got})
        R.load_all()
        entry = got[-1][3]
        names = sorted({r.employee.name for _, r in company_recs(got[-1][0], got[-1][1])})
        lines = MC.note_lines(m.body, names)
        entry["note"] = {"from": m.from_name, "addr": m.from_addr, "subject": m.subject, "at": m.date, "lines": lines,
                         "body": MC.body_lines(m.body, limit=40), "others": other, "pairs": pairs}
    mst.data.setdefault("mail_seen", []).append(m.msg_id)
    return got


def _hide_samples(mst, wps):
    """실제 메일로 받은 회사의 '미리 불러온 시험 파일'(--samples)은 목록에서 뺀다 — 같은 회사 장부가 겹쳐 사람 수가 불어나지 않게.
    시험 파일은 지우지 않는다 (PC 화면의 '파일 빼기'와 같은 방식, 되돌릴 수 있음)."""
    hid = mst.data.setdefault("hidden_samples", [])
    for wp in wps:
        for k, _ in R._co_records(wp, None):
            if k.startswith("sample:") and k not in R.STORE.hidden_files:
                R.STORE.hide_file(k)
                hid.append(k)


def mail_receive(mst, only_latest=False, quiet=False):
    """사무소 주소에서 온 새 메일을 읽는다 (오래된 것부터). 받은 급여대장 수, 연결 오류면 None.
    quiet: 자동 확인 — 같은 연결 오류는 한 번만 말한다."""
    P = mst.profile
    try:
        mails = _mail_fetch(P, sender=P["office_addr"], skip=set(mst.data.get("mail_seen", [])))
    except MC.MailError as e:
        if not (quiet and mst.data.get("mail_err") == str(e)):
            again = (url_for("mobile.mail_google") if P.get("mail_auth") == "google"
                     else url_for("mobile.mail_connect", provider=P.get("mail") or "네이버 메일"))
            mst.say(str(e), link={"href": again, "label": "메일 다시 연결"})
        mst.data["mail_err"] = str(e)
        return None
    mst.data.pop("mail_err", None)
    mails = [m for m in mails if m.files()]
    if only_latest:
        mails = [m for m in mails if m.looks_payroll()][:1] or mails[:1]
    n = 0
    for m in reversed(mails):
        got = mail_ingest(mst, m)
        if not got:
            if not m.files() or mst.stage != "ready":
                continue
            unread_file(mst, [n for n, _ in m.files()], m.from_name,
                        f"[메일 도착] {m.from_name}: “{m.subject}” — 첨부를 읽어 봤는데 급여대장으로 읽지 못했어요.")
            continue
        n += 1
        if mst.stage != "ready":            # 초기 설정 중: 설정이 끝나면 rules_ok에서 이어서 본다
            continue
        for wp, period, rev, entry in got:
            why = misplaced(mst, wp, period)
            if why:
                _drop_mail(mst, entry["file"])
                unread_file(mst, [entry["file"]], m.from_name, f"[메일 도착] {m.from_name}: “{m.subject}” — {entry['file']}: {why}.")
                continue
            if rev:
                mst.say(f"[메일 도착] {m.from_name}에서 {month_label(period)} 급여대장 수정본이 왔어요 ({entry['file']}). 이전 판과 비교해 봤어요.")
                revision_card(mst, rev)
            else:
                mst.say(f"[메일 도착] {m.from_name}에서 {month_label(period)}분 급여대장이 왔어요 ({entry['file']}). 읽어 봤어요.")
            review_period(mst, wp, period)
        mail_note(mst, got[-1][3])
    return n


def misplaced(mst, wp, period):
    """읽은 파일을 이 회사·어느 달에 둘지 못 정하면 그 이유. 직원은 읽었어도 회사 이름·귀속월이 파일에 없으면 짐작하지 않는다."""
    co = mst.profile.get("company")
    if not wp:
        return "급여대장으로 읽지 못했어요"
    if not co:
        return ""
    if not period:
        return "직원은 읽었는데 파일에 귀속월이 없어 어느 달 것인지 정하지 못했어요"
    if wp != co:
        return f"직원은 읽었는데 파일의 회사 이름(‘{wp}’)이 {co}와 달라 그대로 두었어요"
    return ""


def _drop_mail(mst, name):
    mst.data["mails"] = [x for x in mst.data["mails"] if x.get("file") != name]


def unread_file(mst, names, sender, lead):
    """급여대장으로 읽지 못한 파일이 옴: 이번 달 '평소와 다른 점' 요약 카드에 올린다 (전화·메일·확인)."""
    wp, p = mst.profile.get("company"), current_period(mst)
    if not (wp and p):
        mst.say(lead + " 원문은 보관함에 남겨 둘게요.")
        return
    for n in names:
        mst.data.setdefault("unread", []).append({"file": os.path.basename(n), "from": sender, "at": AS._now(), "period": p,
                                                 "fmt": (os.path.splitext(n)[1].lstrip(".") or "알 수 없는").upper()})
    held = (mst.data["scheduled"].pop(p, None) or mst.data.get("reserved", {}).pop(p, None)) and p not in mst.data["sent"]
    mst.say(lead + " 수정본일 수 있어서 할 일에 올려 둘게요." + (f" 확인 전까지 {month_label(p)} 발송 준비는 멈췄어요." if held else ""))
    refresh_alerts(mst, wp, p, ping=False)


def mail_note(mst, entry):
    """메일 본문 중 특이사항으로 보이는 줄을 원문 그대로 할 일 카드로. 금액을 바꾸지 않고, 이름만 같다고 그 직원으로 확정하지 않는다."""
    nt = entry.get("note") or {}
    for c in nt.get("pairs") or []:       # 같은 장부의 다른 형식(PDF↔엑셀) 대조 결과 — 다르면 '평소와 다른 점'으로 막힘
        mst.say(("[같은 장부 대조] " if c["same"] is not False else "[같은 장부 대조 · 확인 필요] ") + c["detail"]
                + (" 엑셀 기준으로 읽었고, 확인 전에는 보내지 않아요." if c["same"] is False else ""))
    if not nt.get("lines") and not nt.get("others"):
        return
    rows = []
    for x in nt.get("lines", []):
        rows.append("· " + x["text"] + (f"  ← {', '.join(x['names'])} 님 이야기 같아요" if x["names"] else ""))
    others = nt.get("others") or []
    text = (f"{nt['from']} 메일 본문에 이런 내용이 있어요 (원문 그대로):\n" + "\n".join(rows) if rows else
            f"{nt['from']} 메일에 급여대장 말고도 파일이 같이 왔어요.")
    if others:
        text += f"\n같이 온 파일 {len(others)}개 (급여대장 아님, 보관만): " + ", ".join(others[:4]) + (" …" if len(others) > 4 else "")
    text += "\n본문 숫자로 명세서 금액을 바꾸지는 않아요 — 다르면 원본 확인이나 작성처 문의로 처리해요."
    chips = [chip("확인했어요", "mailnote_ok", dark=True, msg_id=entry.get("msg_id"))]
    link = None
    for x in nt.get("lines", []):
        for nm in x["names"]:
            recs = [r for _, r in company_recs(entry["company"], entry["period"]) if r.employee.name == nm]
            if len(recs) == 1 and not link:   # 그 달에 그 이름이 한 명일 때만 바로가기 (동명이인이면 안 붙임). 링크라 카드는 닫히지 않음
                link = {"href": f"/m/row/{recs[0].record_id}", "label": f"{nm} 님 원본 보기"}
    mst.say(text, chips, kind="mailnote", link=link)


# ───────────────────────── 수정본: 이전 판과 비교 · 문의한 건의 결과 · 묻지 않았는데 바뀐 것

def _asked_key(period, rec, q):
    return f"{period}|{rec.employee.name}|{rec.employee.birth or rec.employee.emp_no or ''}|{q}"


def _vals(rec):
    """비교용 값: 표준 항목(없으면 원본 열 이름) → (금액, 원본 위치). 같은 이름 열이 둘이면 원본 열 이름을 붙인다."""
    out = {}
    for i in rec.items:
        if i.amount.value is None:
            continue
        lab = i.name_std or "".join((i.name_raw or "").split())     # 표준 이름이 없으면 띄어쓰기만 무시한 원본 열 이름
        if lab in out:
            lab = f"{lab}({i.name_raw})"
        out[lab] = [str(i.amount.value), i.amount.source.short() if hasattr(i.amount.source, "short") else "",
                    "지급" if i in rec.pay_items() else "공제"]
    for lab, a in (("지급 계", rec.gross), ("공제 계", rec.deduction_total), ("실지급액", rec.net)):
        if a is not None and a.value is not None:
            out[lab] = [str(a.value), a.source.short() if hasattr(a.source, "short") else ""]
    return out


def snapshot(wp, period, key):
    res = R.STATE["results"].get(key)
    out = {}
    for r in (res.records if res else []):
        if r.workplace != wp or R._pkey(r) != period:
            continue
        k = "|".join(_pkey_person(r.employee))
        out[k] = {"name": r.employee.name, "birth": r.employee.birth or "", "vals": _vals(r), "status": r.status.value,
                  "slice": row_slice(r, key), "file": r.file, "rid": r.record_id}
    return out


def _soft_pairs(old, new):
    """생년월일·사번이 한쪽 판에만 있어 키가 어긋난 사람: 그 이름이 양쪽 '안 맞은 행'에 딱 한 명씩일 때만 짝으로 본다.
    이름만으로 맞춘 것이라 확정이 아니라 '같은 사람인지 확인' 표시를 단다 (명세서는 엔진 보류가 그대로 막음)."""
    lo = [k for k in old if k not in new]
    ln = [k for k in new if k not in old]
    pairs = {}
    for kn in ln:
        nm, idn = kn.split("|", 1)
        cand_o = [k for k in lo if k.split("|", 1)[0] == nm]
        cand_n = [k for k in ln if k.split("|", 1)[0] == nm]
        if len(cand_o) == 1 and len(cand_n) == 1 and (not idn or not cand_o[0].split("|", 1)[1]):
            pairs[cand_o[0]] = kn
    return pairs


def _person_table(ov, nv):
    """한 사람의 이전 판·수정본 값을 항목별로 나란히. 바뀐 줄은 changed=True."""
    rows = []
    order = {"지급": 0, "공제": 1}
    kind = lambda x: (nv.get(x) or ov.get(x) or [None, "", ""])[2:3] or [""]
    tots = ("지급 계", "공제 계", "실지급액")
    for lab in sorted(set(nv) | set(ov), key=lambda x: (x in tots, tots.index(x) if x in tots else order.get(kind(x)[0], 2), x)):
        a, b = ov.get(lab, [None, ""])[0], nv.get(lab, [None, ""])[0]
        rows.append({"label": lab, "old": a, "new": b, "changed": a != b, "total": lab in ("지급 계", "공제 계", "실지급액")})
    return rows


def compare_versions(mst, wp, period, old, old_file, new_file):
    """이전 판(old 스냅숏)과 지금 판을 사람(이름+생년월일/사번)으로 맞춰 비교한다. 행 순서·열 순서·파일 형식은 보지 않는다
    (항목은 표준 이름으로, 금액은 엔진이 원본 칸에서 읽은 값으로 비교)."""
    new = {}
    for _, r in company_recs(wp, period):
        new["|".join(_pkey_person(r.employee))] = r
    soft = _soft_pairs(old, new)
    if soft:                                   # 한쪽에만 생년월일이 있는 사람: 수정본 키로 옮겨 같은 사람으로 비교 (표시는 '확인 필요')
        old = {soft.get(k, k): (dict(v, soft=True) if k in soft else v) for k, v in old.items()}
    removed = [dict(v, key=k) for k, v in old.items() if k not in new]
    added = [{"key": k, "name": r.employee.name, "rid": r.record_id} for k, r in new.items() if k not in old]
    changed = []
    for k, r in new.items():
        if k not in old:
            continue
        nv, ov = _vals(r), old[k]["vals"]
        for lab in sorted(set(nv) | set(ov)):
            a, b = ov.get(lab, [None, ""])[0], nv.get(lab, [None, ""])[0]
            if a != b:
                changed.append({"key": k, "name": r.employee.name, "label": lab, "old": a, "new": b,
                                "src": nv.get(lab, [None, ""])[1], "rid": r.record_id})
    # 문의했던 건의 결과 (특이점 문의 + 보류 질문 문의)
    asked_res, asked_keys = [], set()
    for al in mst.data.get("alerts", {}).get(period, {}).get("items", []):
        if al.get("state") != "asked" or not al.get("pkey"):
            continue
        asked_keys.add(al["pkey"])
        nm = al["pkey"].split("|")[0]
        if al["pkey"] not in new:
            asked_res.append(f"문의했던 ‘{nm}’ 행은 수정본에서 빠졌어요.")
            al["state"] = "ok"
            al["resolved"] = "수정본에서 빠짐"
        elif any(c["key"] == al["pkey"] for c in changed):
            asked_res.append(f"문의했던 ‘{nm}’ 행이 수정본에서 바뀌었어요. 다시 확인할게요.")
        else:
            asked_res.append(f"문의했던 ‘{nm}’ 행은 수정본에서도 그대로예요 — 계속 답변을 기다려요.")
    for ak, a in list(mst.data.get("asked", {}).items()):
        if a["period"] != period:
            continue
        pk = f"{a['name']}|{a['birth']}"
        asked_keys.add(pk)
        r = new.get(pk)
        if r is None:
            asked_res.append(f"문의했던 {a['name']} 님 건: 수정본에서 그 직원이 빠졌어요.")
            mst.data["asked"].pop(ak)
        elif a["q"] not in r.questions:
            asked_res.append(f"문의했던 {a['name']} 님 건은 수정본에서 해결됐어요.")
            mst.data["asked"].pop(ak)
        else:
            asked_res.append(f"문의했던 {a['name']} 님 건은 수정본에서도 그대로예요 — 계속 답변을 기다려요.")
    # 직원 이의제기 건의 결과: 이의제기한 사람(이전 판 행 → 이름+생년월일/사번)이 수정본에서 어떻게 됐는지
    disputed = []
    for d in mst.data.get("disputes", []):
        if d["period"] != period or d["status"] == "정정 완료":
            continue
        k = next((k for k, v in old.items() if v.get("rid") == d["rid"]), None)
        if not k:
            continue
        asked_keys.add(k)
        ch = [c for c in changed if c["key"] == k and c["label"] not in ("지급 계", "공제 계", "실지급액")]
        if k not in new:
            asked_res.append(f"이의제기 #{d['no']} {d['name']} 님 건: 수정본에서 그 직원이 빠졌어요.")
        elif ch:
            what = ", ".join(f"{c['label']} {AS.won(Decimal(c['old'])) if c['old'] else '없음'}원 → "
                             f"{AS.won(Decimal(c['new'])) if c['new'] else '없음'}원" for c in ch)
            asked_res.append(f"이의제기 #{d['no']} {d['name']} 님 건이 수정본에서 바뀌었어요: {what}")
            d["revised"] = new_file
            d["history"].append({"at": AS._now(), "what": f"수정본 도착 — {what}"})
            disputed += ch
        else:
            asked_res.append(f"이의제기 #{d['no']} {d['name']} 님 건은 수정본에서도 그대로예요 — 계속 답변을 기다려요.")
    unasked = [c for c in changed if c["key"] not in asked_keys]
    unasked_add = [a for a in added if a["key"] not in asked_keys]
    unasked_rm = [x for x in removed if x["key"] not in asked_keys]
    if mst.data.get("reserved", {}).pop(period, None):
        mst.say(f"{month_label(period)} 수정본이 와서 예약해 둔 발송을 풀었어요. 바뀐 내용을 보고 다시 눌러 주세요.")
    sent_aff = []
    if period in mst.data["sent"]:
        sent_aff = sorted({c["key"] for c in changed} | {a["key"] for a in added})
        if sent_aff:
            mst.data.setdefault("corrections", {})[period] = [f"{period}|{k}" for k in sent_aff]
    if soft:
        asked_res.append(f"수정본에 생년월일·사번이 없는 직원 {len(soft)}명은 이름으로만 맞춰 비교했어요 "
                         f"({', '.join(sorted(k.split('|')[0] for k in soft.values()))}) — 같은 사람인지 확인해 주세요.")
    people = {}                                # 바뀐 사람(이의제기 포함)마다 이전 판 ↔ 수정본 전체 항목표
    for k in sorted({c["key"] for c in changed}):
        people[k] = {"name": new[k].employee.name, "rid": new[k].record_id, "soft": bool(old[k].get("soft")),
                     "disputed": any(c["key"] == k for c in disputed), "rows": _person_table(old[k]["vals"], _vals(new[k]))}
    rev = {"at": AS._now(), "period": period, "old_file": old_file, "new_file": new_file, "removed": removed, "added": added,
           "changed": changed, "asked": asked_res, "disputed": disputed, "unasked": unasked, "unasked_add": unasked_add, "unasked_rm": unasked_rm,
           "sent_affected": sent_aff, "people": people, "soft": sorted(soft.values()),
           "formats": [os.path.splitext(old_file)[1].lower().lstrip("."), os.path.splitext(new_file)[1].lower().lstrip(".")]}
    mst.data.setdefault("revisions", {}).setdefault(period, []).append(rev)
    R.STORE.log({"event": "수정본 비교", "by": "모바일 비서", "workplace": wp, "period": period, "old_file": old_file,
                 "file": new_file, "reason": f"빠진 행 {len(removed)} · 새 행 {len(added)} · 바뀐 값 {len(changed)}"})
    return rev


def revision_card(mst, rev):
    ml = month_label(rev["period"])
    lines = [f"{ml} 수정본이 왔어요."] + rev["asked"]
    labs = sorted({c["label"] for c in rev["unasked"] if c["label"] not in ("지급 계", "공제 계", "실지급액")})
    if labs:
        names = sorted({c["name"] for c in rev["unasked"]})
        j = '·'.join(labs)
        ga = "이" if (ord(j[-1]) - 0xAC00) % 28 and "가" <= j[-1] <= "힣" else "가"     # 받침 있으면 '이'
        lines.append(f"{'문의와 별개로 ' if rev['asked'] else ''}{j}{ga} 바뀐 직원이 있어요 ({', '.join(names)}).")
    elif rev["unasked"]:
        lines.append("문의와 별개로 합계가 바뀐 직원이 있어요.")
    for x in rev["unasked_rm"]:
        lines.append(f"{x['name']} 님 행이 수정본에서 빠졌어요.")
    for x in rev["unasked_add"]:
        lines.append(f"수정본에 {x['name']} 님 행이 새로 생겼어요.")
    if not (rev["asked"] or rev["unasked"] or rev["unasked_rm"] or rev["unasked_add"]):
        lines.append("이전 판과 금액·직원이 모두 같아요.")
    if rev["sent_affected"]:
        lines.append(f"이미 보낸 명세서 중 {len(rev['sent_affected'])}명이 바뀌어서 정정본을 준비해 뒀어요.")
    btn = f"바뀐 {labs[0]}와 원본 보기" if len(labs) == 1 else "바뀐 내용과 원본 보기"
    mst.say("\n".join(lines), [chip("확인했어요", "revision_ok", period=rev["period"])], kind="revision",
            link={"href": f"/m/diff/{rev['period']}", "label": btn})


def row_slice(rec, key=None, marks=()):
    """폰에서 엑셀 전체 대신: 그 행과 바로 위아래 행을 열 제목과 함께. marks = 테두리를 칠 원본 칸(SourceRef) —
    열 제목 글자가 아니라 엔진이 금액을 읽은 칸 자체로 표시하므로 열 이름·순서·형식이 달라도 맞는 칸에 표시된다."""
    key = key or R.STATE["index"].get(rec.record_id, (None,))[0]
    res = R.STATE["results"].get(key)
    path = R.STATE["paths"].get(key) if key else None
    if not res or not path or not os.path.exists(path) or rec.row_source is None:
        return None
    for g in R.RV._grids(path):
        hit = next(((r, c) for (r, c), cell in g.cells.items() if cell.ref == rec.row_source), None)
        if not hit:
            continue
        r0 = hit[0]
        hdr = max((t.header_row for t in res.tables if t.sheet == g.sheet and t.header_row < r0), default=None)
        rows = [r for r in (r0 - 1, r0, r0 + 1) if 0 < r <= g.nrows and r != hdr and g.row_values(r)]
        cols = [c for c in range(1, g.ncols + 1) if any(g.get(r, c) not in (None, "") for r in rows + ([hdr] if hdr else []))]
        head = [R.RV._fmt(g.get(hdr, c)) if hdr else R.RV._col_name(g, c) for c in cols]
        body = [{"r": r, "me": r == r0, "cells": [R.RV._fmt(g.get(r, c)) for c in cols],
                 "mark": [bool(marks) and getattr(g.cells.get((r, c)), "ref", None) in marks for c in cols]} for r in rows]
        me = next(b for b in body if b["me"])
        mine = [(h, v) for h, v in zip(head, me["cells"]) if v not in ("", None)]
        return {"sheet": g.sheet, "head": head, "rows": body, "row": r0, "file": rec.file, "mine": mine}
    return None


def company_recs(wp, period):
    return R._co_records(wp, period) if wp else []


def review_period(mst, wp, period, fresh_mail=True):
    """이번 달 상태를 보고 다음 말을 고른다: 전원 확정 → 예약, 아니면 질문."""
    recs = company_recs(wp, period)
    mst.data.setdefault("read_sig", {})[period] = _read_sig(recs)
    if not recs:
        mst.say(f"{month_label(period)} 급여대장에서 직원을 찾지 못했어요. 파일을 확인해 주세요.")
        return
    keys = R._co_files(wp, period)
    locked = R._locked_files(keys)
    s = R._summary(recs)
    hold = [r for _, r in recs if r.status == Status.REVIEW]
    ok = [r for _, r in recs if r.status == Status.CONFIRMED]
    ml = month_label(period)
    delegated = sorted({d.split(":", 1)[1].strip() for _, r in recs for d in r.delegated})
    told = mst.data.setdefault("rules_told", [])
    new_rules = [d for d in delegated if d not in told]      # 같은 규칙은 처음 쓴 달에만 말한다 (매달 같은 말 반복 X)
    if fresh_mail and new_rules:
        mst.say("지난번에 정해 주신 규칙대로 처리했어요 — " + " / ".join(new_rules[:3]) + (" 외" if len(new_rules) > 3 else "")
                + ". 합계 검산은 매달 다시 해요. 다음 달부터는 이 말 없이 조용히 적용할게요.")
        told += new_rules
    if fresh_mail or period not in mst.data.get("alerts", {}):
        refresh_alerts(mst, wp, period)
    alerts = open_alerts(mst, period)
    if locked:
        res = R.STATE["results"][locked[0]]
        mst.say(f"{ml} 급여대장에 ‘{res.signals[0]['text'][:40]}’라고 적혀 있어요. 세무사 확인 전 자료일 수 있어서 보내지 않고 기다릴게요.",
                [chip("세무사 확정본 맞아요", "final_ok", key=locked[0], wp=wp, period=period, dark=True),
                 chip("사무소에 확정본 요청", "final_ask", key=locked[0], wp=wp, period=period)], kind="lock")
        return
    if not hold and alerts:
        mst.data["scheduled"].pop(period, None)
        if all(x["state"] == "asked" for x in alerts):
            mst.say(f"{ml} 명세서 {len(ok)}명은 확인됐어요. 작성처에 물어본 {len(alerts)}건의 답을 기다리는 중이에요. 수정본이 오면 이어서 볼게요.")
        else:
            mst.say(f"{ml} 명세서 {len(ok)}명은 확인됐어요. 평소와 다른 점 {len(alerts)}가지를 사장님이 먼저 봐 주시면 보낼 수 있어요.")
        return
    if not hold:
        pay = (s["dates"] or ["지급일"])[0]
        mst.data["scheduled"][period] = {"wp": wp, "at": AS._now(), "pay_date": pay}
        mst.say(f"{ml} 명세서 {len(ok)}명, 새로 확인할 내용이 없어요. 실지급 합계 {AS.won(s['net'])}원 · 지급일 {pay}.\n"
                "발송 대상을 확인하고 지금 보내거나 오전 9시로 예약해 주세요. 사장님이 누르기 전에는 나가지 않아요.",
                kind="schedule", link={"href": f"/m/confirm/{period}", "label": "발송 대상 확인"})
        return
    mst.data["scheduled"].pop(period, None)
    mst.say(f"{ml} 직원 {len(recs)}명 중 {len(ok)}명은 확정했고, {len(hold)}명은 확인이 필요해요.")
    if not ask_next(mst, wp, period, recs) and not alerts:
        mst.say(f"{ml} 남은 확인은 작성처 답변을 기다리는 중이에요. 수정본이 오면 이어서 볼게요.")


def _check_numbers(r, q):
    """검산이 안 맞아 보류한 질문이면 원본 숫자로 한 줄 더 (사장님이 무엇이 틀렸는지 바로 보게). 숫자는 엔진 검산 결과 그대로."""
    for c in r.checks:
        if c.ok is False and c.name.startswith("지급총액 − 공제총액") and "실지급액과 다름" in q:
            m = __import__("re").match(r"([\d,.-]+) − ([\d,.-]+) = ([\d,.-]+) / 원본 ([\d,.-]+)", c.detail)
            if m:
                return (f"\n계산하면 지급 {m.group(1)} − 공제 {m.group(2)} = {m.group(3)}원인데, "
                        f"급여대장 실지급액 칸은 {m.group(4)}원이에요.")
            return f"\n({c.detail})"
    return ""


def ask_next(mst, wp, period, recs):
    """보류 하나를 골라 질문. 같은 '처음 보는 열'은 여러 직원이라도 한 번만 묻는다."""
    from jober_payroll import suggest as SG
    carded = {x.get("rid") for x in open_alerts(mst, period)}          # 특이점 카드로 이미 묻는 행
    asked = mst.data.get("asked", {})
    if calc_card(mst, wp, period, recs, carded, asked):
        return True
    for _, r in recs:
        if r.status != Status.REVIEW or r.record_id in carded:
            continue
        if r.questions and _asked_key(period, r, r.questions[0]) in asked:   # 지난 판에서 이미 물어본 같은 질문 → 답변 대기
            continue
        cands = SG.candidates_for(r)
        for q, e in cands.items():
            top = next((c for c in e["cands"] if c.get("number")), e["cands"][0] if e["cands"] else None)
            raw = e["raw"]
            n = sum(1 for _, x in recs if any(v["raw"] == raw for v in SG.candidates_for(x).values()))
            why = ""
            if top:
                rs = [t for t, _ in top.get("reasons", [])]
                why = " 숫자로 계산해 보면 원본 금액과 딱 맞아요." if "숫자" in rs else " 이름이 비슷해요(숫자로는 확인 못 함)."
            chips = []
            if top:
                chips.append(chip(f"{top['code']} · 다음 달부터 자동", "pick_std", rid=r.record_id, item=e["item_key"], std=top["code"], rule="on", raw=raw, dark=True))
                chips.append(chip(f"이번 달만 {top['code']}", "pick_std", rid=r.record_id, item=e["item_key"], std=top["code"], rule="", raw=raw, wp=wp, period=period))
            chips.append(chip("사무소에 물어보기", "ask_office", rid=r.record_id, code="inferred_pay", raw=raw))
            mst.say(f"처음 보는 열 ‘{raw}’ ({n}명)이 있어요. " + (f"{top['code']}(으)로 보면 될까요?" if top else "어떤 항목인지 모르겠어요.") + why,
                    chips, kind="question", link={"href": f"/m/row/{r.record_id}", "label": "원본 한 줄 보기"})
            return True
        q = r.questions[0]
        k = R.RV.classify(q)
        if k.code == "annual_unused" and annual_card(mst, r, q, period):
            return True
        chips = [chip("사무소에 물어보기", "ask_office", rid=r.record_id, code=k.code)]
        mst.say(f"{r.employee.name} — {k.label}: {q}" + _check_numbers(r, q), chips, kind="question",
                link={"href": f"/m/row/{r.record_id}", "label": "원본 한 줄 보기"})
        return True
    return False


CALC_WHY = ("연장·야간·휴일수당처럼 시간에 따라 달라지는 돈은 임금명세서에 계산방법(시간 수 포함)을 적어야 해요 — "
            "근로기준법 제48조②, 시행령 제27조의2 제5호.")
CALC_WARN = "그냥 보내면 계산방법이 빠진 명세서가 나가요. 법정 기재사항 누락이라 과태료 대상이 될 수 있어요 (1차 1명당 20만 원)."


def _calc_only(r):
    """보류 사유가 모두 '계산방법(시간) 근거 없음'뿐인 직원 — 금액·합계·식별은 이미 맞음."""
    return r.status == Status.REVIEW and r.questions and all(R.RV.classify(q).code in R.RV.WAIVABLE for q in r.questions)


def calc_card(mst, wp, period, recs, carded=(), asked=None):
    """'계산방법 근거만 없음' 보류는 직원마다 묻지 않고 카드 하나로: 세무사에게 묻기 / 그냥 보내기(경고)."""
    asked = asked or {}
    group = [r for _, r in recs if _calc_only(r) and r.record_id not in carded
             and _asked_key(period, r, r.questions[0]) not in asked]
    if not group:
        return False
    items = sorted({i.name_raw for r in group for i in r.pay_items()
                    for q in r.questions if q.startswith(f"{i.name_raw} ")})
    names = ", ".join(r.employee.name for r in group[:5]) + (f" 외 {len(group) - 5}명" if len(group) > 5 else "")
    rids = [r.record_id for r in group]
    mst.say(f"{names} — {len(group)}명은 금액은 다 맞게 읽었는데, {'·'.join(items) or '시간 수당'}의 근로시간이 급여대장에 없어요.\n"
            f"⚖️ {CALC_WHY}\n⚠️ {CALC_WARN}",
            [chip("세무사에게 묻기", "ask_office_many", rids=rids, code="hours", wp=wp, period=period, dark=True),
             chip("그냥 보내기", "send_anyway", rids=rids, wp=wp, period=period)], kind="question")
    return True


ANNUAL_WHY = ("남은 연차를 돈으로 준 거라면, 임금명세서에 계산방법(미사용 일수 × 1일 통상임금)을 꼭 적어야 해요 — "
              "근로기준법 제48조②, 시행령 제27조의2 제5호. 지금 급여대장에는 일수가 없어서 이대로는 명세서를 확정하지 않았어요. "
              "매달 정해진 금액으로 주는 고정 수당이면 계산방법은 적지 않아도 돼요.")


def _annual_item(rec):
    return next((i for i in rec.pay_items() if i.name_std == "연차미사용수당" and i.amount.value), None)


def annual_card(mst, rec, q, period):
    """연차수당 카드: 사람이 아는 '사실'로 묻고, 법 근거는 '왜 묻나요'로 그대로 보여 준다.
    같은 항목을 지난달 비교(새 지급 항목)로도 잡았으면 그 사실을 한 줄로 넣고 카드는 하나만."""
    it = _annual_item(rec)
    if not it:
        return False
    lines = [f"{rec.employee.name} 연차수당 {AS.won(it.amount.value)}원, 어떤 돈인가요?"]
    al = next((x for x in open_alerts(mst, period) if x["code"] in (f"item:{it.name_std}", f"item:{it.name_raw}")), None)
    if al:
        al["merged"] = rec.record_id
        lines.append(f"지난달엔 없던 항목이에요 (평소와 다른 점).")
    m = mst.say("\n".join(lines),
                [chip("매달 주는 고정 수당이에요", "annual_fixed", rid=rec.record_id, item=f"지급:{it.name_raw}", period=period, dark=True),
                 chip("작성처에 물어보기", "ask_office", rid=rec.record_id, code="annual_unused")],
                kind="question", link={"href": f"/m/annual/{rec.record_id}", "label": "남은 연차를 돈으로 준 거예요"})
    m["why"] = ANNUAL_WHY
    m["law"] = True
    return True


# ───────────────────────── 작성처 답장 (파일 없이 말로만 온 답) → 비서가 읽고 선택지 제안 → 담당자가 OK

import re as _re

_ANS_MISSING = ("missing", "빠진 항목이에요 · 수정본 요청", _re.compile(r"누락|빠진|빠졌|추가해|넣어야|반영해야|수정본"))
REPLY_CHOICES = {   # 질문 종류(엔진 Kind.form)별 답장 → 선택지. 지금은 정해 둔 말 규칙으로 읽는다 (AI 읽기는 미결정 — docs/05)
    "ack": [("ignore", "명세서와 무관한 숫자예요", _re.compile(r"무시|메모|계산용|넣지 않|안 넣|관련 없|무관|그대로 진행")), _ANS_MISSING],
    "annual": [("fixed", "매달 주는 고정 수당이에요", _re.compile(r"고정|매달|매월|정액")),
               ("unused", "남은 연차를 돈으로 준 거예요", _re.compile(r"미사용|남은 연차|안 쓴|못 쓴|정산"))],
}


def reply_choices(form):
    return REPLY_CHOICES.get(form, [_ANS_MISSING])


def read_reply(text, form="ack"):
    hits = [c for c, _, rx in reply_choices(form) if rx.search(text or "")]
    return hits[0] if len(hits) == 1 else None       # 둘 다 걸리거나 아무것도 없으면 '모르겠음' → 사람이 고름


def asked_record(mst, key, a):
    """문의한 건의 지금 판 행: 같은 달 · 이름 + 생년월일(또는 사번) 키가 같고 같은 질문이 아직 남은 행 (이름만으로 잇지 않음)."""
    for _, r in company_recs(mst.profile.get("company"), a["period"]):
        if _asked_key(a["period"], r, a["q"]) == key and a["q"] in r.questions:
            return r
    return None


def reply_arrived(mst, key, text, sender):
    """작성처 답장이 왔을 때: 문의 건과 잇고, 읽은 결과를 '추천'으로 보여 주는 카드 하나. 처리는 담당자가 고를 때만."""
    a = mst.data["asked"].get(key)
    rec = asked_record(mst, key, a) if a else None
    if not rec:
        mst.say(f"{sender} 답장이 왔는데 이어 볼 문의 건을 찾지 못했어요. 대화 기록에서 확인해 주세요.")
        return
    k = R.RV.classify(a["q"])
    opts = reply_choices(k.form)
    guess = read_reply(text, k.form)
    mst.data.setdefault("replies", []).append({"at": AS._now(), "from": sender, "key": key, "text": text, "guess": guess})
    names = {c: lab for c, lab, _ in opts}
    head = f"{sender} 답장 · {a['name']} — {k.label}\n“{text}”\n"
    head += f"→ 답장대로라면 ‘{names[guess]}’예요. 이렇게 처리할까요?" if guess else "→ 답장만으로는 어느 쪽인지 모르겠어요. 골라 주세요."
    order = sorted(opts, key=lambda o: o[0] != guess)
    chips = [chip(("맞아요 · " if c == guess else "") + lab, "reply_pick", key=key, pick=c, dark=c == guess) for c, lab, _ in order]
    m = mst.say(head, chips, kind="reply", link={"href": f"/m/row/{rec.record_id}", "label": "원본 한 줄 보기"})
    m["why"] = ("답장은 원본 칸이 아니라 사람이 쓴 말이라 비서가 잘못 읽을 수 있어요. 담당자님이 고른 답이 명세서를 확정하는 근거로 "
                "답장 원문과 함께 기록돼요.")


def month_label(p):
    return AS.month_label(p)


def chip(label, action, dark=False, **args):
    return {"label": label, "action": action, "args": args, "dark": dark}


def _vkey(period, e):
    return f"{period}|{e.name}|{e.birth or e.emp_no or ''}"


def mock_send(mst, wp, period, kind="명세서", only=None):
    """모의 발송. 직원별로 '어느 판(파일 지문)을 보냈는지' 남기고, 같은 판을 같은 사람에게 두 번 보내지 않는다.
    only: 정정본처럼 일부 직원만 보낼 때 그 직원 키(_vkey) 집합."""
    recs = [r for _, r in company_recs(wp, period) if r.status == Status.CONFIRMED]
    locked = set(R._locked_files(R._co_files(wp, period)))
    recs = [r for r in recs if not any(k == R.STATE["index"][r.record_id][0] for k in locked)]
    sv = mst.data.setdefault("sent_versions", {})
    if only is not None:
        recs = [r for r in recs if _vkey(period, r.employee) in only]
    dup = [r for r in recs if sv.get(_vkey(period, r.employee), {}).get("sha") == r.file_sha]
    recs = [r for r in recs if r not in dup]
    now = AS._now()
    os.makedirs(R.OUT, exist_ok=True)
    with open(R.SEND_LOG, "a", encoding="utf-8") as f:
        for r in recs:
            t = mst.alimtalk(r.record_id, r.employee.name, period, kind)
            mst.data["alimtalk"][t]["who"] = r.employee.birth or r.employee.emp_no or ""   # 동명이인 구분 (수정본 뒤 다시 잇기)
            sv[_vkey(period, r.employee)] = {"sha": r.file_sha, "file": r.file, "at": now, "kind": kind,
                                             "net": str(r.net.value) if r.net else None}
            f.write(json.dumps({"at": now, "record_id": r.record_id, "file": r.file, "sha": r.file_sha, "workplace": r.workplace,
                                "period": r.period, "name": r.employee.name, "birth": r.employee.birth,
                                "channel": "카카오 알림톡", "net": str(r.net.value) if r.net else None, "kind": kind,
                                "result": "모의 발송 완료 (실제 전송 없음)", "contact": "직원 명부 (시연용 번호)",
                                "by": "모바일 비서", "confirmed_by": r.confirmed_by}, ensure_ascii=False) + "\n")
    if only is None:
        mst.data["sent"][period] = {"at": now, "n": len(recs) + len(dup), "dup": len(dup)}
    else:
        mst.data["sent"].setdefault(period, {"at": now, "n": 0})["fixed_at"] = now
        mst.data.get("corrections", {}).pop(period, None)
        done = {r.employee.name for r in recs}
        for d in mst.data.get("disputes", []):     # 수정본으로 바뀐 이의제기 건: 그 직원에게 정정본이 나가면 '정정 완료'
            if d["period"] == period and d.get("revised") and d["status"] != "정정 완료" and d["name"] in done:
                d["status"] = "정정 완료"
                d["history"].append({"at": now, "what": "정정본 발송 (모의)"})
    mst.data["scheduled"].pop(period, None)
    _close_send_msgs(mst, period)
    return len(recs)


def _next_9am(mst, pay_date=None):
    """예약 시각: 지급일 오전 9시. 지급일이 이미 지났으면(시연 데이터) 다음 오전 9시."""
    import datetime as dt
    hh, mm = (mst.profile.get("send_time") or "09:00").split(":")
    now = dt.datetime.now()
    try:
        t = dt.datetime.fromisoformat(f"{pay_date}T{hh}:{mm}:00") if pay_date else None
    except ValueError:
        t = None
    if not t or t <= now:
        t = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
        if t <= now:
            t += dt.timedelta(days=1)
    return t.isoformat(timespec="minutes")


def _when_label(when):
    return f"{int(when[5:7])}/{int(when[8:10])} 오전 {int(when[11:13])}시" if when else ""


def _close_merged(mst, period, rid):
    for x in mst.data.get("alerts", {}).get(period, {}).get("items", []):
        if x.get("merged") == rid:
            x["state"] = "ok"


def fire_reservations(mst, force=False):
    """사람이 예약한 발송만 그 시각에 보낸다. 보내기 직전에 다시 본다: 확인할 게 생겼거나 파일이 바뀌었으면 보내지 않고 예약을 푼다."""
    out = 0
    for p, rv in list(mst.data.get("reserved", {}).items()):
        if not force and AS._now() < rv["when"]:
            continue
        recs = [r for _, r in company_recs(rv["wp"], p)]
        changed = {_vkey(p, r.employee): r.file_sha for r in recs} != rv["shas"]
        blocked = any(r.status != Status.CONFIRMED for r in recs) or open_alerts(mst, p) or R._locked_files(R._co_files(rv["wp"], p))
        mst.data["reserved"].pop(p)
        if changed or blocked:
            mst.say(f"{month_label(p)} 예약 발송을 멈췄어요 — 예약한 뒤 " + ("급여대장이 바뀌었어요" if changed else "확인할 것이 생겼어요")
                    + ". 확인한 뒤 다시 눌러 주세요.", link={"href": f"/m/confirm/{p}", "label": "발송 대상 확인"})
            continue
        n = mock_send(mst, rv["wp"], p)
        out += n
        mst.say(f"예약대로 보냈어요 ✓ {month_label(p)} 명세서 {n}명 · 카카오 알림톡 (모의, 예약: 담당자).",
                link={"href": url_for("mobile.employee_list", period=p), "label": "직원이 받은 알림톡 보기"})
    return out


def _close_send_msgs(mst, period):
    """보낸 달의 '지금 보내기/멈추기' 버튼은 어디서 보냈든 끈다 (할 일 카드에 남지 않게)."""
    for m in mst.data["messages"]:
        if any(c["action"] in ("send", "stop") and c["args"].get("period") == period for c in m["chips"]):
            m["used"] = True


# ───────────────────────── 평소 화면 (홈 카드)

def current_period(mst):
    wp = mst.profile.get("company")
    ps = R._companies().get(wp, {}).get("periods", []) if wp else []
    return ps[-1] if ps else None


def hero(mst, focus=None):
    """달 카드(기본은 이번 달): 금액·인원·언제 나가는지·누를 버튼. 지난 달을 누르면 그 달이 같은 모양으로 크게 뜬다."""
    wp, cur = mst.profile.get("company"), current_period(mst)
    p = focus or cur
    if not p:
        return None
    recs = company_recs(wp, p)
    s = R._summary(recs)
    n = len(s["ok"]) + len(s["hold"])
    pay = (s["dates"] or [None])[0]
    sent, sch = mst.data["sent"].get(p), mst.data["scheduled"].get(p)
    locked = R._locked_files(R._co_files(wp, p))
    h = {"period": p, "year": p[:4], "label": month_label(p), "n": n, "amount": AS.won(s["net"]) + "원", "pay": pay,
         "wp": wp, "buttons": [], "focus": p != cur}
    if sent:
        h.update(tone="mint", state=f"알림톡 {sent['n']}명 발송 완료 · {sent['at'][5:10].replace('-', '/')}",
                 link={"href": url_for("mobile.employee_list", period=p), "label": "받은 알림톡 보기"})
        if mst.data.get("corrections", {}).get(p):
            h.update(tone="orange", state=f"수정본이 와서 {len(mst.data['corrections'][p])}명 정정본을 준비했어요",
                     link={"href": f"/m/confirm/{p}", "label": "정정본 보낼 사람 확인", "big": True})
    elif mst.data.get("reserved", {}).get(p):
        rv = mst.data["reserved"][p]
        h.update(tone="lime", state=f"{_when_label(rv['when'])} 알림톡 예약 · 사장님이 예약함",
                 link={"href": f"/m/confirm/{p}", "label": "예약 보기"})
        h["buttons"] = [chip("예약 취소", "stop", wp=wp, period=p)]
    elif sch:
        when = f"{pay[5:7].lstrip('0')}/{pay[8:10].lstrip('0')}" if pay else "지급일"
        h.update(tone="lime", state=f"새로 확인할 내용이 없어요 · 지급일 {when}",
                 link={"href": f"/m/confirm/{p}", "label": "발송 대상 확인", "big": True})
    elif locked:
        h.update(tone="orange", state="세무사 확인 전 자료라 기다리는 중")
    elif s["hold"]:
        h.update(tone="lavender", state=f"확인할 것 {len(s['hold'])}명 · 아래 할 일")
    elif open_alerts(mst, p) and all(x["state"] == "asked" for x in open_alerts(mst, p)):
        h.update(tone="lavender", state="작성처 답변 대기 · 수정본이 오면 이어서 볼게요")
    elif open_alerts(mst, p) and not s["hold"]:
        h.update(tone="lavender", state="평소와 다른 점 확인 후 보낼 수 있어요")
    elif _sendable(wp, p):
        h.update(tone="gray", state="보낼 준비 됐어요",
                 link={"href": f"/m/confirm/{p}", "label": "발송 대상 확인", "big": True})
    else:
        h.update(tone="gray", state="확인 중")
    return h


def todos(mst):
    """사장님이 눌러야 하는 것만: 평소와 다른 점·질문·발송 잠금·처리 중 이의제기."""
    cards = []
    for p, v in sorted(mst.data.get("alerts", {}).items(), reverse=True):     # 평소와 다른 점: 달마다 요약 카드 하나 + 선택지 3개
        items = [x for x in v["items"] if x["state"] == "new" and (p not in mst.data["sent"] or x.get("kind") == "unread")
                 and not _merged_live(mst, x)]
        if items:
            cards.append({"type": "report", "period": p, "items": items})
    seen, msgs = set(), []
    for x in reversed(mst.data["messages"]):          # 같은 질문이 여러 번 남았으면 마지막 것만, 지난 판·보낸 달 질문은 빼기
        if x["who"] == "bot" and x["chips"] and not x["used"] and x.get("kind") in ("revision", "reply", "question", "lock", "mailnote")                 and x["text"] not in seen and _live_q(mst, x):
            seen.add(x["text"])
            msgs.append(x)
    msgs.reverse()
    def _rev_done(x):        # 수정본 카드: 그 달을 이미 보냈고 남은 정정본도 없으면 지난 일 — 할 일에서 뺀다 (대화 기록·보관함엔 남음)
        p = next((c["args"].get("period") for c in x["chips"] if c.get("args")), None)
        return x.get("kind") == "revision" and p in mst.data["sent"] and not mst.data.get("corrections", {}).get(p)
    msgs = [x for x in msgs if not _rev_done(x)]
    top = ("revision", "reply", "mailnote")        # 수정본 도착 · 작성처 답장 · 메일 본문 특이사항이 맨 위, 그다음 평소와 다른 점 요약
    cards = [{"type": "msg", "m": x} for x in msgs if x.get("kind") in top] + cards
    cards += [{"type": "msg", "m": x} for x in msgs if x.get("kind") not in top]
    cards += [{"type": "dispute", "d": d} for d in mst.data["disputes"] if d["status"] != "정정 완료" and not d.get("mailed")]
    return cards


def _merged_live(mst, al):
    """질문 카드에 합친 특이점: 그 질문이 아직 열려 있으면 따로 보여 주지 않는다."""
    rid = al.get("merged")
    return bool(rid) and any(m.get("kind") == "question" and not m["used"] and (m.get("link") or {}).get("href", "").endswith(rid)
                             for m in mst.data["messages"])


def _live_q(mst, x):
    href = (x.get("link") or {}).get("href", "")
    if x.get("kind") != "question" or not href.startswith("/m/row/"):
        return True
    hit = R.STATE["index"].get(href.rsplit("/", 1)[1])
    return bool(hit) and hit[1].status == Status.REVIEW and R._pkey(hit[1]) not in mst.data["sent"]


def waiting(mst):
    """작성처(세무사) 답변을 기다리는 것 — 할 일과 따로. 수정본이 오면 결과를 이어서 알려 준다."""
    out = []
    for p, v in sorted(mst.data.get("alerts", {}).items(), reverse=True):
        for x in v["items"]:
            if x["state"] == "asked" and p not in mst.data["sent"]:
                out.append({"period": p, "title": x["title"], "to": x.get("to") or mst.profile.get("office") or "작성처",
                            "at": x.get("asked_at", ""), "rid": x.get("rid"), "code": x["code"]})
    for a in mst.data.get("asked", {}).values():
        out.append({"period": a["period"], "title": f"{a['name']} — {a['q']}", "to": a.get("to") or "작성처", "at": a["at"], "rid": None})
    for d in mst.data["disputes"]:
        if d["status"] != "정정 완료" and d.get("mailed"):
            out.append({"period": d["period"], "title": f"이의제기 #{d['no']} {d['name']} · {d['label']}", "to": d.get("office") or "세무사",
                        "at": d["mailed"], "rid": None, "dispute": d["no"]})
    return out


def notices(mst):
    """방금 한 일의 결과 (버튼 없는 비서 말) — 한 번 보여 주고 사라진다. 전체는 '대화 기록'에."""
    i = mst.data.get("flash")
    if i is None:
        return []
    out = [x for x in mst.data["messages"][i:] if x["who"] == "bot" and not x["chips"] and x.get("kind") not in ("dispute", "alert")]
    return out[-3:]


# ───────────────────────── 평소와 다른 점 (지난달과 비교하는 규칙 — AI 짐작 아님)

ALERT_PCT_DEFAULT = 10   # 실지급 합계 변화 알림 기준(%). 임의로 정한 처음 값 — 회사마다 바꿀 수 있게 profile에 둔다


def _who(e):
    """직원 명단(알림톡 번호)에서 동명이인을 가르는 값: 생년월일, 없으면 사번 (_pkey_person과 같은 규칙)."""
    return e.birth or e.emp_no or ""


def _pkey_person(e):
    """같은 사람 판단: 이름 + 생년월일(없으면 사번). 이름만 같으면 같은 사람으로 보지 않는다."""
    return (e.name, e.birth or e.emp_no or "")


def _std_sum(recs):
    out = {}
    for r in recs:
        for i in r.pay_items():
            if i.name_std and i.amount.value:
                out[i.name_std] = out.get(i.name_std, Decimal(0)) + i.amount.value
    return out


def _std_sum_ded(recs):
    out = {}
    for r in recs:
        for i in r.deduction_items():
            if i.name_std and i.amount.value:
                out[i.name_std] = out.get(i.name_std, Decimal(0)) + i.amount.value
    return out


def is_yearend(recs, files=()):
    words = ("연말정산", "정산세액", "정산 소득세", "정산소득세")
    return any(w in (i.name_raw or "") or w in (i.name_std or "") for r in recs for i in r.items for w in words) \
        or any("연말정산" in (f or "") for f in files)


def detect_alerts(mst, wp, p):
    """이번 달 급여대장에서 지난달과 다른 점. 각 항목은 근거(사람·항목·금액)를 함께 단다."""
    cur = [r for _, r in company_recs(wp, p) if r.status != Status.EXCLUDED]
    ps = R._companies().get(wp, {}).get("periods", [])
    before = [x for x in ps if x < p]
    out = []
    files = [x["file"] for x in mst.data["mails"] if x["period"] == p]
    for x in mst.data["mails"]:
        if x["period"] == p and x["company"] == wp and x.get("file") in mst.data.get("uploads", []):
            for c in x.get("pairs") or []:
                if c["same"] is False:
                    out.append({"code": f"pair:{c['file']}", "title": f"같이 온 {c['file']}과(와) 내용이 달라요",
                                "detail": c["detail"] + " 엑셀 기준으로 읽었어요. 어느 쪽이 맞는지 작성처에 확인해 주세요."})
    for u in mst.data.get("unread", []):
        if u["period"] == p:
            out.append({"code": f"unread:{u['file']}", "kind": "unread", "title": f"읽지 못한 파일이 왔어요 ({u['file']})",
                        "detail": f"{u['from']} 메일 첨부 · {u['fmt']} 형식 — 급여대장으로 읽지 못했어요. 수정본일 수 있으니 "
                                  "엑셀로 다시 받거나 작성처에 확인해 주세요. 원본은 보관함에 있어요."})
    if is_yearend(cur, files):
        out.append({"code": "yearend", "title": "연말정산분이 들어 있어요",
                    "detail": "연말정산 결과(환급·추가 납부)가 이번 급여에 반영된 것 같아요. 보관함 ‘연말정산’ 폴더에도 넣어 둘게요."})
    # 사번·생년월일이 모두 없는 행: '새 직원'이라고 묻지 않고, 명세서에 넣을 행인지 한 장으로 묻는다 (엔진 보류 질문과 합침)
    for r in cur:
        if not (r.employee.birth or r.employee.emp_no):
            out.append({"code": f"noid:{r.employee.name}", "kind": "noid", "rid": r.record_id, "pkey": f"{r.employee.name}|",
                        "title": f"‘{r.employee.name}’ 행을 직원 명세서에 포함해야 할지 확인이 필요해요",
                        "detail": "급여대장에는 이름이 있지만 사번과 생년월일이 모두 비어 있어요."})
    if not before:
        return out
    prev = [r for _, r in company_recs(wp, before[-1]) if r.status != Status.EXCLUDED]
    pk = {_pkey_person(r.employee) for r in prev}
    ck = {_pkey_person(r.employee) for r in cur}
    roster = {(x["name"], x.get("birth") or "") for x in mst.profile.get("roster", [])}
    for r in cur:
        k = _pkey_person(r.employee)
        if not k[1]:
            continue          # 위 '포함 여부' 카드로 이미 물음
        if k not in pk:
            miss = [] if k[1] else ["생년월일·사번 없음"]
            if (r.employee.name, _who(r.employee)) not in roster:
                miss.append("알림톡 번호 없음")
            twin = sorted({b for n, b in pk if n == k[0] and b and b != k[1]})   # 이름만 같은 기존 직원 — 묶지 않는다
            out.append({"code": f"new:{r.employee.name}:{k[1]}",
                        "title": f"새 직원 {r.employee.name}" + (" (동명이인)" if twin else ""),
                        "detail": ("지난달 대장에 없던 사람이에요" if not twin else
                                   f"기존 {r.employee.name} 님(생년월일 {', '.join(twin)})과 이름만 같고 생년월일({k[1]})이 달라 "
                                   "다른 사람으로 따로 처리했어요") + (" · " + " · ".join(miss) if miss else "") + ".",
                        "rid": r.record_id, "roster": "알림톡 번호 없음" in miss})
    for r in prev:
        if _pkey_person(r.employee) not in ck:
            out.append({"code": f"gone:{r.employee.name}:{_pkey_person(r.employee)[1]}", "title": f"{r.employee.name} 님이 이번 달 대장에 없어요",
                        "detail": "퇴사했거나 빠진 건지 확인해 주세요."})
    fm = lambda per: {os.path.splitext(x["file"])[1].lower().lstrip(".") for x in mst.data["mails"]
                      if x["period"] == per and x["company"] == wp and x.get("file") in mst.data.get("uploads", [])}
    f1, f0 = fm(p), fm(before[-1])
    if f1 and f0 and not (f1 & f0):
        out.append({"code": f"fmt:{'/'.join(sorted(f1))}", "title": "파일 형식이 평소와 달라요",
                    "detail": f"지난달 {'·'.join(sorted(f0)).upper()} → 이번 달 {'·'.join(sorted(f1)).upper()}. 칸 위치가 달라 잘못 읽힐 수 있어서 금액을 한 번 더 봐 주세요."})
    sd = lambda per: {x["from"] for x in mst.data["mails"] if x["period"] == per and x["company"] == wp and x.get("from")}
    s1, s0 = sd(p), sd(before[-1])
    if s1 and s0 and not (s1 & s0):
        out.append({"code": f"from:{'/'.join(sorted(s1))}", "title": "보낸 곳이 평소와 달라요",
                    "detail": f"지난달 {', '.join(sorted(s0))} → 이번 달 {', '.join(sorted(s1))}."})
    sn, sp = _std_sum(cur), _std_sum(prev)
    for name in sorted(set(sn) - set(sp)):
        who = [r.employee.name for r in cur for i in r.pay_items() if i.name_std == name and i.amount.value]
        out.append({"code": f"item:{name}", "title": f"새 지급 항목 ‘{name}’",
                    "detail": f"지난달엔 없던 항목이에요 · {', '.join(who[:3])}{' 외' if len(who) > 3 else ''} · 합계 {AS.won(sn[name])}원."})
    # 어느 달이든 표준 이름이 안 붙은 열이 있으면 '새 항목/빠진 항목'이 아니라 이름만 바뀐 열일 수 있음 → 묻지 않는다 (질문 카드가 먼저)
    unmapped = any(not i.name_std and i.amount.value for r in cur + prev for i in r.items)
    if not unmapped:
        for name in sorted(set(sp) - set(sn)):
            who = [r.employee.name for r in prev for i in r.pay_items() if i.name_std == name and i.amount.value]
            out.append({"code": f"gone_item:{name}", "title": f"평소 있던 ‘{name}’이(가) 이번 달엔 없어요",
                        "detail": f"지난달 {', '.join(who[:3])}{' 외' if len(who) > 3 else ''} · 합계 {AS.won(sp[name])}원 → 이번 달 없음."})
    dn, dp = _std_sum_ded(cur), _std_sum_ded(prev)
    for name in sorted(set(dn) - set(dp)) if not unmapped else []:
        who = [r.employee.name for r in cur for i in r.deduction_items() if i.name_std == name and i.amount.value]
        out.append({"code": f"ded:{name}", "title": f"새 공제 항목 ‘{name}’",
                    "detail": f"지난달엔 없던 공제예요 · {', '.join(who[:3])}{' 외' if len(who) > 3 else ''} · 합계 {AS.won(dn[name])}원."})
    net = lambda rs: sum((r.net.value for r in rs if r.net and r.net.value is not None), Decimal(0))
    n1, n0 = net(cur), net(prev)
    pct = mst.profile.get("alert_pct", ALERT_PCT_DEFAULT)
    if n0 and abs(n1 - n0) * 100 / n0 >= pct:
        diffs = sorted(((sn.get(k, 0) - sp.get(k, 0), k) for k in set(sn) | set(sp)), key=lambda x: -abs(x[0]))
        where = [f"{k} {'+' if d > 0 else ''}{AS.won(d)}원" for d, k in diffs[:2] if d]
        out.append({"code": "net", "title": f"실지급 합계가 지난달보다 {'+' if n1 > n0 else '−'}{abs(n1 - n0) * 100 / n0:.0f}%",
                    "detail": f"{AS.won(n0)}원 → {AS.won(n1)}원 (기준 {pct}%)" + (" · 바뀐 곳: " + ", ".join(where) if where else "")})
    d1 = sorted({r.pay_date for r in cur if r.pay_date})
    d0 = sorted({r.pay_date for r in prev if r.pay_date})
    if d1 and d0 and d1[0][8:10] != d0[0][8:10]:
        out.append({"code": "paydate", "title": "지급일이 바뀌었어요", "detail": f"지난달 {d0[0][8:10]}일 → 이번 달 {d1[0][8:10]}일."})
    return out


def refresh_alerts(mst, wp, p, ping=True):
    """메일·파일이 들어올 때 다시 본다. 이미 확인한 것은 확인한 채로 둔다. 새로 생기면 담당자에게 알림톡(모의)."""
    old = mst.data.setdefault("alerts", {}).get(p, {})
    items = detect_alerts(mst, wp, p)
    keep = {x["code"]: x for x in old.get("items", [])}
    for x in items:
        x["state"] = keep.get(x["code"], {}).get("state", "new")
        if keep.get(x["code"], {}).get("merged"):
            x["merged"] = keep[x["code"]]["merged"]
    mst.data["alerts"][p] = {"items": items, "at": AS._now()}
    fresh = [x for x in items if x["state"] == "new" and x["code"] not in keep]
    if fresh and ping:
        mst.data.setdefault("hr_pings", []).append({"at": AS._now(), "period": p,
                                                    "text": f"[자버 급여] {month_label(p)} 급여대장에 평소와 다른 점 {len(fresh)}가지가 있어요. 앱에서 확인해 주세요."})
        mst.say(f"{month_label(p)} 급여대장에서 평소와 다른 점 {len(fresh)}가지를 찾았어요: "
                + " / ".join(x["title"] for x in fresh) + ". 사장님 휴대폰으로 알림톡을 보냈어요 (모의). 확인 전에는 보내지 않아요.", kind="alert")
    return items


def _realert_if_reread(mst):
    """엔진이 파일을 다시 읽었으면(앱 재시작·엔진 수정) '평소와 다른 점'을 새 결과로 다시 본다.
    옛 읽기로 만든 경고(예: 못 읽은 사번)가 남지 않게. 확인한 것은 확인한 채로, 알림톡(모의)은 다시 안 보냄."""
    stamp = R.STATE.get("processed_at")
    wp = mst.profile.get("company")
    if not wp or not stamp or mst.data.get("alerts_read_at") == stamp or mst.stage != "ready":
        return
    for p in list(mst.data.get("alerts", {})):
        refresh_alerts(mst, wp, p, ping=False)
    sigs = mst.data.setdefault("read_sig", {})
    for p in sorted({m["period"] for m in mst.data.get("mails", []) if m.get("company") == wp and m.get("period")}):
        if p in mst.data.get("sent", {}) or sigs.get(p) == _read_sig(company_recs(wp, p)):
            continue                     # 이미 보낸 달은 수정본 흐름으로만, 결과가 같으면 조용히
        mst.say(f"{month_label(p)} 급여대장을 다시 읽었더니 결과가 바뀌었어요 (읽는 방식이 나아졌어요). 다시 볼게요.")
        review_period(mst, wp, p, fresh_mail=False)
    mst.data["alerts_read_at"] = stamp
    mst.save()


def _read_sig(recs):
    """한 달 읽기 결과의 지문: 누가·확정/보류·실지급. 엔진이 다시 읽어 이게 바뀌면 그달을 다시 본다."""
    return sorted([r.record_id, r.status.value, str(r.net.value) if r.net and r.net.value is not None else ""] for _, r in recs)


def open_alerts(mst, p):
    return [x for x in mst.data.get("alerts", {}).get(p, {}).get("items", []) if x["state"] != "ok"]


# ───────────────────────── 세무사·노무사 연락처 (문제가 생기면 바로 전화·메일)

CONTACT_ROLES = ("세무사", "노무사", "회계사", "기타")


def contacts(mst):
    return mst.profile.setdefault("contacts", [])


ROLE_COLORS = {"세무사": ("#2F5BEA", "#E7EEFF"), "노무사": ("#0E9F5B", "#E1F7EA")}   # 글자색, 바탕색
OTHER_COLOR = ("#6B6B6B", "#EFEFEF")


def offices(mst):
    """이 회사의 사무소 목록 (연락처 + 급여대장 보내는 곳). 역할마다 색을 정해 화면 어디서나 같은 색으로 보여 준다."""
    P = mst.profile
    out, seen = [], set()
    rows = list(contacts(mst))
    sender = P.get("office") or P.get("office_name")
    if sender and not any((c.get("office") or "").strip() == sender for c in rows):
        rows.insert(0, {"role": "세무사", "office": sender, "email": P.get("office_addr", ""), "source": "급여대장 보내는 곳"})
    for c in rows:
        name = (c.get("office") or c.get("person") or "").strip()
        if not name or name in seen:
            continue
        seen.add(name)
        fg, bg = ROLE_COLORS.get(c.get("role"), OTHER_COLOR)
        out.append({"name": name, "role": c.get("role") or "사무소", "fg": fg, "bg": bg, "email": c.get("email") or "",
                    "phone": c.get("phone") or "", "sender": name == sender})
    return out


def office_of(mst, name):
    """이름(메일 보낸 곳·물어본 곳)으로 사무소 찾기. '(시연용)' 같은 꼬리는 무시."""
    name = (name or "").strip()
    for o in offices(mst):
        if name and (name == o["name"] or name.startswith(o["name"]) or o["name"].startswith(name.split(" (")[0])):
            return o
    return None


def _period_office(mst, period):
    """그 달 급여대장을 보낸 사무소. 없으면 급여대장 보내는 곳."""
    frm = next((x["from"] for x in reversed(mst.data["mails"]) if x.get("period") == period), "")
    return office_of(mst, frm) or next((o for o in offices(mst) if o["sender"]), None)


def tag_offices(mst, cards, waits):
    """할 일·답변 대기 카드에 사무소 꼬리표(이름·역할·색)를 붙인다."""
    for c in cards:
        if c["type"] == "dispute":
            c["office"] = office_of(mst, c["d"].get("office")) or _period_office(mst, c["d"]["period"])
        else:
            per = c.get("period") or next((x for x in [_msg_period(c["m"])] if x), None)
            c["office"] = _period_office(mst, per) if per else next((o for o in offices(mst) if o["sender"]), None)
    for w in waits:
        w["office"] = office_of(mst, w.get("to")) or _period_office(mst, w["period"])


def _msg_period(m):
    import re
    hit = re.search(r"(\d{4}-\d{2})", json.dumps(m.get("chips") or [], ensure_ascii=False) + (m.get("link") or {}).get("href", ""))
    return hit.group(1) if hit else None


def tel(num):
    """tel: 링크용 숫자만. '(시연용)' 같은 글은 뺀다."""
    return "".join(ch for ch in (num or "") if ch.isdigit())


def callable_contacts(mst):
    return [c for c in contacts(mst) if len(tel(c.get("phone"))) >= 8]


def save_contacts(mst, rows):
    keep = [r for r in rows if (r.get("office") or r.get("person") or r.get("phone") or r.get("email"))]
    for r in keep:
        r["role"] = r.get("role") if r.get("role") in CONTACT_ROLES else "기타"
        r["at"] = AS._now()
    mst.profile["contacts"] = keep
    R.STORE.log({"event": "연락처 저장", "by": "담당자", "workplace": mst.profile.get("company"),
                 "reason": " / ".join(f"{r['role']} {r.get('office') or r.get('person')}" for r in keep) or "비움"})
    if keep:
        mst.say("연락처를 저장했어요: " + " · ".join(f"{r['role']} {r.get('office') or r.get('person')}"
                                              + (f" {r['phone']}" if r.get("phone") else "") for r in keep)
                + ". 문제가 생기면 할 일 카드에서 바로 전화하거나 메일을 쓸 수 있어요.")


def ask_contacts(mst):
    """초기 설정: 급여대장 보내는 곳(세무사)과 노무사 연락처. 메일 서명에서 찾은 것만 보여 주고, 없으면 직접 넣기."""
    P = mst.profile
    mst.set_stage("contacts")
    f = mst.data.get("contact_found") or {}
    demo = P.get("mail") in ("시연 메일함", UPLOAD_WAY, INBOX_WAY) and not real()
    found = []
    if f.get("phones"):
        found.append(f"· {P.get('office_name') or P.get('office')}"
                     + (f" {f['person']} {f.get('title') or ''}".rstrip() if f.get("person") else "")
                     + " — " + ", ".join(f"{x['kind']} {x['num']}" for x in f["phones"]))
    text = ("문제가 생기면 바로 연락할 수 있게 세무사·노무사 연락처를 저장해 둘게요.\n"
            + (f"{P.get('office_name')} 메일 서명에서 찾았어요 (원문 그대로):\n" + "\n".join(found)
               + "\n이대로 저장할까요? 노무사 연락처는 ‘직접 넣기’에서 더할 수 있어요." if found else
               "급여대장을 보내 주는 세무사·노무사 이름과 전화번호를 넣어 주세요." if not demo and P.get("mail") in (UPLOAD_WAY, INBOX_WAY) else
               "메일 서명에서 전화번호를 찾지 못했어요. 직접 넣어 주세요." if not demo else
               "급여대장을 보내 주는 세무사·노무사 이름과 전화번호를 넣어 주세요. 시연이면 시연용 번호로 채워도 돼요."
               if P.get("mail") in (UPLOAD_WAY, INBOX_WAY) else
               "시연 메일함이라 서명이 없어요. 시연용 번호로 채울까요?"))
    chips = []
    if found:
        chips.append(chip("이대로 저장", "contacts_save", dark=True))
    elif demo:
        chips.append(chip("시연용 연락처로 채우기", "contacts_demo", dark=True))
    chips.append(chip("나중에 할게요", "contacts_later"))
    mst.say(text, chips, link={"href": url_for("mobile.contacts_page", setup=1), "label": "연락처 직접 넣기·고치기"})


def inbox_address():
    """회사 전용 받는 주소. 추측하기 어렵게 무작위 8자 (스팸·남의 회사로 잘못 보내기 방지)."""
    return f"pay-{secrets.token_hex(4)}@{INBOX_DOMAIN}"


def inbox_notice(mst):
    """세무사·노무사에게 보낼 안내문 — 사장님이 복사하거나 문자·메일 앱에서 직접 보낸다 (앱이 대신 보내지 않음)."""
    P = mst.profile
    co = P.get("company") or "저희 회사"
    return (f"안녕하세요, {co}입니다.\n앞으로 급여대장을 메일로 보내 주실 때 참조(CC)에 아래 주소도 넣어 주세요.\n"
            f"{P.get('inbox_addr')}\n직원 임금명세서를 보내는 앱이 받는 주소예요. 받는 사람은 지금처럼 두시면 됩니다. 감사합니다.")


@bp.route("/m/inbox")
def inbox_page():
    R._ensure()
    mst = M()
    P = mst.profile
    if not P.get("inbox_addr"):
        return redirect(url_for("mobile.home"))
    text = inbox_notice(mst)
    to = next((c.get("email") for c in contacts(mst) if c.get("email")), "")
    phone = next((tel(c.get("phone")) for c in contacts(mst) if len(tel(c.get("phone"))) >= 8), "")
    return render_template("mobile_inbox.html", title="급여대장 받는 주소", addr=P["inbox_addr"], text=text,
                           mailto=f"mailto:{to}?subject={quote('급여대장 받는 주소 안내')}&body={quote(text)}",
                           sms=f"sms:{phone}?&body={quote(text)}", setup=request.args.get("setup") == "1", m=mst.data)


def _upload_found(mst, wp, period, name):
    """초기 설정 '직접 올리기': 올린 파일에서 회사를 찾으면 연락처 단계로, 못 찾으면 다시 올리게 한다."""
    P = mst.profile
    if not wp:
        if mst.data["mails"] and mst.data["mails"][-1].get("file") == name:
            mst.data["mails"].pop()
        mst.say(f"‘{name}’에서 직원을 찾지 못했어요. 다른 파일(엑셀 원본이 가장 잘 읽혀요)을 올려 주세요.",
                [chip("시연 파일로 해 보기", "upload_demo"), chip("메일 연결로 바꿀래요", "way_mail")], kind="upload")
        return
    P["company"] = wp
    n = len({(r.employee.name, r.employee.birth or r.employee.emp_no or "") for _, r in company_recs(wp, period)})
    mst.say(f"‘{name}’을(를) 읽었어요: {wp} · {month_label(period)}분 · 직원 {n}명.")
    ask_contacts(mst)


def _after_contacts(mst):
    if mst.stage == "contacts":
        _ask_roster(mst)


def _ask_roster(mst):
    wp = mst.profile["company"]
    mst.set_stage("roster")
    ppl = sorted({(r.employee.name, r.employee.birth or "", r.employee.emp_no or "") for _, r in company_recs(wp, None)})
    cnt = {}
    for n, _, _ in ppl:
        cnt[n] = cnt.get(n, 0) + 1
    names = [(f"{n}({b[2:4]}년생)" if b else f"{n}({e})" if e else n) if cnt[n] > 1 else n for n, b, e in ppl]
    mst.say(f"직원 {len(ppl)}명을 찾았어요: {' · '.join(names)}.\n알림톡 받을 휴대폰 번호가 필요해요.\n"
            "직원 명단 파일(엑셀·csv)을 올리면 이름·생년월일로 맞춰 번호를 한 번에 넣어요. 노트북은 창에 끌어다 놓아도 돼요."
            + (" (알림톡은 아직 실제로 보내지 않고, 보낼 화면까지만 만들어요)" if real() else ""),
            ([] if real() else [chip("시연용 번호로 채우기", "roster_fill")]) + [chip("번호는 나중에 넣을게요", "roster_fill", blank=True)],
            kind="roster", link={"href": url_for("mobile.roster_page"), "label": "한 명씩 직접 넣기"})


ROSTER_DIR = "roster_files"        # 명단 파일은 급여대장 폴더(uploads)와 따로 둔다 — 급여대장으로 읽지 않게


def roster_from_file(mst, path, fname):
    """직원 명단 파일 → 급여대장 직원에게 번호 잇기. 번호는 명단 칸에서만, 동명이인은 생년월일·사번이 맞을 때만."""
    P = mst.profile
    wp = P.get("company")
    rows, how = RF.read(path)
    if not rows:
        mst.say(f"‘{fname}’에서 직원 명단을 읽지 못했어요. {how}", kind="roster" if mst.stage == "roster" else "",
                link={"href": url_for("mobile.roster_page"), "label": "한 명씩 직접 넣기"})
        return 0
    people = sorted({(r.employee.name, r.employee.birth or "", r.employee.emp_no or "") for _, r in company_recs(wp, None)})
    hit, w = RF.match(people, rows)
    old = {(x["name"], x.get("birth") or ""): x for x in P.get("roster", [])}
    new = []
    for n, b, e in people:
        who = b or e                            # 생년월일이 없으면 사번으로 가른다 (동명이인)
        x = hit.get((n, who))
        if x:
            new.append({"name": n, "birth": who, "phone": x["phone"], "src": f"명단 파일 {x['src']}"})
        else:
            o = old.pop((n, who), None)
            new.append(o or {"name": n, "birth": who, "phone": ""})
        old.pop((n, who), None)
    new += list(old.values())                 # 급여대장엔 없지만 전에 직접 넣어 둔 사람은 그대로 둔다
    P["roster"] = new
    R.STORE.log({"event": "직원 명단 파일로 번호 넣기", "by": "담당자", "workplace": wp,
                 "reason": f"{fname}: {len(hit)}명 / 급여대장 {len(people)}명"})
    lines = [f"‘{fname}’ {how}", f"급여대장 직원 {len(people)}명 중 {len(hit)}명 번호를 넣었어요."]
    if w["ambiguous"]:
        lines.append("· 같은 이름이 여럿이라 생년월일(또는 사번)이 맞아야 넣어요 — 못 넣음: " + ", ".join(w["ambiguous"]))
    if w["diff_birth"]:
        lines.append("· 이름은 같지만 생년월일이 달라 다른 사람으로 봤어요: " + ", ".join(w["diff_birth"]))
    if w["bad_phone"]:
        lines.append("· 휴대폰 번호 꼴이 아니라 넣지 않았어요: " + ", ".join(w["bad_phone"]))
    if w["no_phone"]:
        lines.append("· 명단에 없어요: " + ", ".join(w["no_phone"]))
    if w["extra"]:
        lines.append(f"· 명단에만 있고 급여대장엔 없는 사람 {len(w['extra'])}명은 넣지 않았어요 (퇴사·다른 회사일 수 있어요): "
                     + ", ".join(w["extra"][:8]) + (" 외" if len(w["extra"]) > 8 else ""))
    missing = [x["name"] for x in new if not x.get("phone") and any(x["name"] == n for n, _, _ in people)]
    if missing:
        lines.append(f"번호가 빈 직원 {len(missing)}명은 ‘한 명씩 직접 넣기’에서 채우거나 고칠 수 있어요.")
    chips = [chip("이대로 좋아요", "roster_fill", dark=True, keep=True)] if mst.stage == "roster" else []
    mst.say("\n".join(lines), chips, kind="roster" if mst.stage == "roster" else "",
            link={"href": url_for("mobile.roster_page"), "label": "번호 확인 · 직접 고치기"})
    return len(hit)


def _save_roster_files(mst, files):
    """올린 명단 파일을 저장하고 읽는다 (여러 개면 차례로 — 뒤 파일이 앞 파일 번호를 덮음)."""
    d = os.path.join(R.OUT, ROSTER_DIR)
    os.makedirs(d, exist_ok=True)
    if not files:
        mst.say("올린 파일이 없어요.", kind="roster" if mst.stage == "roster" else "")
    for f in files:
        name = R._safe_name(f.filename)
        if not name.lower().endswith(R.SUPPORTED):
            mst.say(f"‘{name}’은(는) 읽을 수 없는 형식이에요. 엑셀·csv가 가장 잘 읽혀요.", kind="roster" if mst.stage == "roster" else "")
            continue
        p = os.path.join(d, name)
        f.save(p)
        mst.me(f"(직원 명단 올림) {name}")
        roster_from_file(mst, p, name)


@bp.post("/m/roster/upload")
def roster_upload():
    R._ensure()
    mst = M()
    mst.data["flash"] = len(mst.data["messages"])
    _save_roster_files(mst, [f for f in request.files.getlist("file") if f and f.filename])
    if request.form.get("from") == "page":
        last = mst.data["messages"][-1]
        mst.data["roster_note"] = last["text"] if last["who"] == "bot" else ""
        mst.save()
        return redirect(url_for("mobile.roster_page"))
    mst.save()
    return redirect(url_for("mobile.home") + "#end")


@bp.route("/m/contacts", methods=["GET", "POST"])
def contacts_page():
    """세무사·노무사 연락처: 위에는 바로 전화·메일 버튼, 아래는 고치기. 초기 설정 중이면 저장 후 다음 단계로."""
    R._ensure()
    mst = M()
    err = None
    if request.method == "POST":
        f = request.form
        rows = [{"role": r, "office": o.strip(), "person": n.strip(), "phone": ph.strip(), "email": e.strip(), "source": "직접 입력"}
                for r, o, n, ph, e in zip(f.getlist("role"), f.getlist("office"), f.getlist("person"), f.getlist("phone"), f.getlist("email"))]
        bad = [r for r in rows if r["phone"] and not 8 <= len(tel(r["phone"])) <= 12]
        bad_mail = [r for r in rows if r["email"] and "@" not in r["email"]]
        if bad or bad_mail:
            err = "전화번호(숫자 8~12자리)나 메일 주소 형식을 확인해 주세요."
        else:
            mst.data["flash"] = len(mst.data["messages"])
            save_contacts(mst, rows)
            _after_contacts(mst)
            mst.save()
            return redirect(url_for("mobile.home") + ("#end" if mst.stage != "ready" else ""))
        cur = rows
    else:
        cur = [dict(c) for c in contacts(mst)]
        if not cur:                                  # 처음: 메일 서명에서 찾은 것으로 미리 채움 (원문에 있는 값만)
            fnd = mst.data.get("contact_found") or {}
            cur = [{"role": fnd.get("title") or "세무사", "office": mst.profile.get("office_name") or mst.profile.get("office") or "",
                    "person": fnd.get("person") or "", "phone": (fnd.get("phones") or [{}])[0].get("num", ""),
                    "email": mst.profile.get("office_addr", "")}]
        if not any(c["role"] == "노무사" for c in cur):
            cur.append({"role": "노무사", "office": "", "person": "", "phone": "", "email": ""})
    return render_template("mobile_contacts.html", title="세무사·노무사 연락처", rows=cur, roles=CONTACT_ROLES, err=err,
                           saved=callable_contacts(mst) + [c for c in contacts(mst) if c not in callable_contacts(mst) and c.get("email")],
                           tel=tel, setup=mst.stage == "contacts", why=request.args.get("why") or "", rc=ROLE_COLORS, oc=OTHER_COLOR)


def month_events(mst, p):
    ev = [(x["at"], f"{x['from']}에서 급여대장 도착 · {x['file']}") for x in mst.data["mails"] if x["period"] == p]
    wp = mst.profile.get("company")
    rules = sorted({d.split(":", 1)[1].strip() for _, r in company_recs(wp, p) for d in r.delegated})
    if rules and ev:
        ev.append((ev[0][0], "정해 둔 규칙으로 처리: " + " / ".join(rules)))
    if p in mst.data["sent"]:
        ev.append((mst.data["sent"][p]["at"], f"알림톡 {mst.data['sent'][p]['n']}명 발송 (모의)"))
    for d in mst.data["disputes"]:
        if d["period"] == p:
            for h in d["history"]:
                ev.append((h["at"], f"이의제기 #{d['no']} {d['name']} · {h['what']}"))
    return sorted(ev)


def blocks(mst):
    wp = mst.profile.get("company")
    if not wp or wp not in R._companies():
        return []
    out = []
    for i, p in enumerate(sorted(R._companies()[wp]["periods"], reverse=True)):
        recs = company_recs(wp, p)
        s = R._summary(recs)
        sent = mst.data["sent"].get(p)
        disp = sum(1 for d in mst.data["disputes"] if d["period"] == p and d["status"] != "정정 완료")
        state = (f"발송 완료 · {sent['n']}명" if sent else ("발송 예약" if p in mst.data.get("reserved", {}) else "보낼 준비" if p in mst.data["scheduled"] else
                 (f"확인 {len(s['hold'])}" if s["hold"] else "확인 중")))
        if disp:
            state += f" · 이의 {disp}"
        out.append({"period": p, "year": p[:4], "label": month_label(p), "amount": AS.won(s["net"]) + "원",
                    "state": state, "color": COLORS[i % 5] if sent else "#fff", "dashed": not sent})
    return out


# ───────────────────────── 화면

@bp.route("/m")
def home():
    R._ensure()
    mst = M()
    if not mst.data["messages"]:
        mst.say("안녕하세요! 자버 급여 비서예요. 세무사·노무사에게 받은 급여대장으로 직원 명세서를 알림톡까지 보내 드려요.\n초기 설정을 시작할까요?",
                [chip("네, 시작할게요", "start", dark=True)])
        mst.save()
    if mst.data.get("reserved") and fire_reservations(mst) is not None:   # 사람이 예약한 시각이 지났으면 그때 보냄
        mst.save()
    auto_check(mst, OPEN_GAP_MIN, "앱 열 때")                # 실제 메일 연결: 마지막 확인이 10분 넘었으면 새 메일 확인
    _realert_if_reread(mst)
    demo_left = len(demo_files()) - mst.data["demo_next"]
    view = "chat" if mst.stage != "ready" or request.args.get("v") == "chat" else "home"
    bl = blocks(mst)
    focus = request.args.get("p")
    if focus not in {b["period"] for b in bl}:
        focus = None
    note = notices(mst) if view == "home" else []
    tour = None
    if view == "home" and mst.stage == "ready":
        tour = "intro" if mst.data.get("tour") == "intro" else ("tour" if request.args.get("tour") == "1" else None)
    if tour == "intro":                     # '설정 끝' 화면에서 이미 말했으니 위 알림에서는 뺀다
        note = [n for n in note if not n["text"].startswith("설정 끝!")]
    if mst.data.get("flash") is not None and view == "home":
        mst.data["flash"] = None
        mst.save()
    tds, wts = todos(mst), waiting(mst)
    tag_offices(mst, tds, wts)
    offs = offices(mst)
    pick = request.args.get("o") or ""
    for o in offs:
        o["n"] = sum(1 for c in tds + wts if (c.get("office") or {}).get("name") == o["name"])
    if pick:
        tds = [c for c in tds if (c.get("office") or {}).get("name") == pick]
        wts = [w for w in wts if (w.get("office") or {}).get("name") == pick]
    return render_template("mobile.html", m=mst.data, stage=mst.stage, view=view, help=AS.HELP, offs=offs, opick=pick,
                           recent=[x for x in mst.data["messages"] if x["who"] == "bot" and x.get("at")][-6:][::-1],
                           hero=hero(mst, focus) if view == "home" else None, todos=tds, waits=wts, notes=note,
                           past=[b for b in bl if b["period"] != (focus or (bl[0]["period"] if bl else None))], blocks=bl, demo_left=demo_left, demo_next=_demo_label(mst.data["demo_next"]),
                           back=request.args.get("back") or "", tour=tour, calls=callable_contacts(mst), tel=tel)


@bp.post("/m/tour/done")
def tour_done():
    """기능 소개를 끝까지 봤거나 건너뜀 → 다음부터 저절로 안 뜸 (메뉴에서 다시 보기 가능)."""
    R._ensure()
    mst = M()
    if mst.data.get("tour") != "done":
        mst.data["tour"] = "done"
        mst.save()
    return ("", 204)


def _back(default="home"):
    """누른 화면으로 돌아간다: 대화 기록에서 눌렀으면 대화 기록, 아니면 홈."""
    v = request.form.get("back") or default
    if v == "chat":
        return redirect(url_for("mobile.home", v="chat") + "#end")
    if v.startswith("/m/"):
        return redirect(v)
    return redirect(url_for("mobile.home"))


def _demo_label(i):
    fs = demo_files()
    if i >= len(fs):
        return None
    name = os.path.basename(fs[i])
    parts = name.split("_")
    lab = parts[2][:7] if len(parts) > 2 else name
    return lab + (" 수정본" if "수정본" in name else "월분")


@bp.route("/m/mail/connect", methods=["GET", "POST"])
def mail_connect():
    """메일 로그인 정보 넣기 — 비밀번호는 여기서 사장님이 직접. 저장은 윈도우 자격 증명 관리자에만."""
    R._ensure()
    mst = M()
    prov = request.values.get("provider") or "네이버 메일"
    if prov not in MC.PROVIDERS:
        prov = "다른 메일"
    err, addr, host = None, (request.form.get("addr") or "").strip(), (request.form.get("host") or "").strip()
    if request.method == "POST":
        pw = request.form.get("pw") or ""
        if prov == "네이버 메일" and addr and "@" not in addr:
            addr += "@naver.com"                    # 네이버는 아이디만 넣어도 됨
        if "@" not in addr or not pw:
            err = "아이디(메일 주소)와 비밀번호를 넣어 주세요."
        else:
            try:
                mails = MC.fetch(prov, addr, pw, host, days=120, limit=80)
            except MC.MailError as e:
                err = str(e)
            else:
                MC.save_secret(addr, pw)
                mst.profile.update({"mail": prov, "mail_addr": addr, "mail_host": host, "mail_auth": "imap"})
                mst.data["flash"] = len(mst.data["messages"])
                mst.me(f"{prov} 로그인 정보를 넣었어요 ({addr})")
                _connected(mst, prov, mails)
                return redirect(url_for("mobile.home", **({"v": "chat"} if mst.stage == "ready" else {})) + "#end")
    return render_template("mobile_mailconnect.html", title="메일 연결", provider=prov, how=MC.PROVIDERS[prov]["how"],
                           need_host=(prov == "다른 메일"), err=err, addr=addr, host=host,
                           nogoogle=bool(request.args.get("nogoogle")))


def _connected(mst, prov, mails):
    """연결 직후: 급여대장을 보내는 곳 후보를 찾아 묻는다."""
    cands = MC.find_offices(mails)
    mst.data["mail_cands"] = [{"addr": c["addr"], "name": c["name"], "n": c["n"], "subject": c["last"].subject,
                               "at": c["last"].date[:10], "contact": MC.find_contact(c["last"].body)} for c in cands[:3]]
    if cands:
        if mst.stage != "ready":
            mst.set_stage("office")
        lst = "\n".join(f"· {c['name']} <{c['addr']}> — 급여 메일 {c['n']}통, 최근 “{c['subject'][:40]}” ({c['at']})"
                         for c in mst.data["mail_cands"])
        mst.say(f"{prov}에 연결했어요 (읽기만 해요). 최근 4개월 메일 {len(mails)}통을 살펴보니 급여대장을 보내는 곳이 있어요:\n{lst}\n"
                "어느 곳이 ‘급여 계산 담당’인가요?",
                [chip(f"{c['name']}이에요", "office_pick", dark=(i == 0), i=i) for i, c in enumerate(mst.data["mail_cands"])]
                + [chip("여기 없어요", "office_none")])
    else:
        mst.say(f"{prov}에 연결했어요 (읽기만 해요). 그런데 최근 4개월 메일 {len(mails)}통에서 급여대장으로 보이는 첨부를 못 찾았어요.",
                [chip("시연 메일함으로 대신 해 보기", "connect_demo", provider="시연 메일함"), chip("파일을 직접 올릴게요", "way_upload")])
    mst.save()


@bp.get("/m/mail/google")
def mail_google():
    """'Google로 계속하기' → 구글 허용 화면으로. 구글 앱 정보가 없으면 앱 비밀번호 화면으로 안내."""
    R._ensure()
    if not GC.enabled():
        return redirect(url_for("mobile.mail_connect", provider="Gmail", nogoogle=1))
    mst = M()
    st = secrets.token_urlsafe(24)
    mst.data["oauth_state"] = st
    mst.save()
    return redirect(GC.auth_url(st, GC.redirect_uri(request.host.rsplit(":", 1)[-1] if ":" in request.host else None)))


@bp.get(GC.CALLBACK_PATH)
def mail_google_cb():
    """구글이 돌려보내는 곳. state를 맞춰 보고(위조 요청 방지) 토큰을 받는다."""
    R._ensure()
    mst = M()
    want = mst.data.pop("oauth_state", None)
    mst.data["flash"] = len(mst.data["messages"])
    if request.args.get("error"):
        mst.say("구글 연결을 취소했어요. 다시 하려면 ‘Google로 계속하기’를 눌러 주세요.",
                link={"href": url_for("mobile.mail_google"), "label": "Google로 계속하기"})
    elif not want or request.args.get("state") != want:
        mst.say("구글 연결 요청이 맞지 않아요 (오래됐거나 다른 창에서 온 요청). 다시 ‘Google로 계속하기’를 눌러 주세요.",
                link={"href": url_for("mobile.mail_google"), "label": "Google로 계속하기"})
    else:
        try:
            addr = GC.connect(request.args.get("code", ""), GC.redirect_uri(request.host.rsplit(":", 1)[-1] if ":" in request.host else None))
            mst.profile.update({"mail": "Gmail", "mail_addr": addr, "mail_host": "", "mail_auth": "google"})
            mst.me(f"Google 계정으로 연결했어요 ({addr})")
            mails = GC.fetch(addr, days=120, limit=80)
        except MC.MailError as e:
            mst.say(str(e), link={"href": url_for("mobile.mail_google"), "label": "Google로 계속하기"})
        else:
            _connected(mst, "Gmail", mails)
    mst.save()
    return redirect(url_for("mobile.home", **({"v": "chat"} if mst.stage == "ready" else {})) + "#end")


@bp.post("/m/act")
def act():
    R._ensure()
    mst = M()
    a = request.form.get("action")
    args = json.loads(request.form.get("args") or "{}")
    label = request.form.get("label")
    mid = request.form.get("mid")
    msg = next((x for x in mst.data["messages"] if x["id"] == mid), None)
    if msg and msg.get("kind") != "dispute":      # 이의제기는 여러 단계라 버튼을 계속 쓴다
        mst.use(mid)
    if label:
        mst.me(label)
    mst.data["flash"] = len(mst.data["messages"])
    handle(mst, a, args)
    mst.save()
    if mst.stage != "ready":
        return redirect(url_for("mobile.home") + "#end")
    goto = mst.data.pop("goto", None)
    if goto:
        mst.save()
        return redirect(goto)
    return _back()


@bp.post("/m/say")
def say():
    R._ensure()
    mst = M()
    text = (request.form.get("text") or "").strip()
    if not text:
        return redirect(url_for("mobile.home") + "#end")
    voice = request.form.get("voice") == "1"
    mst.me(("(음성) " if voice else "") + text)
    mst.data["flash"] = len(mst.data["messages"])
    if mst.stage != "ready":
        mst.say("초기 설정을 먼저 마칠게요. 위 버튼을 눌러 주세요.")
        mst.save()
        return redirect(url_for("mobile.home") + "#end")
    it = AS.intent(text)
    it["text"] = text
    _intent(mst, it)
    mst.save()
    goto = mst.data.pop("goto", None)
    if goto:                     # '보내줘' → 발송 대상 확인 화면 (말로는 바로 보내지 않음)
        mst.save()
        return redirect(goto)
    if it["do"] == "month" and request.form.get("back") != "chat":     # 'n월 얼마?' → 그 달 화면으로
        p = _period_for_month(mst, it["month"])
        if p:
            return redirect(url_for("mobile.month", period=p))
    return _back()


# ───────────────────────── 월 상세 · 직접 올리기 · 세무사 메일 초안

@bp.route("/m/month/<period>")
def month(period):
    R._ensure()
    mst = M()
    wp = mst.profile.get("company")
    recs = company_recs(wp, period)
    if not recs:
        return redirect(url_for("mobile.home"))
    s = R._summary(recs)
    rows = []
    for _, r in sorted(recs, key=lambda x: x[1].employee.name):
        tok = mst.token_for(r.record_id)
        rows.append({"r": r, "net": AS.won(r.net.value) if r.net and r.net.value is not None else "—",
                     "href": url_for("mobile.employee", token=tok) if tok else f"/review/{r.record_id}",
                     "disp": sum(1 for d in mst.data["disputes"] if d["rid"] == r.record_id and d["status"] != "정정 완료")})
    b = next((x for x in blocks(mst) if x["period"] == period), None)
    return render_template("mobile_month.html", m=mst.data, period=period, label=month_label(period), s=s, rows=rows,
                           b=b, events=month_events(mst, period), amount=AS.won(s["net"]) + "원", wp=wp)


@bp.route("/m/archive")
def archive():
    """보관함: 연도별로 달 폴더가 겹쳐 쌓이고, 누르면 그 달만 펼쳐진다. 이름·달로 찾기. 연말정산은 따로."""
    R._ensure()
    mst = M()
    wp = mst.profile.get("company")
    ps = sorted(R._companies().get(wp, {}).get("periods", []), reverse=True) if wp else []
    years, yearend = {}, []
    for p in ps:
        recs = [r for _, r in company_recs(wp, p)]
        s = R._summary(company_recs(wp, p))
        files = [x for x in mst.data["mails"] if x["period"] == p]
        sent = mst.data["sent"].get(p)
        f = {"period": p, "label": month_label(p), "amount": AS.won(s["net"]) + "원", "n": len(s["ok"]) + len(s["hold"]),
             "sent": sent, "files": files, "disp": [d for d in mst.data["disputes"] if d["period"] == p],
             "alerts": mst.data.get("alerts", {}).get(p, {}).get("items", []),
             "state": "보냄 " + str(sent["n"]) + "명" if sent else ("예약" if p in mst.data.get("reserved", {}) else "보낼 준비" if p in mst.data["scheduled"] else "확인 중")}
        years.setdefault(p[:4], []).append(f)
        if is_yearend(recs, [x["file"] for x in files]):
            yearend.append(f)
    q = (request.args.get("q") or "").strip()
    hits = []
    if q:
        import re as _re
        mm = _re.search(r"(\d{1,2})\s*월", q)
        name = _re.sub(r"\d{1,2}\s*월|명세서|보낸|찾아줘|찾기", "", q).strip()
        for p in ps:
            if mm and p[5:7] != f"{int(mm.group(1)):02d}":
                continue
            for _, r in company_recs(wp, p):
                if name and name not in r.employee.name:
                    continue
                tok = mst.token_for(r.record_id)
                hits.append({"r": r, "p": p, "label": month_label(p), "net": AS.won(r.net.value) if r.net and r.net.value is not None else "—",
                             "href": url_for("mobile.employee", token=tok) if tok else f"/review/{r.record_id}", "sent": bool(tok)})
    return render_template("mobile_archive.html", m=mst.data, years=sorted(years.items(), reverse=True), yearend=yearend,
                           q=q, hits=hits, wp=wp)


@bp.post("/m/upload")
def upload():
    """메뉴 → 급여대장 직접 올리기 (메일로 안 온 파일). 읽은 뒤 메일 도착과 똑같이 처리한다."""
    R._ensure()
    mst = M()
    mst.data["flash"] = len(mst.data["messages"])
    files = [f for f in request.files.getlist("file") if f and f.filename]
    if mst.stage == "roster":                 # 초기 설정의 직원 번호 단계에서 올린(끌어다 놓은) 파일은 직원 명단으로 읽는다
        _save_roster_files(mst, files)
        mst.save()
        return redirect(url_for("mobile.home") + "#end")
    if mst.stage in SETUP_DROP:               # 초기 설정 중 파일을 올림(끌어다 놓기 포함) → '직접 올리기'로 보고 회사를 찾는다
        if mst.stage != "upload":
            mst.profile["mail"] = UPLOAD_WAY
            mst.set_stage("upload")
        got, bad = [], []
        for f in files:
            name = R._safe_name(f.filename)
            if not name.lower().endswith(R.SUPPORTED):
                bad.append(name)
                continue
            os.makedirs(R.UPLOADS, exist_ok=True)
            f.save(os.path.join(R.UPLOADS, name))
            mst.me(f"(파일 올림) {name}")
            wp, period, _ = _after_saved(mst, name, UPLOAD_SENDER)
            got.append((wp, period, name))
        if bad:
            mst.say(f"{', '.join('‘' + b + '’' for b in bad)}은(는) 읽을 수 없는 형식이에요. 엑셀·csv·pdf·한글·워드·사진(스캔)만 돼요.",
                    kind="upload" if not got else "")
        if not files:
            mst.say("올린 파일이 없어요.", kind="upload")
        elif got:
            hit = [g for g in got if g[0]]
            for wp, period, name in got:
                if not wp and hit:
                    mst.say(f"‘{name}’에서는 직원을 찾지 못했어요. 나머지 파일로 이어갈게요.")
            wp, period, name = max(hit, key=lambda g: g[1]) if hit else got[-1]
            _upload_found(mst, wp, period, name)
        mst.save()
        return redirect(url_for("mobile.home") + "#end")
    if mst.stage != "ready":
        mst.say("초기 설정을 먼저 마친 뒤에 파일을 올려 주세요.")
    elif not files:
        mst.say("올린 파일이 없어요.")
    for f in files if mst.stage == "ready" else []:
        name = R._safe_name(f.filename)
        if not name.lower().endswith(R.SUPPORTED):
            mst.say(f"‘{name}’은(는) 읽을 수 없는 형식이에요. 엑셀·csv·pdf·한글·워드·사진(스캔)만 돼요.")
            continue
        os.makedirs(R.UPLOADS, exist_ok=True)
        f.save(os.path.join(R.UPLOADS, name))
        wp, period, _ = _after_saved(mst, name, "직접 올림")
        why = misplaced(mst, wp, period)
        if why:
            _drop_mail(mst, name)
            mst.data.pop("last_rev", None)
            mst.say(f"‘{name}’: {why}. PC 화면에서 원본과 나란히 확인해 주세요 — 회사·귀속월을 짐작해서 넣지 않아요.",
                    link={"href": url_for("home_root", pick=1), "label": "PC 화면에서 보기"})
        else:
            rev = mst.data.pop("last_rev", None)
            mst.say(f"[직접 올림] {name} — {month_label(period)}분 급여대장{' 수정본' if rev else ''}을 읽었어요.")
            if rev:
                revision_card(mst, rev)
            review_period(mst, wp, period)
    mst.save()
    return redirect(url_for("mobile.home"))


def _item_line(i):
    src = i.amount.source
    where = " ".join(x for x in [src.sheet, src.cell or (f"{src.page}쪽" if src.page else None)] if x)
    return f"{i.name_std or i.name_raw} {AS.won(i.amount.value)}원", where


def _prev_same_person(rec, wp, period):
    """지난달 같은 사람: 이름과 생년월일(또는 사번)이 모두 같을 때만 — 이름만 같으면 묶지 않는다."""
    ps = R._companies().get(wp, {}).get("periods", [])
    before = [p for p in ps if p < period]
    if not before:
        return None, "지난달 자료 없음"
    e = rec.employee
    for _, r in company_recs(wp, before[-1]):
        o = r.employee
        if o.name == e.name and ((e.birth and o.birth == e.birth) or (e.emp_no and o.emp_no == e.emp_no)):
            return r, ""
    return None, "지난달 같은 사람을 확인하지 못함 (생년월일·사번 없음 또는 다름)"


def draft_mail(mst, d):
    """이의제기 → 세무사에게 보낼 메일 초안. 금액은 원본 칸에서 읽은 값만 쓰고 (지어내지 않음), 출처 칸을 함께 적는다."""
    _, rec = R.STATE["index"][d["rid"]]
    wp, period = rec.workplace, R._pkey(rec)
    office = d.get("office") or mst.profile.get("office") or "세무사"
    o = OF.match(R.STORE, wp, {"name": office}) if office else None
    to = (o or {}).get("contact", "") if o and "@" in (o or {}).get("contact", "") else ""
    prev, prev_why = _prev_same_person(rec, wp, period)
    pays = [i for i in rec.pay_items() if i.amount.value]
    deds = [i for i in rec.deduction_items() if i.amount.value]
    pool = {"tax": deds, "pay": pays, "hours": pays, "other": pays + deds}.get(d["code"], pays + deds)
    said = [i for i in pays + deds if any(k and k in d["text"] for k in {i.name_std, i.name_raw})]
    focus = said + [i for i in pool if i not in said]
    lines = []
    for i in focus[:8]:
        now, where = _item_line(i)
        before = ""
        if prev:
            pi = next((x for x in prev.items if (x.name_std or x.name_raw) == (i.name_std or i.name_raw) and x.amount.value is not None), None)
            before = f" (지난달 {AS.won(pi.amount.value)}원)" if pi else " (지난달 이 항목 없음)"
        mark = " ← 직원이 말한 항목" if i in said else ""
        lines.append(f" - {now}{before}{mark}" + (f"  [원본 {where}]" if where else ""))
    if prev and d["code"] in ("pay", "tax", "other"):   # 지난달엔 있었는데 이번 달 원본에 없는(0·빈칸) 항목 — 금액은 지난달 원본 값
        have = {(i.name_std or i.name_raw) for i in pays + deds}
        kinds = {"pay": ("지급",), "tax": ("공제",)}.get(d["code"], ("지급", "공제"))
        for x in prev.items:
            nm = x.name_std or x.name_raw
            if x.amount.value and nm not in have and x.kind.value in kinds:
                hit = " ← 직원이 말한 항목" if any(k and k in d["text"] for k in {x.name_std, x.name_raw}) else ""
                lines.append(f" - {nm} 이번 달 없음 (지난달 {AS.won(x.amount.value)}원){hit}")
    if d["code"] == "hours":
        for k, a in rec.attendance.items():
            if a.value is not None:
                lines.append(f" - {k} {a.value}" + (f" (원본 {a.source.cell})" if a.source and a.source.cell else ""))
        for i in pays:
            if i.calc_basis:
                lines.append(f" - 계산방법 · {i.name_std or i.name_raw}: {i.calc_basis}")
    tot = (f"지급 계 {AS.won(rec.gross.value) if rec.gross else '—'}원 · 공제 계 {AS.won(rec.deduction_total.value) if rec.deduction_total else '—'}원 · "
           f"실지급 {AS.won(rec.net.value) if rec.net else '—'}원")
    ask = {"tax": "위 세금·4대보험 금액이 맞는지 확인 부탁드립니다.",
           "pay": "위 지급 금액이 맞는지, 빠진 수당이 없는지 확인 부탁드립니다.",
           "hours": "직원이 말한 근무시간·근무일이 급여 계산에 반영됐는지 확인 부탁드립니다. 회사 쪽 근무 기록은 따로 확인해 보내 드리겠습니다.",
           }.get(d["code"], "위 내용을 확인 부탁드립니다.")
    y, mth = period[:4], int(period[5:7]) if len(period) >= 7 else period
    subject = f"[{wp}] {y}년 {mth}월 급여 — 직원 이의제기 확인 요청 ({d['name']}, #{d['no']})"
    body = "\n".join([
        f"{office} 담당자님께,", "",
        f"{wp} 급여 담당자입니다. {mth}월분 임금명세서를 받은 직원이 아래 내용을 문의해, 확인 부탁드리려고 연락드립니다.", "",
        f"■ 직원: {d['name']}" + (f" ({rec.employee.birth})" if rec.employee.birth else ""),
        f"■ 귀속월: {y}년 {mth}월" + (f" · 지급일 {rec.pay_date}" if rec.pay_date else ""),
        f"■ 문의 유형: {d['label']}",
        (f"■ 직원이 적은 내용: “{d['text']}”" if d["text"] and d["text"] != d["label"] else "■ 직원이 적은 내용: (유형만 고르고 내용은 적지 않음 — 직원에게 따로 물어보겠습니다)"), "",
        "■ 보내 주신 급여대장 기준 금액" + ("" if prev else f" ({prev_why})"),
        *lines,
        f" - {tot}", "",
        f"■ 요청: {ask} 정정이 필요하면 정정된 급여대장을 보내 주시면 직원에게 다시 안내하겠습니다.", "",
        f"(원본 파일: {rec.file})",
        "감사합니다.",
        f"{wp} 급여 담당 드림",
    ])
    return {"to": to, "office": office, "subject": subject, "body": body}


@bp.route("/m/dispute/<int:no>/mail", methods=["GET", "POST"])
def dispute_mail(no):
    R._ensure()
    mst = M()
    d = mst.dispute(no) or abort(404)
    if request.method == "POST":           # 담당자가 메일 앱에서 직접 보낸 뒤 '보냈어요'를 누름 → 기록만
        _, rec = R.STATE["index"][d["rid"]]
        R.STORE.record_inquiry(rec.file, rec.workplace, "이메일", 1, "모바일 비서",
                               (request.form.get("subject") or "")[:200] + "\n" + (request.form.get("body") or "")[:3000],
                               kind="이의제기", to=d.get("office") or "")
        d["to_office"] = True
        d["mailed"] = AS._now()
        if d["status"] == "접수":
            d["status"] = "확인 중"
        d["history"].append({"at": AS._now(), "what": f"{d.get('office') or '세무사'}에 메일 (담당자가 직접 보냄)"})
        mst.data["flash"] = len(mst.data["messages"])
        mst.say(f"#{d['no']} 세무사 메일을 보낸 것으로 기록했어요. 답이 오면 ‘정정 완료 · 다시 알림’을 눌러 주세요.")
        mst.save()
        return redirect(url_for("mobile.home"))
    return render_template("mobile_mail.html", mail=draft_mail(mst, d), back=url_for("mobile.home"),
                           title=f"세무사 메일 초안 · 이의제기 #{d['no']}", head="세무사 메일 초안", sub=f"#{d['no']} {d['name']}",
                           note=f"이의제기 내용과 이 직원 {month_label(d['period'])} 명세서 금액을 넣어 써 뒀어요. 금액은 보내 주신 급여대장 원본 칸에서 그대로 가져왔어요. "
                                "고칠 곳이 있으면 고친 뒤 메일 앱에서 직접 보내 주세요 — 자동으로 보내지 않아요.",
                           foot=f"‘보냈어요’를 누르면 이의제기 #{d['no']} 기록과 사무소 요청 기록에 남아요. 실제 발송은 사장님 메일 앱에서만 해요.")


# ───────────────────────── 원본 한 줄 · 작성처 문의 초안 · 수정본 비교 · 발송 대상 확인

def _rec(rid):
    hit = R.STATE["index"].get(rid)
    if not hit:
        abort(404)
    return hit


@bp.route("/m/row/<rid>")
def row(rid):
    """폰에서 원본 전체 대신 그 행 하나(+ 위아래 한 줄)와 열 제목만."""
    R._ensure()
    key, rec = _rec(rid)
    return render_template("mobile_row.html", rec=rec, sl=row_slice(rec, key), month=month_label(R._pkey(rec)),
                           back=request.args.get("back") or url_for("mobile.home"), title=f"원본 한 줄 · {rec.employee.name}")


ALL = "_all"


def _alert(mst, period, code):
    if code == ALL:                 # 요약 카드의 '메일 보내기': 이 달의 아직 안 본 점 전부를 한 통으로
        items = [x for x in mst.data.get("alerts", {}).get(period, {}).get("items", []) if x["state"] == "new" and not _merged_live(mst, x)]
        if not items:
            return None
        return {"code": ALL, "all": items, "title": f"평소와 다른 점 {len(items)}가지", "rid": items[0].get("rid") if len(items) == 1 else None,
                "kind": items[0].get("kind") if len(items) == 1 else None, "detail": ""}
    return next((x for x in mst.data.get("alerts", {}).get(period, {}).get("items", []) if x["code"] == code), None)


def ask_mail(mst, period, al):
    """평소와 다른 점 → 급여대장 작성처(급여 계산 담당)에게 묻는 메일 초안. 금액은 원본 칸 값만."""
    wp = mst.profile.get("company")
    files = R._co_files(wp, period)
    res = R.STATE["results"][files[0]] if files else None
    to, _ = OF.recipient(R.STORE, wp, res.origin) if res else (None, None)
    office = (to or {}).get("name") or mst.profile.get("office") or "급여 계산 담당"
    addr = (to or {}).get("contact", "") if "@" in ((to or {}).get("contact") or "") else ""
    if not addr:                    # 저장해 둔 세무사 연락처의 메일 주소
        addr = next((c["email"] for c in contacts(mst) if c.get("email") and c.get("role") == "세무사"), "")
    y, mth = period[:4], int(period[5:7])
    lines = []
    rec = R.STATE["index"][al["rid"]][1] if al.get("rid") in R.STATE["index"] else None
    if al.get("kind") == "noid" and rec:
        ask = (f"{mth}월 급여대장의 ‘{rec.employee.name}’ 행이 명세서 발급 대상인지 확인 부탁드립니다. "
               "대상이라면 사번(또는 생년월일)이 포함된 수정본을 부탁드립니다.")
    elif al.get("kind") == "unread":
        ask = (f"보내 주신 파일({(al.get('all') or [al])[0]['code'].split(':', 1)[1]})을 급여대장으로 열지 못했습니다. "
               "급여대장 수정본이라면 엑셀(xlsx) 파일로 다시 보내 주실 수 있을까요?")
    elif al.get("all"):
        ask = (f"{mth}월 급여대장에서 평소와 다른 점이 있어 맞는지 확인 부탁드립니다.\n"
               + "\n".join(f"■ {x['title']} — {x['detail']}" for x in al["all"]))
    else:
        ask = f"{mth}월 급여대장에서 아래 내용이 지난달과 달라 맞는지 확인 부탁드립니다.\n■ {al['title']} — {al['detail']}"
    if rec:
        sl = row_slice(rec)
        lines.append(f"■ 위치: {rec.file}" + (f" · {sl['row']}행" if sl else ""))
        for i in rec.items:
            if i.amount.value:
                now, where = _item_line(i)
                lines.append(f" - {now}" + (f"  [원본 {where}]" if where else ""))
    body = "\n".join([f"{office} 담당자님께,", "", f"{wp} 급여 담당자입니다.", ask, "", *lines,
                      *([""] if lines else []), "수정이 필요하면 수정본을 보내 주시면 이어서 처리하겠습니다.", "감사합니다.", f"{wp} 급여 담당 드림"])
    return {"to": addr, "office": office, "subject": f"[{wp}] {y}년 {mth}월 급여대장 확인 요청 — {al['title'][:30]}", "body": body,
            "file": res.records[0].file if res and res.records else ""}


@bp.route("/m/ask/<period>/<path:code>", methods=["GET", "POST"])
def ask(period, code):
    R._ensure()
    mst = M()
    al = _alert(mst, period, code) or abort(404)
    mail = ask_mail(mst, period, al)
    if request.method == "POST":           # 담당자가 메일 앱에서 직접 보낸 뒤 → 기록만, 카드는 '작성처 답변 대기'로
        wp = mst.profile.get("company")
        R.STORE.record_inquiry(mail["file"], wp, "이메일", 1, "모바일 비서",
                               (request.form.get("subject") or "")[:200] + "\n" + (request.form.get("body") or "")[:3000],
                               kind="특이점", to=mail["office"])
        R.STORE.log({"event": "특이점 문의", "by": "담당자", "workplace": wp, "period": period, "reason": al["title"]})
        to_office = (request.form.get("office") or "").strip() or mail["office"]
        for x in al.get("all") or [al]:
            x.update(state="asked", asked_at=AS._now(), to=to_office)
        mst.data["flash"] = len(mst.data["messages"])
        mst.say(f"‘{al['title']}’ 문의를 {to_office}에 보낸 것으로 기록했어요. 수정본이나 답이 오면 이어서 볼게요.")
        mst.save()
        return redirect(url_for("mobile.home"))
    return render_template("mobile_mail.html", mail=mail, back=url_for("mobile.home"), title="급여대장 작성처에 물어보기", offs=offices(mst),
                           head="작성처에 물어보기", sub=month_label(period),
                           note="받는 곳은 이 회사 급여대장을 보내는 급여 계산 담당이에요. 금액은 원본 칸에서 그대로 가져왔어요. "
                                "고친 뒤 메일 앱에서 직접 보내 주세요 — 자동으로 보내지 않아요.",
                           foot="‘보냈어요’를 누르면 이 카드는 ‘작성처 답변 대기’로 옮겨 가요. 같은 내용을 수정본에서 또 묻지 않아요.")


@bp.route("/m/annual/<rid>", methods=["GET", "POST"])
def annual(rid):
    """남은 연차를 돈으로 준 경우: 미사용 일수와 1일 통상임금을 사람이 넣고, 곱이 원본 금액과 맞을 때만 계산방법으로 적는다."""
    R._ensure()
    mst = M()
    key, rec = _rec(rid)
    it = _annual_item(rec) or abort(404)
    period = R._pkey(rec)
    err = None
    if request.method == "POST":
        try:
            days = Decimal((request.form.get("days") or "").replace(",", "").strip())
            daily = Decimal((request.form.get("daily") or "").replace(",", "").strip())
        except Exception:
            days = daily = None
        if not days or not daily or days <= 0 or daily <= 0:
            err = "미사용 일수와 1일 통상임금을 숫자로 넣어 주세요."
        elif days * daily != it.amount.value:
            err = (f"{AS.won(daily)}원 × {days}일 = {AS.won(days * daily)}원이라 급여대장 금액 {AS.won(it.amount.value)}원과 달라요. "
                   "숫자를 다시 보거나 작성처에 물어봐 주세요.")
        else:
            text = f"1일 통상임금 {AS.won(daily)}원 × 미사용 연차 {days}일 = {AS.won(it.amount.value)}원"
            _internal(f"/review/{rid}/act", {"op": "set_calc_basis", "item": f"지급:{it.name_raw}", "text": text,
                                              "reason": request.form.get("reason") or "모바일 비서: 담당자가 미사용 일수 입력"})
            _close_merged(mst, period, rid)
            for m in mst.data["messages"]:
                if (m.get("link") or {}).get("href") == f"/m/annual/{rid}":
                    m["used"] = True
            R.load_all()
            mst.data["flash"] = len(mst.data["messages"])
            mst.say(f"{rec.employee.name} 님 명세서에 계산방법을 적었어요: {text}.")
            review_period(mst, rec.workplace, period, fresh_mail=False)
            mst.save()
            return redirect(url_for("mobile.home"))
    return render_template("mobile_annual.html", rec=rec, it=it, amount=AS.won(it.amount.value), why=ANNUAL_WHY, err=err,
                           src=it.amount.source.short() if hasattr(it.amount.source, "short") else "", month=month_label(period),
                           form=request.form)


@bp.route("/m/diff/<period>")
def diff(period):
    R._ensure()
    mst = M()
    revs = mst.data.get("revisions", {}).get(period) or abort(404)
    rev = revs[-1]

    def sl(rid, labs):
        rec = R.STATE["index"][rid][1]
        marks = [a.source for lab in labs for a in _label_amounts(rec, lab)]
        return row_slice(rec, marks=marks)
    rows, drows = {}, {}
    for kind, src in (("d", rev.get("disputed", [])), ("u", rev["unasked"])):
        for rid in dict.fromkeys(c["rid"] for c in src):
            if rid in R.STATE["index"] and rid not in drows and rid not in rows:
                (drows if kind == "d" else rows)[rid] = sl(rid, {c["label"] for c in rev["changed"] if c["rid"] == rid})
    people = rev.get("people") or {}
    return render_template("mobile_diff.html", rev=rev, rows=rows, drows=drows, people=people, month=month_label(period),
                           title=f"{month_label(period)} 수정본 비교",
                           won=lambda v: AS.won(Decimal(v)) if v not in (None, "") else "없음")


def _label_amounts(rec, lab):
    """_vals()의 비교 이름(lab)에 해당하는 금액 칸들 — 표시용 테두리 위치."""
    out = []
    for i in rec.items:
        if i.amount.value is None:
            continue
        base = i.name_std or "".join((i.name_raw or "").split())
        if lab in (base, f"{base}({i.name_raw})"):
            out.append(i.amount)
    for name, a in (("지급 계", rec.gross), ("공제 계", rec.deduction_total), ("실지급액", rec.net)):
        if lab == name and a is not None and a.value is not None:
            out.append(a)
    return [a for a in out if a.source is not None]


@bp.route("/m/confirm/<period>", methods=["GET", "POST"])
def confirm(period):
    """발송 대상 확인 — 마지막 발송은 사람이 누른다. 수정본이 이미 보낸 달에 오면 바뀐 직원만 정정본."""
    R._ensure()
    mst = M()
    wp = mst.profile.get("company")
    recs = [r for _, r in company_recs(wp, period)]
    corr = mst.data.get("corrections", {}).get(period)
    s = R._summary(company_recs(wp, period))
    can = all(r.status == Status.CONFIRMED for r in recs) and not R._locked_files(R._co_files(wp, period)) and not open_alerts(mst, period)
    already = period in mst.data["sent"] and not corr
    if corr:
        can = not R._locked_files(R._co_files(wp, period))
    elif already:
        can = False
    if request.method == "POST" and not can:
        return redirect(url_for("mobile.confirm", period=period))
    if request.method == "POST":
        if request.form.get("do") == "reserve" and not corr:
            when = _next_9am(mst, (s["dates"] or [None])[0])
            mst.data.setdefault("reserved", {})[period] = {"wp": wp, "when": when, "at": AS._now(), "by": "담당자",
                                                          "shas": {_vkey(period, r.employee): r.file_sha for r in recs}}
            R.STORE.log({"event": "발송 예약", "by": "담당자", "workplace": wp, "period": period, "reason": f"{when} 알림톡 (모의)"})
            mst.say(f"{month_label(period)} 명세서 {len(recs)}명을 {_when_label(when)}에 보내도록 예약했어요 (모의). "
                    "그 전에 수정본이 오거나 확인할 게 생기면 보내지 않고 먼저 알려 드릴게요.")
            mst.data["flash"] = len(mst.data["messages"]) - 1
            mst.save()
            return redirect(url_for("mobile.home"))
        if corr:
            n = mock_send(mst, wp, period, kind="정정 안내", only=set(corr))
            mst.say(f"{month_label(period)} 정정본 {n}명을 보냈어요 (모의). 바뀌지 않은 직원에게는 다시 보내지 않았어요.")
        else:
            mst.data.get("reserved", {}).pop(period, None)
            n = mock_send(mst, wp, period)
            dup = mst.data["sent"].get(period, {}).get("dup", 0)
            mst.say(f"보냈어요 ✓ {month_label(period)} 명세서 {n}명 · 카카오 알림톡 (모의)." + (f" 같은 판을 이미 받은 {dup}명은 건너뛰었어요." if dup else ""),
                    link={"href": url_for("mobile.employee_list", period=period), "label": "직원이 받은 알림톡 보기"})
        mst.data["flash"] = len(mst.data["messages"]) - 1
        mst.save()
        return redirect(url_for("mobile.home"))
    roster = {(x["name"], x.get("birth") or "") for x in mst.profile.get("roster", [])}
    sv = mst.data.get("sent_versions", {})
    rev = (mst.data.get("revisions", {}).get(period) or [None])[-1]
    people = []
    for r in recs:
        vk = _vkey(period, r.employee)
        if corr and vk not in corr:
            continue
        ch = [c for c in (rev or {}).get("changed", []) if c["key"] == "|".join(_pkey_person(r.employee))] if corr else []
        people.append({"r": r, "net": AS.won(r.net.value) if r.net and r.net.value is not None else "—",
                       "phone": (r.employee.name, _who(r.employee)) in roster, "ok": r.status == Status.CONFIRMED,
                       "sent": sv.get(vk), "changed": ch})
    rules = sorted({d.split(":", 1)[1].strip() for r in recs for d in r.delegated})
    files = sorted({r.file for r in recs})
    return render_template("mobile_confirm.html", people=people, rules=rules, month=month_label(period), period=period, corr=corr,
                           total=AS.won(s["net"]), pay=(s["dates"] or ["—"])[0], can=can, files=files, title="발송 대상 확인", already=already,
                           won=lambda v: AS.won(Decimal(v)) + "원" if v not in (None, "") else "없음",
                           reserved=mst.data.get("reserved", {}).get(period), when_label=_when_label,
                           when=_when_label(_next_9am(mst, (s["dates"] or [None])[0])))


def _period_for_month(mst, month):
    wp = mst.profile.get("company")
    ps = R._companies().get(wp, {}).get("periods", []) if wp else []
    if month:
        hit = [p for p in ps if p[5:7] == f"{month:02d}"]
        return hit[-1] if hit else None
    return ps[-1] if ps else None


def _sendable(wp, p):
    """멈춘 달이라도 전원 확정·잠금 없음이면 말로 보낼 수 있다."""
    recs = company_recs(wp, p)
    return bool(recs) and not any(r.status == Status.REVIEW for _, r in recs) and not R._locked_files(R._co_files(wp, p))


def _intent(mst, it):
    wp = mst.profile.get("company")
    if it["do"] == "send":
        p = _period_for_month(mst, it["month"]) if it["month"] else next(iter(sorted(mst.data["scheduled"], reverse=True)), None)
        if p and p not in mst.data["sent"] and (p in mst.data["scheduled"] or _sendable(wp, p)):
            handle(mst, "send", {"wp": wp, "period": p})
        elif p and p in mst.data["sent"]:
            mst.say(f"{month_label(p)} 명세서는 이미 보냈어요 ({mst.data['sent'][p]['at'][:16].replace('T', ' ')}).")
        else:
            mst.say("지금 보낼 수 있는 명세서가 없어요. 확인할 게 남았거나 아직 급여대장이 안 왔어요.")
    elif it["do"] == "stop":
        p = next(iter(sorted(mst.data.get("reserved", {}), reverse=True)), None)
        handle(mst, "stop", {"wp": wp, "period": p}) if p else mst.say("예약된 발송이 없어요. 사장님이 누르기 전에는 나가지 않아요.")
    elif it["do"] == "month":
        p = _period_for_month(mst, it["month"])
        handle(mst, "show_month", {"period": p}) if p else mst.say(f"{it['month']}월 급여대장은 아직 없어요.")
    elif it["do"] == "disputes":
        open_ = [d for d in mst.data["disputes"] if d["status"] != "정정 완료"]
        if not open_:
            mst.say("처리 중인 이의제기가 없어요.")
        for d in open_:
            _dispute_msg(mst, d, again=True)
    elif it["do"] == "status":
        last = mst.data["mails"][-1] if mst.data["mails"] else None
        mst.say(f"마지막으로 받은 급여대장: {last['from']} · {month_label(last['period'])}분 ({last['at'][:10]})." if last else "아직 받은 급여대장이 없어요.")
    elif any(k in it.get("text", "") for k in SETTING_WORDS):
        mst.say("설정을 바꾸려면 여기서 하나씩 고칠 수 있어요 — 받는 방법, 사무소·연락처, 직원 번호, 보내는 시각.",
                link={"href": url_for("mobile.settings"), "label": "설정 · 고치기"})
    else:
        mst.say("아직 그 말은 이해하지 못했어요. 설정을 바꾸려면 메뉴 → ‘설정 · 고치기’예요. " + AS.HELP)


def handle(mst, a, g):
    P = mst.profile
    if a == "start":               # 먼저 받는 방법: 메일 연결(자동) 또는 파일 직접 올리기
        mst.set_stage("way")
        if real():
            mst.say("세무사·노무사에게 급여대장을 어떻게 받으세요?\n"
                    "· 내 메일 연결: Gmail은 구글 로그인 한 번(메일 보기 권한만), 네이버 등은 IMAP 설정 후 아이디·비밀번호.\n"
                    "· 직접 올리기: 받은 파일을 그때그때 올려요 (노트북은 창에 끌어다 놓아도 돼요).",
                    [chip("내 메일 연결하기", "way_mail", dark=True), chip("파일을 직접 올릴게요", "way_upload")])
            return
        mst.say("세무사·노무사에게 급여대장을 어떻게 받으세요?\n"
                "· 전용 주소 (추천): 이 회사만의 받는 주소를 드려요. 세무사님이 참조(CC)에 넣기만 하면 제가 알아서 읽어요 — 메일 비밀번호·2단계 인증 필요 없음.\n"
                "· 내 메일 연결: Gmail은 구글 로그인 한 번, 네이버 등은 메일 설정이 필요해요.\n"
                "· 직접 올리기: 받은 파일을 그때그때 올려요.",
                [chip("전용 주소로 받기 (추천)", "way_inbox", dark=True), chip("내 메일 연결하기", "way_mail"),
                 chip("파일을 직접 올릴게요", "way_upload")])
    elif a == "way_inbox":
        P["mail"] = INBOX_WAY
        P.setdefault("inbox_addr", inbox_address())
        mst.set_stage("inbox")
        mst.say(f"이 회사 전용 ‘급여대장 받는 주소’를 만들었어요:\n{P['inbox_addr']}\n"
                "세무사·노무사님께 ‘급여대장 보내실 때 이 주소도 참조(CC)에 넣어 주세요’라고 한 번만 알려 주세요.\n"
                "사장님 메일 비밀번호나 2단계 인증은 필요 없어요. 이 주소로 온 급여대장만 제가 읽어요.",
                [chip("첫 메일 도착 (시연)", "inbox_demo", dark=True), chip("파일을 직접 올릴게요", "way_upload")],
                link={"href": url_for("mobile.inbox_page", setup=1), "label": "세무사님께 보낼 안내문 (복사·문자·메일)"})
    elif a == "inbox_demo":        # 시연: 세무사가 전용 주소를 참조로 넣어 첫 급여대장을 보냄 (가상)
        fs = demo_files()
        if not fs:
            mst.say("시연 메일함(data/demo)이 비어 있어요.")
            return
        wp, period, _ = ingest(mst, fs[0], DEMO_SENDER)
        mst.data["demo_next"] = 1
        P["company"] = wp
        mst.set_stage("office")
        mst.say(f"[전용 주소] {P['inbox_addr']}로 첫 메일이 왔어요 (시연용 가상 메일):\n"
                f"· {OFFICE_NAME} → {wp} {month_label(period)}분 급여대장\n"
                "이곳을 ‘급여 계산 담당’으로 둘까요? 앞으로 이곳에서 온 메일만 읽을게요.",
                [chip("맞아요", "office_ok", dark=True), chip("다른 곳도 있어요", "office_more")])
    elif a == "way_upload":
        P["mail"] = UPLOAD_WAY
        mst.set_stage("upload")
        mst.say("좋아요. 이번 달(또는 가장 최근) 급여대장 파일을 올려 주세요. 엑셀·csv·pdf·한글·워드·사진(스캔) 모두 돼요.\n"
                "읽은 파일로 회사·직원을 찾아 다음 설정을 이어갈게요.",
                [chip("시연 파일로 해 보기", "upload_demo"), chip("메일 연결로 바꿀래요", "way_mail")], kind="upload")
    elif a == "upload_demo":
        fs = demo_files()
        if not fs:
            mst.say("시연 파일(data/demo)이 비어 있어요.")
            return
        wp, period, _ = ingest(mst, fs[0], UPLOAD_SENDER)
        mst.data["demo_next"] = 1
        _upload_found(mst, wp, period, os.path.basename(fs[0]))
    elif a == "way_mail":
        P.pop("mail", None)
        mst.set_stage("mail")
        mst.say("급여대장이 오는 메일을 연결할게요. 어떤 메일을 쓰세요?",
                [chip("네이버 메일", "connect", provider="네이버 메일", dark=True), chip("Gmail", "connect", provider="Gmail"),
                 chip("다른 메일", "connect", provider="다른 메일"), chip("시연 메일함으로 해 보기", "connect_demo", provider="시연 메일함")])
    elif a == "connect":           # 실제 메일 (IMAP + 앱 비밀번호) — 비밀번호는 채팅이 아니라 입력 화면에서 사장님이 직접
        prov = g.get("provider") or "네이버 메일"
        demo = [chip("시연 메일함으로 대신 해 보기", "connect_demo", provider="시연 메일함")]
        if prov == "Gmail" and GC.enabled():     # 구글 로그인 한 번: 비밀번호를 우리 앱에 넣지 않음
            mst.say("Gmail은 구글 계정으로 바로 연결해요. 구글 화면에서 ‘허용’만 누르면 돼요.\n"
                    "받는 권한은 ‘메일 보기’뿐이에요 — 읽음 표시·삭제·보내기는 못 해요.",
                    demo, link={"href": url_for("mobile.mail_google"), "label": "Google로 계속하기"})
        elif prov == "네이버 메일":
            demo = [chip("전용 주소로 받기 (더 쉬워요)", "way_inbox", dark=True)] + demo
            mst.say("네이버 메일을 직접 연결하려면 PC 웹에서 IMAP 사용 설정과 2단계 인증·애플리케이션 비밀번호가 필요할 수 있어요 — 휴대폰으로는 번거로워요.\n"
                    "더 쉬운 방법: ‘전용 주소로 받기’ — 세무사님이 참조(CC)에 주소 하나만 넣으면 돼요.\n"
                    "그래도 직접 연결하려면: 네이버 메일 → 환경설정 → POP3/IMAP 설정 → IMAP ‘사용함’.\n"
                    "그다음 아래 화면에 네이버 아이디·비밀번호를 넣으면 돼요 (채팅에는 쓰지 마세요). 받은편지함을 읽기만 해요.",
                    demo, link={"href": url_for("mobile.mail_connect", provider=prov), "label": "네이버 로그인"})
        else:
            how = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(MC.PROVIDERS.get(prov, MC.PROVIDERS["다른 메일"])["how"]))
            mst.say(f"{prov}을(를) 연결할게요. 먼저 메일 설정에서 한 번만 해 주세요:\n{how}\n"
                    "비밀번호는 채팅에 쓰지 말고 아래 ‘로그인 정보 넣기’ 화면에 넣어 주세요. 받은편지함을 읽기만 해요 "
                    "(읽음 표시·삭제 안 함).",
                    demo, link={"href": url_for("mobile.mail_connect", provider=prov), "label": "로그인 정보 넣기"})
    elif a == "connect_demo":
        P["mail"] = g.get("provider") or "시연 메일함"
        fs = demo_files()
        if not fs:
            mst.say("시연 메일함(data/demo)이 비어 있어요.")
            return
        wp, period, _ = ingest(mst, fs[0], DEMO_SENDER)
        mst.data["demo_next"] = 1
        P["company"] = wp
        mst.set_stage("office")
        mst.say(f"{P['mail']}을(를) 연결했어요 (시연용 가상 메일함).\n"
                f"지난 메일을 살펴보니 급여대장을 보내는 곳이 있어요:\n· {OFFICE_NAME} → {wp} {month_label(period)}분 급여대장\n"
                "이곳을 ‘급여 계산 담당’으로 둘까요?",
                [chip("맞아요", "office_ok", dark=True), chip("다른 곳도 있어요", "office_more")])
    elif a == "office_more":
        mst.say("다른 사무소는 설정에서 더 넣을 수 있어요 (시안). 우선 이곳으로 진행할게요.", [chip("좋아요", "office_ok", dark=True)])
    elif a == "office_ok":
        wp = P["company"]
        oname = P.get("office_name") or OFFICE_NAME
        if not OF.match(R.STORE, wp, {"name": oname}):
            OF.add_office(R.STORE, wp, oname, "세무사", ["급여 계산", "원천세 신고", "4대보험 신고"], P.get("office_addr", ""), "담당자",
                          "모바일 비서 초기 설정 (메일 보낸 사람)")
        P["office"] = oname
        ask_contacts(mst)
    elif a == "contacts_save":     # 메일 서명에서 찾은 그대로 저장
        f = mst.data.get("contact_found") or {}
        save_contacts(mst, [{"role": f.get("title") or "세무사", "office": P.get("office_name") or P.get("office") or "",
                             "person": f.get("person") or "", "phone": f["phones"][0]["num"] if f.get("phones") else "",
                             "email": P.get("office_addr", ""), "source": "메일 서명에서 찾음"}])
        _after_contacts(mst)
    elif a == "contacts_demo":
        save_contacts(mst, [{"role": "세무사", "office": P.get("office") or OFFICE_NAME, "person": "담당 세무사",
                             "phone": _cfg("JOBER_DEMO_OFFICE_PHONE", "02-0000-0000 (시연용)"), "email": P.get("office_addr", ""), "source": "시연용"},
                            {"role": "노무사", "office": "노무사 사무소 (시연용)", "person": "담당 노무사",
                             "phone": "010-0000-0000 (시연용)", "email": "", "source": "시연용"}])
        _after_contacts(mst)
    elif a == "contacts_later":
        mst.say("나중에 메뉴의 ‘세무사·노무사 연락처’에서 넣을 수 있어요.")
        _after_contacts(mst)
    elif a == "roster_fill":
        wp = P["company"]
        names = sorted({(r.employee.name, _who(r.employee)) for _, r in company_recs(wp, None)})
        if g.get("keep"):                        # 직원 번호 화면에서 직접 넣음
            names = [(x["name"], x.get("birth") or "") for x in P.get("roster", [])]
        elif g.get("blank") or real():           # 실사용: 가짜 번호를 만들지 않음 — 이름만 두고 번호는 비움
            had = {(x["name"], x.get("birth") or ""): x.get("phone", "") for x in P.get("roster", [])}
            P["roster"] = [{"name": n, "birth": b, "phone": had.get((n, b), "")} for n, b in names]
        else:
            P["roster"] = [{"name": n, "birth": b, "phone": f"010-0000-{i + 1:04d} (시연용)"} for i, (n, b) in enumerate(names)]
        mst.set_stage("rules")
        nph = sum(1 for x in P.get("roster", []) if x.get("phone"))
        mst.say(f"{len(names)}명 {f'중 {nph}명 번호를 저장했어요' + (' (빈 번호는 메뉴 → 설정 · 고치기 → 직원 번호)' if nph < len(names) else '') if g.get('keep') else '명단을 만들었어요 (번호는 메뉴 → 설정 · 고치기 → 직원 번호)' if g.get('blank') or real() else '연락처를 넣었어요'}.\n마지막으로 보내는 규칙이에요:\n· 전원 확인되면 ‘발송 대상 확인’을 알려 드림 — 마지막 발송은 사장님이 눌러요\n"
                f"· 하나라도 이상하면 보내지 않고 먼저 여쭤봄\n· 직원 이의제기는 사장님(담당자)에게만 와요. 세무사에게 물을 땐 제가 메일 초안을 써 드려요",
                [chip("좋아요", "rules_ok", dark=True)])
    elif a == "rules_ok":
        mst.set_stage("ready")
        mst.data["tour"] = "intro"                 # 홈 카드로 넘어가며 '설정 끝' 화면 → 기능 소개(화살표 안내)
        mst.data["goto"] = url_for("mobile.home")
        mst.say("설정 끝! 이제 메일만 오면 제가 알아서 읽을게요. 달마다 위에 블록이 쌓여요.\n"
                "바꿀 게 생기면 메뉴 → ‘설정 · 고치기’에서 하나씩 고칠 수 있어요. 처음부터 다시 할 필요 없어요.\n" + AS.HELP)
        m0 = mst.data["mails"][0] if mst.data["mails"] else None
        if m0:
            mst.say(f"아까 올린 {month_label(m0['period'])}분 급여대장부터 볼게요." if m0["from"] == UPLOAD_SENDER
                    else f"[메일] 아까 찾은 {m0['from']}의 {month_label(m0['period'])}분 급여대장부터 볼게요.")
            review_period(mst, m0["company"], m0["period"])
            if m0.get("note"):
                mail_note(mst, m0)
    elif a == "office_pick":       # 실제 메일함에서 찾은 후보 중 하나
        c = (mst.data.get("mail_cands") or [])[int(g.get("i", 0))]
        P["office_addr"], P["office_name"] = c["addr"], c["name"]
        mst.data["contact_found"] = c.get("contact") or {}
        got = mail_receive(mst, only_latest=True)
        if got is None:                 # 연결 오류: mail_receive가 이미 말함
            return
        if got and mst.stage == "ready":       # 설정에서 받는 방법을 바꾼 경우: 회사는 그대로, 초기 설정으로 돌아가지 않음
            mst.say(f"이제 {c['name']} 메일을 읽어요. 다른 설정은 그대로예요.")
            return
        if got:
            P["company"] = mst.data["mails"][-1]["company"]
        else:
            mst.say(f"{c['name']}의 메일에서 읽을 수 있는 급여대장을 찾지 못했어요. 파일 형식을 확인해 주세요.",
                    [chip("시연 메일함으로 대신 해 보기", "connect_demo", provider="시연 메일함")])
            return
        handle(mst, "office_ok", {})
    elif a == "office_none":
        mst.say("최근 4개월 메일에서 급여대장으로 보이는 첨부를 못 찾았어요. 사무소에서 급여대장 메일이 오면 메뉴의 ‘새 메일 확인’을 눌러 주세요. "
                + ("파일이 있으면 직접 올려도 돼요." if real() else "지금은 시연 메일함으로 이어 갈 수 있어요."),
                [chip("시연 메일함으로 대신 해 보기", "connect_demo", provider="시연 메일함"), chip("파일을 직접 올릴게요", "way_upload")])
    elif a == "mail_check":
        if not P.get("office_addr"):
            mst.say("실제 메일이 연결돼 있지 않아요. 시연 메일함은 ‘다음 메일’로 받아요.")
            return
        mst.data["mail_checked_at"], mst.data["mail_checked_why"] = AS._now(), "직접"
        if mail_receive(mst) == 0:
            mst.say(f"{P.get('office_name')}에서 새로 온 메일이 없어요.")
    elif a == "mailnote_ok":
        x = next((m for m in mst.data["mails"] if m.get("msg_id") == g.get("msg_id")), None)
        if x and x.get("note"):
            x["note"]["seen"] = AS._now()
        mst.say("메일 본문 확인했어요. 원문은 보관함에 그대로 남겨 둘게요.")
    elif a == "mailnote_row":
        mst.data["goto"] = f"/m/row/{g['rid']}"
    elif a == "next_mail":
        fs = demo_files()
        i = mst.data["demo_next"]
        if i >= len(fs):
            mst.say("시연 메일함에 더 온 메일이 없어요.")
            return
        wp, period, _ = ingest(mst, fs[i], DEMO_SENDER)
        mst.data["demo_next"] = i + 1
        why = misplaced(mst, wp, period)
        if why:                     # 직원을 못 읽었거나, 회사·귀속월을 정하지 못한 파일 (예: 제목 없는 PDF)
            _drop_mail(mst, os.path.basename(fs[i]))
            mst.data.pop("last_rev", None)
            unread_file(mst, [fs[i]], DEMO_SENDER, f"[메일 도착] {DEMO_SENDER}에서 파일이 왔는데 ({os.path.basename(fs[i])}) {why}.")
            return
        rev = mst.data.pop("last_rev", None)
        if rev:
            mst.say(f"[메일 도착] {DEMO_SENDER}에서 {month_label(period)} 급여대장 수정본이 왔어요 ({os.path.basename(fs[i])}). 이전 판과 비교해 봤어요.")
            revision_card(mst, rev)
        else:
            mst.say(f"[메일 도착] {DEMO_SENDER}에서 {month_label(period)}분 급여대장이 왔어요 ({os.path.basename(fs[i])}). 읽어 봤어요.")
        review_period(mst, wp, period)
    elif a == "send":          # 어디서 '보내기'를 해도 발송 대상 확인 화면을 거친다 — 마지막은 사람이 누름
        mst.data["goto"] = f"/m/confirm/{g['period']}"
    elif a == "stop":
        if mst.data.get("reserved", {}).pop(g.get("period"), None):
            R.STORE.log({"event": "발송 예약 취소", "by": "담당자", "workplace": g.get("wp"), "period": g.get("period")})
            mst.say(f"{month_label(g.get('period'))} 예약을 취소했어요. 보낼 때 ‘발송 대상 확인’에서 다시 눌러 주세요.",
                    link={"href": f"/m/confirm/{g.get('period')}", "label": "발송 대상 확인"})
        else:
            mst.say("예약된 발송이 없어요. 사장님이 누르기 전에는 나가지 않아요.")
    elif a == "demo_reply":    # 시연 조작: 문의한 건에 작성처가 파일 없이 말로만 답함 (가상 답장)
        key = next(reversed(list(mst.data.get("asked", {}))), None)
        if not key:
            mst.say("답장을 기다리는 문의가 없어요.")
            return
        x = mst.data["asked"][key]
        k = R.RV.classify(x["q"])
        text = {"unread_cell": f"문의하신 {x['name']} 님 행 끝의 숫자는 급여 계산할 때 적어 둔 메모용입니다. 명세서에는 넣지 않으셔도 됩니다.",
                "annual_unused": f"{x['name']} 님 연차수당은 매달 고정으로 드리는 금액입니다."}.get(k.code, "확인해 보고 다시 연락드리겠습니다.")
        mst.say(f"[메일 도착] {DEMO_SENDER}에서 답장이 왔어요 (첨부 파일 없음).")
        reply_arrived(mst, key, text, OFFICE_NAME)
    elif a == "reply_pick":
        x = mst.data.get("asked", {}).get(g["key"])
        rp = next((r for r in reversed(mst.data.get("replies", [])) if r["key"] == g["key"]), None)
        rec = asked_record(mst, g["key"], x) if x else None
        if not (x and rp and rec):
            mst.say("이 답장으로 처리할 건을 찾지 못했어요. 이미 처리됐을 수 있어요.")
            return
        k = R.RV.classify(x["q"])
        basis = f"작성처 답장({rp['from']}, {rp['at'][:10]}): “{rp['text']}” — 담당자 확인"
        pick, rid = g["pick"], rec.record_id
        if pick == "ignore":
            _internal(f"/review/{rid}/act", {"op": "ack", "code": k.code, "reason": basis})
            mst.data["asked"].pop(g["key"], None)
            R.load_all()
            mst.say(f"{x['name']} 님 건을 답장대로 처리했어요 — 명세서와 무관한 숫자. 답장 원문을 근거로 남겼어요.")
            review_period(mst, rec.workplace, x["period"], fresh_mail=False)
        elif pick == "fixed":
            it = _annual_item(rec)
            _internal(f"/review/{rid}/act", {"op": "set_item_std", "item": f"지급:{it.name_raw}", "std": "연차수당", "rule": "on",
                                             "reason": basis})
            mst.data["asked"].pop(g["key"], None)
            _close_merged(mst, x["period"], rid)
            R.load_all()
            mst.say(f"{x['name']} 님 연차수당을 답장대로 매달 주는 고정 수당으로 적었어요. 다음 달부터 같은 열은 묻지 않아요.")
            review_period(mst, rec.workplace, x["period"], fresh_mail=False)
        elif pick == "unused":     # 일수 × 1일 통상임금은 담당자가 넣고, 곱이 원본 금액과 맞아야 적힘
            mst.data["asked"].pop(g["key"], None)
            mst.data["goto"] = f"/m/annual/{rid}"
        else:
            x["need_revision"] = AS._now()
            R.STORE.record_inquiry(rec.file, rec.workplace, "이메일", 1, "모바일 비서",
                                   f"[{x['name']}] {x['q']} — 빠진 항목이면 반영한 수정본을 부탁드립니다.", kind="보류 사유", to=rp["from"])
            mst.say(f"{x['name']} 님 건은 수정본을 요청한 것으로 기록했어요 (모의). 수정본이 오면 이어서 볼게요.")
    elif a == "annual_fixed":
        rid = g["rid"]
        _, rec = R.STATE["index"][rid]
        _internal(f"/review/{rid}/act", {"op": "set_item_std", "item": g["item"], "std": "연차수당", "rule": "on",
                                          "reason": "모바일 비서: 담당자 답 — 매달 주는 고정 연차수당"})
        _close_merged(mst, g["period"], rid)
        R.load_all()
        mst.say(f"알겠어요. {rec.employee.name} 님 연차수당은 매달 주는 고정 수당으로 적을게요 (계산방법 불필요). "
                f"다음 달부터 이 회사의 같은 열은 묻지 않아요.")
        review_period(mst, rec.workplace, g["period"], fresh_mail=False)
    elif a == "reserve_due":   # 시연 조작: 예약 시간이 됐다고 치기
        fire_reservations(mst, force=True)
    elif a == "pick_std":
        rid = g["rid"]
        _, rec = R.STATE["index"][rid]
        wp, period = rec.workplace, R._pkey(rec)
        targets = [rid]
        if not g.get("rule"):   # 이번 달만: 같은 열이 있는 이번 달 직원 모두에게 같은 선택
            from jober_payroll import suggest as SG
            targets = [r.record_id for _, r in company_recs(wp, period)
                       if any(v["raw"] == g["raw"] for v in SG.candidates_for(r).values())]
        for t in targets:
            _internal(f"/review/{t}/act", {"op": "set_item_std", "item": g["item"], "std": g["std"],
                                            "rule": g.get("rule") or "", "reason": "모바일 비서에서 선택"})
        R.load_all()
        if g.get("rule"):
            mst.say(f"알겠어요. 다음 달부터 {wp}의 ‘{g['raw']}’ 열은 {g['std']}(으)로 처리할게요. 합계 검산은 매달 다시 해요.")
        review_period(mst, wp, period, fresh_mail=False)
    elif a == "send_anyway":
        n = 0
        for rid in g["rids"]:
            if rid not in R.STATE["index"]:
                continue
            _, rec = R.STATE["index"][rid]
            for code in dict.fromkeys(R.RV.classify(q).code for q in rec.questions):
                if code in R.RV.WAIVABLE:
                    _internal(f"/review/{rid}/act", {"op": "ack", "code": code,
                                                     "reason": "사장님이 법정 기재사항(계산방법) 경고를 보고 그냥 보내기로 결정"})
            n += 1
        R.load_all()
        mst.say(f"알겠어요. {n}명은 계산방법 없이 보낼 수 있게 했어요. 명세서 아래에 ‘계산방법은 급여대장에 없어 적지 못함’이라고 남겨요. "
                "다음 달에도 시간이 없으면 다시 여쭤볼게요.")
        review_period(mst, g["wp"], g["period"], fresh_mail=False)
    elif a == "ask_office_many":
        to = None
        for rid in g["rids"]:
            if rid not in R.STATE["index"]:
                continue
            key, rec = R.STATE["index"][rid]
            _internal(f"/review/{rid}/act", {"op": "escalate", "code": g.get("code"), "reason": "모바일 비서에서 사무소에 문의"})
            to, _ = OF.recipient(R.STORE, rec.workplace, R.STATE["results"][key].origin)
            if rec.questions:
                mst.data.setdefault("asked", {})[_asked_key(R._pkey(rec), rec, rec.questions[0])] = {
                    "period": R._pkey(rec), "name": rec.employee.name, "birth": rec.employee.birth or "", "q": rec.questions[0],
                    "raw": "", "at": AS._now(), "to": to["name"] if to else "", "file": rec.file}
            R.STORE.record_inquiry(rec.file, rec.workplace, "이메일", 1, "모바일 비서",
                                   f"[{rec.employee.name}] {rec.questions[0] if rec.questions else ''}",
                                   kind="보류 사유", to=to["name"] if to else "")
        R.load_all()
        mst.say(f"{to['name'] if to else '사무소'}에 {len(g['rids'])}명의 연장·야간·휴일 근로시간을 물어봤어요 (모의). "
                "‘다음 달부터 급여대장에 시간 열을 넣어 주세요’도 같이 부탁했어요. 답이 오면 이어서 할게요. 그동안 이 직원들은 보내지 않아요.")
    elif a == "ask_office":
        rid = g["rid"]
        _, rec = R.STATE["index"][rid]
        _internal(f"/review/{rid}/act", {"op": "escalate", "code": g.get("code"), "reason": "모바일 비서에서 사무소에 문의"})
        key = R.STATE["index"][rid][0]
        to, _ = OF.recipient(R.STORE, rec.workplace, R.STATE["results"][key].origin)
        if rec.questions:
            mst.data.setdefault("asked", {})[_asked_key(R._pkey(rec), rec, rec.questions[0])] = {
                "period": R._pkey(rec), "name": rec.employee.name, "birth": rec.employee.birth or "", "q": rec.questions[0],
                "raw": g.get("raw") or "", "at": AS._now(), "to": to["name"] if to else "", "file": rec.file}
        for x in mst.data.get("alerts", {}).get(R._pkey(rec), {}).get("items", []):
            if x.get("merged") == rid and x["state"] == "new":
                x.update(state="ok", resolved="같은 내용을 질문 카드로 작성처에 물음")   # 답변 대기는 질문 쪽 하나만
        R.STORE.record_inquiry(rec.file, rec.workplace, "이메일", 1, "모바일 비서", f"[{rec.employee.name}] {rec.questions[0] if rec.questions else ''}",
                               kind="보류 사유", to=to["name"] if to else "")
        R.load_all()
        mst.say(f"{to['name'] if to else '사무소'}에 확인 요청을 보냈어요 (모의). 답이 오면 이어서 할게요. 그동안 이 직원은 보내지 않아요.")
    elif a == "final_ok":
        _internal(f"/c/{quote(g['wp'])}/{g['period']}/final", {"key": g["key"], "do": "confirm", "reason": "모바일 비서에서 확인"})
        R.load_all()
        review_period(mst, g["wp"], g["period"], fresh_mail=False)
    elif a == "final_ask":
        _internal(f"/c/{quote(g['wp'])}/{g['period']}/final", {"key": g["key"], "do": "ask"})
        mst.say("사무소에 확정본인지 물어봤어요 (모의). 답이 오면 ‘확정본 맞아요’를 눌러 주세요.",
                [chip("세무사 확정본 맞아요", "final_ok", key=g["key"], wp=g["wp"], period=g["period"], dark=True)])
    elif a == "show_month":
        p = g.get("period")
        wp = P.get("company")
        recs = company_recs(wp, p)
        s = R._summary(recs)
        sent = mst.data["sent"].get(p)
        disp = [d for d in mst.data["disputes"] if d["period"] == p]
        mst.say(f"{p[:4]}년 {month_label(p)} — 실지급 {AS.won(s['net'])}원 · 직원 {s['n'] - len(s['ex'])}명\n"
                + (f"발송 {sent['at'][:16].replace('T', ' ')} · {sent['n']}명" if sent else "아직 안 보냈어요")
                + (f"\n이의제기 {len(disp)}건" if disp else ""),
                link={"href": f"/c/{wp}/{p}/send", "label": "이 달 명세서 목록"})
    elif a == "dispute_status":
        d = mst.dispute(int(g["no"]))
        if d:
            d["status"] = g["status"]
            d["history"].append({"at": AS._now(), "what": g["status"]})
            if g["status"] == "정정 완료":
                mst.alimtalk(d["rid"], d["name"], d["period"], kind="정정 안내")
                mst.say(f"#{d['no']} {d['name']}님께 ‘정정했어요’ 알림톡을 다시 보냈어요 (모의).")
            else:
                mst.say(f"#{d['no']} 상태를 ‘{g['status']}’(으)로 바꿨어요. {d['name']}님 화면에도 보여요.")
    elif a in ("alert_ok", "alert_ask", "alert_roster"):
        p = g["period"]
        al = next((x for x in mst.data.get("alerts", {}).get(p, {}).get("items", []) if x["code"] == g["code"]), None)
        if not al:
            return
        wp = P.get("company")
        if a == "alert_roster":
            rec = R.STATE["index"][al["rid"]][1]
            P["roster"].append({"name": rec.employee.name, "birth": _who(rec.employee),
                                "phone": f"010-0000-{len(P['roster']) + 1:04d} (시연용)"})
            al["state"] = "ok"
            mst.say(f"{rec.employee.name} 님 번호를 명부에 넣었어요 (시연용).")
        elif a == "alert_ask":
            files = R._co_files(wp, p)
            rec_file = R.STATE["results"][files[0]].records[0].file if files else ""
            R.STORE.record_inquiry(rec_file, wp, "이메일", 1, "모바일 비서", f"[{month_label(p)} 평소와 다른 점] {al['title']} — {al['detail']}",
                                   kind="특이점", to=P.get("office") or "")
            al["state"] = "asked"
            mst.say(f"‘{al['title']}’을(를) {P.get('office') or '사무소'}에 물어봤어요 (모의). 답을 받으면 ‘맞아요’를 눌러 주세요.")
        else:
            al["state"] = "ok"
            mst.say(f"‘{al['title']}’ 확인했어요.")
        R.STORE.log({"event": "특이점 확인" if al["state"] == "ok" else "특이점 문의", "by": "담당자", "workplace": wp,
                     "period": p, "reason": f"{al['title']} — {al['detail']}"})
        if not open_alerts(mst, p):
            review_period(mst, wp, p, fresh_mail=False)
    elif a == "alerts_ok":         # 요약 카드의 '확인': 이 달의 평소와 다른 점을 모두 본 것으로
        p, wp = g["period"], P.get("company")
        done = []
        for al in mst.data.get("alerts", {}).get(p, {}).get("items", []):
            if al["state"] != "new" or _merged_live(mst, al):
                continue
            if al.get("roster") and al.get("rid") in R.STATE["index"]:
                rec = R.STATE["index"][al["rid"]][1]
                P["roster"].append({"name": rec.employee.name, "birth": _who(rec.employee),
                                    "phone": f"010-0000-{len(P['roster']) + 1:04d} (시연용)"})
            al.update(state="ok", resolved="사장님 확인")
            done.append(al["title"])
        R.STORE.log({"event": "특이점 확인", "by": "담당자", "workplace": wp, "period": p, "reason": " / ".join(done)})
        mst.say(f"{month_label(p)} 평소와 다른 점 {len(done)}가지를 확인한 것으로 기록했어요."
                + (" 새 직원 알림톡 번호는 시연용으로 넣었어요." if any("새 직원" in t for t in done) else ""))
        if not open_alerts(mst, p) and p not in mst.data["sent"]:
            review_period(mst, wp, p, fresh_mail=False)
    elif a == "dispute_mail":
        mst.data["goto"] = url_for("mobile.dispute_mail", no=int(g["no"]))
    elif a == "revision_ok":
        mst.say(f"{month_label(g['period'])} 수정본 내용을 확인했어요.")
    elif a == "dispute_forward":
        d = mst.dispute(int(g["no"]))
        if d and not d["to_office"]:
            _forward_dispute(d)
            d["to_office"] = True
            d["history"].append({"at": AS._now(), "what": f"{d['office']}에도 전달"})
            mst.say(f"#{d['no']} 내용을 {d['office']}에도 보냈어요 (모의, 담당자 참조).")


def _forward_dispute(d):
    _, rec = R.STATE["index"][d["rid"]]
    R.STORE.record_inquiry(rec.file, rec.workplace, "이메일", 1, "모바일 비서",
                           f"[이의제기 #{d['no']}] {d['name']} · {d['label']}: {d['text']} (회사 담당자 참조)",
                           kind="이의제기", to=d["office"] or "")


def _dispute_msg(mst, d, again=False):
    who = "담당자에게"
    chips = [chip("세무사 메일 초안 보기", "dispute_mail", no=d["no"]),
             chip("확인 중", "dispute_status", no=d["no"], status="확인 중"),
             chip("정정 완료 · 다시 알림", "dispute_status", no=d["no"], status="정정 완료", dark=True)]
    mst.say(f"[이의제기 #{d['no']}] {d['name']} · {month_label(d['period'])} · {d['label']}\n“{d['text']}”\n— {who} 전달됐어요. 지금 상태: {d['status']}",
            chips, kind="dispute", link={"href": f"/review/{d['rid']}", "label": "명세서·원본 보기"})


# ───────────────────────── 직원 쪽 (알림톡에서 여는 화면)

@bp.route("/m/sent/<period>")
def employee_list(period):
    """시연용: 이번 달 알림톡을 받은 직원 목록 (실제로는 각자 휴대폰)."""
    R._ensure()
    mst = M()
    roster = {(x["name"], x.get("birth") or ""): x.get("phone", "") for x in mst.profile.get("roster", [])}
    rows = []
    for t, a in mst.data["alimtalk"].items():
        if a["period"] != period:
            continue
        hit = R.STATE["index"].get(a["rid"])
        if not hit:                     # 수정본으로 옛 행이 바뀜: 같은 사람(이름+생년월일)의 지금 행, 정정 대기면 최신 정정 알림톡의 행
            b = dict(a)
            nt = None if _rebind(mst, b) else _newer_token(mst, a)
            hit = R.STATE["index"].get(b["rid"] if nt is None else mst.data["alimtalk"][nt]["rid"])
        rec = hit[1] if hit else None
        info = {"company": rec.workplace if rec else (mst.profile.get("company") or ""),
                "pay_date": rec.pay_date if rec else None,
                "birth": rec.employee.birth if rec else "",
                "phone": roster.get((a["name"], _who(rec.employee)) if rec else (a["name"], ""), "")}
        rows.append((t, a, info))
    return render_template("employee_list.html", rows=rows, period=period, month=month_label(period),
                           year=period[:4], m=int(period[5:7]) if len(period) >= 7 else period)


def _newer_token(mst, a):
    """수정본으로 옛 행이 사라졌으면 같은 직원·같은 달의 최신 알림톡(정정 안내)으로 잇는다."""
    for t, b in reversed(list(mst.data["alimtalk"].items())):
        if b["name"] == a["name"] and b["period"] == a["period"] and b["rid"] in R.STATE["index"] \
                and ("who" not in a or "who" not in b or a["who"] == b["who"]):
            return t
    return None


def _rebind(mst, a):
    """수정본에서 값이 그대로인 직원: 보낸 판의 같은 사람(이름+생년월일/사번, 보낸 기록 기준)을 지금 판 행에 다시 잇는다.
    값이 바뀌어 정정본을 기다리는 직원은 잇지 않는다 (옛 금액과 새 금액을 섞지 않음)."""
    wp = mst.profile.get("company")
    ids = {k.split("|")[2] for k in mst.data.get("sent_versions", {}) if k.startswith(f"{a['period']}|{a['name']}|")}
    if "who" in a:                      # 보낼 때 적어 둔 생년월일/사번이 있으면 그 사람만 (동명이인 섞지 않음)
        ids &= {a["who"]}
    hits = [r for _, r in company_recs(wp, a["period"])
            if r.employee.name == a["name"] and (r.employee.birth or r.employee.emp_no or "") in ids]
    if len(hits) != 1 or _vkey(a["period"], hits[0].employee) in mst.data.get("corrections", {}).get(a["period"], []):
        return False
    a["rid"] = hits[0].record_id
    return True


@bp.route("/e/<token>")
def employee(token):
    R._ensure()
    mst = M()
    a = mst.data["alimtalk"].get(token) or abort(404)
    hit = R.STATE["index"].get(a["rid"])
    if not hit and _newer_token(mst, a):
        return redirect(url_for("mobile.employee", token=_newer_token(mst, a), v=request.args.get("v", "")))
    if not hit and _rebind(mst, a):
        mst.save()
        hit = R.STATE["index"].get(a["rid"])
    if not hit:
        return render_template("message.html", title="명세서를 찾을 수 없어요", body="회사 담당자에게 문의해 주세요."), 404
    rec = hit[1]
    office = mst.profile.get("office")
    disputes = [d for d in mst.data["disputes"] if d["rid"] == a["rid"]]
    types = [(c, l, AS.route_for(c, mst.profile.get("dispute_route", "staff_only"))) for c, l, _ in AS.DISPUTE_TYPES]
    return render_template("employee.html", a=a, rec=rec, token=token, office=office, types=types, disputes=disputes,
                           pays=[i for i in rec.pay_items() if i.amount.value], deds=[i for i in rec.deduction_items() if i.amount.value],
                           calc=[i for i in rec.pay_items() if i.calc_basis], mode=request.args.get("v", ""),
                           cfg=R.STORE.settings(rec.workplace), Decimal=Decimal)


@bp.post("/e/<token>/dispute")
def dispute(token):
    R._ensure()
    mst = M()
    a = mst.data["alimtalk"].get(token) or abort(404)
    if a["rid"] not in R.STATE["index"] and not _rebind(mst, a):
        token = _newer_token(mst, a) or abort(404)
        a = mst.data["alimtalk"][token]
    code = request.form.get("code") or "other"
    text = (request.form.get("text") or "").strip() or dict((c, l) for c, l, _ in AS.DISPUTE_TYPES).get(code, "")
    office_now = AS.route_for(code, mst.profile.get("dispute_route", "staff_only"))
    d = mst.add_dispute(token, a["rid"], a["name"], a["period"], code, text[:300], office_now, mst.profile.get("office"))
    if d["to_office"]:
        _forward_dispute(d)
    R.STORE.log({"event": "직원 이의제기", "by": a["name"], "record_id": a["rid"], "name": a["name"], "period": a["period"],
                 "workplace": mst.profile.get("company"), "reason": f"{d['label']}: {d['text']}",
                 "office": d["office"] if d["to_office"] else ""})
    _dispute_msg(mst, d)
    mst.save()
    return redirect(url_for("mobile.employee", token=token, v="done"))


# ───────────────────────── 설정 · 고치기 (초기 설정으로 돌아가지 않고 하나씩)

WAY_LABEL = {INBOX_WAY: "회사 전용 주소로 받기", UPLOAD_WAY: "파일 직접 올리기", "시연 메일함": "시연 메일함 (가상)"}


@bp.route("/m/settings", methods=["GET", "POST"])
def settings():
    """초기 설정에서 정한 것을 한곳에서 고친다. 바꿔도 받은 급여대장·보낸 기록은 그대로."""
    R._ensure()
    mst = M()
    P = mst.profile
    msg = err = None
    if request.method == "POST":
        do = request.form.get("do")
        if do == "way_inbox":
            P.setdefault("inbox_addr", inbox_address())
            P["mail"] = INBOX_WAY
            R.STORE.log({"event": "설정 변경", "by": "담당자", "workplace": P.get("company"), "reason": "받는 방법 → 전용 주소"})
            mst.save()
            return redirect(url_for("mobile.inbox_page"))
        if do == "way_upload":
            P["mail"] = UPLOAD_WAY
            msg = "이제 받은 파일을 메뉴 → ‘급여대장 직접 올리기’로 올려 주세요."
        elif do == "send":
            t = (request.form.get("send_time") or "").strip()
            pct = (request.form.get("alert_pct") or "").strip()
            ok_t = len(t) == 5 and t[2] == ":" and t[:2].isdigit() and t[3:].isdigit() and int(t[:2]) < 24 and int(t[3:]) < 60
            if not ok_t or not pct.isdigit() or not 1 <= int(pct) <= 100:
                err = "보내는 시각은 09:00처럼, 알림 기준은 1~100 사이 숫자로 넣어 주세요."
            else:
                P["send_time"], P["alert_pct"] = t, int(pct)
                P["dispute_route"] = "always_both" if request.form.get("dispute_route") == "always_both" else "staff_only"
                msg = "보내는 방식을 저장했어요."
        if msg:
            R.STORE.log({"event": "설정 변경", "by": "담당자", "workplace": P.get("company"), "reason": msg})
            mst.save()
    way = WAY_LABEL.get(P.get("mail")) or (f"내 메일 연결 · {P.get('mail')}" + (f" ({P.get('mail_addr')})" if P.get("mail_addr") else "")
                                           if P.get("mail") else "아직 안 정함")
    return render_template("mobile_settings.html", title="설정 · 고치기", P=P, way=way, offs=offices(mst), msg=msg, err=err,
                           roster=P.get("roster", []), pct=P.get("alert_pct", ALERT_PCT_DEFAULT), m=mst.data,
                           ready=mst.stage == "ready", gmail=GC.enabled())


@bp.route("/m/roster", methods=["GET", "POST"])
def roster_page():
    """직원 알림톡 번호: 한 줄씩 고치고, 더하고, 지운다 (비운 줄은 지움)."""
    R._ensure()
    mst = M()
    P = mst.profile
    err = None
    rows = P.get("roster", [])
    if not rows and P.get("company"):         # 초기 설정 중 처음 열면: 엔진이 찾은 직원 이름·생년월일을 미리 채움 (번호는 빈칸)
        rows = [{"name": n, "birth": b, "phone": ""} for n, b in
                sorted({(r.employee.name, _who(r.employee)) for _, r in company_recs(P["company"], None)})]
    if request.method == "POST":
        f = request.form
        new = [{"name": n.strip(), "birth": b.strip(), "phone": ph.strip()}
               for n, b, ph in zip(f.getlist("name"), f.getlist("birth"), f.getlist("phone")) if n.strip()]
        bad = [r["name"] for r in new if r["phone"] and not 8 <= len(tel(r["phone"])) <= 12]
        if bad:
            err = f"휴대폰 번호를 확인해 주세요: {', '.join(bad)}"
            rows = new
        else:
            P["roster"] = new
            R.STORE.log({"event": "직원 번호 수정", "by": "담당자", "workplace": P.get("company"), "reason": f"{len(new)}명"})
            mst.data["flash"] = len(mst.data["messages"])
            if mst.stage == "roster":              # 초기 설정 중이면 다음 단계(보내는 규칙)로
                handle(mst, "roster_fill", {"keep": True})
                mst.save()
                return redirect(url_for("mobile.home") + "#end")
            mst.say(f"직원 알림톡 번호 {len(new)}명을 저장했어요.")
            mst.save()
            return redirect(url_for("mobile.settings"))
    note = mst.data.pop("roster_note", None)
    if note is not None:
        mst.save()
    return render_template("mobile_roster.html", title="직원 알림톡 번호", rows=rows, err=err, m=mst.data, note=note,
                           back=url_for("mobile.home") + "#end" if mst.stage == "roster" else url_for("mobile.settings"))


@bp.post("/m/reset")
def reset():
    """시연 처음부터: 모바일 대화·설정, 모바일로 받은 파일, 그 회사의 조치·규칙·사무소·발송 기록만 지운다."""
    R._ensure()
    mst = M()
    wp = mst.profile.get("company")
    for name in mst.data["uploads"]:
        p = os.path.join(R.UPLOADS, name)
        if os.path.exists(p):
            os.remove(p)
    if wp:
        st = R.STORE.data
        st["actions"] = [x for x in st["actions"] if (x.get("ctx") or {}).get("workplace") != wp]
        st["rules"] = [x for x in st["rules"] if x["params"].get("workplace") != wp]
        st.setdefault("offices", {}).pop(wp, None)
        st["inquiries"] = [x for x in st["inquiries"] if x.get("workplace") != wp]
        R.STORE._save()
        if os.path.exists(R.SEND_LOG):
            with open(R.SEND_LOG, encoding="utf-8") as f:
                keep = [l for l in f if l.strip() and json.loads(l).get("workplace") != wp]
            with open(R.SEND_LOG, "w", encoding="utf-8") as f:
                f.writelines(keep)
    for k in mst.data.get("hidden_samples", []):      # 실제 메일 때문에 목록에서 뺐던 시험 파일은 되돌린다
        R.STORE.unhide_file(k)
    shutil.rmtree(os.path.join(R.OUT, "mobile"), ignore_errors=True)
    R.load_all()
    return redirect(url_for("mobile.home"))
