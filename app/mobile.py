"""모바일 급여 비서 화면 (/m) · 직원 명세서·이의제기 (/e/<token>).

run.py가 register(app_module)로 붙인다. 엔진·검토·사무소 기능은 run.py 것을 그대로 쓴다.
메일 연결: 실제 메일함(IMAP, 읽기 전용 — mailconn.py) 또는 시연 메일함 = data/demo/*.csv (데모카페 7~12월).
알림톡·음성은 모의 (실제로 보내지 않음).
"""
from __future__ import annotations

import glob
import hashlib
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
import datetime as dt
from collections import Counter
from decimal import Decimal
from urllib.parse import quote

from flask import Blueprint, abort, redirect, render_template, request, url_for

from jober_payroll import assistant as AS
from jober_payroll import delivery
from jober_payroll.context import missing_workplace
from jober_payroll import offices as OF
from jober_payroll.comparison import identity_fields
from jober_payroll.schema import Employee, Status

import gmailconn as GC
import file_scope as FS
import desk_roster
import alert_review as AR
import mailconn as MC
import monthly_inquiry as MI
import revision_match as RM
from worklist import pdf_issue, upload_issue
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


@bp.before_app_request
def _hold():
    LOCK.acquire()
    request.environ["jober.locked"] = True
    if R.app.config.get("PT_MODE") and request.endpoint in (
            "mobile.mail_connect", "mobile.mail_google", "mobile.mail_google_cb"):
        return redirect(url_for("mobile.home"))


@bp.teardown_app_request
def _release(exc=None):
    # 자동 확인의 test_request_context는 before_app_request 없이 teardown만 실행한다.
    # 이 요청이 직접 획득한 잠금만 한 번 해제한다.
    if request.environ.pop("jober.locked", False):
        LOCK.release()


@bp.before_request
def _check_period_link():
    args = request.view_args or {}
    if "period" in args and not AS.valid_period(args["period"]):
        return redirect(url_for("mobile.home"))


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
    return os.environ.get("JOBER_REAL") == "1" and not R.app.config.get("PT_MODE")


# 실사용 모드에서 숨기는 버튼: 가상 메일함·가상 번호·시간 흉내, 그리고 메일 수신 서버가 있어야 하는 '전용 주소'
DEMO_ACTIONS = {"connect_demo", "upload_demo", "inbox_demo", "way_inbox", "contacts_demo", "next_mail", "demo_reply", "reserve_due"}
# 회사 전용 주소(세무사가 참조(CC)로 넣으면 받음)는 메일 수신 서버가 없어 실제로 받을 수 없다 → 어느 모드에서도 열지 않는다 (2026-12-15)
NO_INBOX = {"way_inbox", "inbox_demo"}


HOSTED_MAIL = ("이 링크에서는 실제 메일함을 연결하지 않아요. 평가자분들이 화면을 함께 써서 다른 분께 메일이 보일 수 있고, "
               "공용 서버에 메일 비밀번호를 받지 않기 위해서예요.\n"
               "실제 메일 연결(네이버·Gmail)은 PC에서 실사용판으로 켰을 때 돼요. 여기서는 시연 메일함(가상)이나 파일 직접 올리기로 해 보세요.")


def hosted():
    """배포 링크(app/server.py)로 떠 있는지 — 실제 메일함 연결 버튼·화면을 닫는다."""
    return bool(R.app.config.get("HOSTED"))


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
    if R.app.config.get("PT_MODE"):
        return default
    from jober_payroll.llm.config import _env
    return _env(name, default) or default


def demo_files():
    """시연 메일함. JOBER_DEMO_DIR=data/demo2027 이면 최종 시연용 2027년 1~6월."""
    if real():
        return []
    d = R.app.config.get("PT_SOURCE") or _cfg("JOBER_DEMO_DIR", os.path.join("data", "demo"))
    return sorted(glob.glob(os.path.join(R.ROOT, d, "*.csv")))


# ───────────────────────── 엔진 연결

def _internal(path, data):
    """기존 검토 화면 동작을 그대로 쓴다 (같은 검증·기록)."""
    c = R.app.test_client()
    c.set_cookie("reviewer", "담당자")
    return c.post(path, data=data)


def ingest(mst, path, sender):
    """메일 첨부 → 올린 파일로 저장 → 다시 읽기. (회사, 귀속월, 파일 key) 반환."""
    with open(path, "rb") as f:
        name, _ = _store_attachment(mst, os.path.basename(path), f.read())
    return _after_saved(mst, name, sender)


def _store_attachment(mst, name, data):
    """PC 자료함과 공유하는 파일은 모바일에서 덮어쓰거나 초기화하지 않는다."""
    os.makedirs(R.UPLOADS, exist_ok=True)
    name, new = _safe_name(name, data)
    if new:
        path = os.path.join(R.UPLOADS, name)
        with open(path, "xb") as f:
            f.write(data)
        if name not in mst.data["uploads"]:
            mst.data["uploads"].append(name)
        mst.data.setdefault("upload_sha", {})[name] = R.RV.file_sha(path)
    return name, new


def _mobile_owned(mst, name):
    path = os.path.join(R.UPLOADS, name)
    expected = mst.data.get("upload_sha", {}).get(name)
    return bool(expected and os.path.isfile(path) and R.RV.file_sha(path) == expected)


def _after_saved(mst, name, sender):
    """UPLOADS에 저장된 파일을 읽고 '받은 메일/파일'로 기록한다."""
    R.load_all()
    key = R._key("upload", name)
    res = R.STATE["results"].get(key)
    recs = res.records if res and not res.errors else []
    pairs = {(r.workplace if r.workplace_source and not missing_workplace(r.workplace) else None, r.period) for r in recs}
    wp, period = next(iter(pairs)) if len(pairs) == 1 else (None, None)
    if not wp or not period or period == "미상" or pdf_issue(res):
        wp, period = None, None
    # 직원 범위가 바뀌면 전체 교체인지 추가 자료인지 결정할 때까지 두 원본을 유지한다.
    incoming = (wp and not misplaced(mst, wp, period) and _mobile_owned(mst, name)
                and not any(m["file"] == name and m["company"] == wp and m["period"] == period for m in mst.data["mails"]))
    olds = [x["file"] for x in mst.data["mails"] if x["company"] == wp and x["period"] == period and x["file"] != name
            and _mobile_owned(mst, x["file"])] if incoming else []
    rev = None
    olds = list(dict.fromkeys(olds))
    if olds:
        previous = [R.STATE["results"].get(R._key("upload", n)) for n in olds]
        queried = {x["rid"] for x in mst.data.get("alerts", {}).get(period, {}).get("items", [])
                   if x.get("kind") == "noid" and x.get("state") == "asked" and x.get("rid")}
        safe = (len(olds) == 1 and previous[0] and not previous[0].errors
                and all((r.workplace, r.period) == (wp, period) for r in previous[0].records)
                and FS.compare(previous[0].records, recs, queried)["full"])
        if not safe:
            FS.remember(R.STORE, R.STATE["results"], wp, period, olds, name)
            mst.data["scheduled"].pop(period, None)
            if mst.data.get("reserved", {}).pop(period, None):
                mst.say(f"{month_label(period)} 파일 범위가 달라 예약을 취소했어요. 자료 선택 후 다시 예약해 주세요.")
            olds = []
            R.load_all()
    if olds:
        old_key = R._key("upload", olds[-1])
        snap = snapshot(wp, period, old_key)
        vdir = os.path.join(R.OUT, "mobile", "versions")
        os.makedirs(vdir, exist_ok=True)
        archived = os.path.join(vdir, olds[-1])
        original = os.path.join(R.UPLOADS, olds[-1])
        os.replace(original, archived)
        try:
            R.load_all()
        except Exception:
            os.replace(archived, original)
            raise
        rev = compare_versions(mst, wp, period, snap, olds[-1], name)
    mst.data["mails"].append({"at": AS._now(), "from": sender, "file": name, "company": wp, "period": period,
                              "revision_of": olds[-1] if olds else None})
    mst.data["last_rev"] = rev
    return wp, period, key


# ───────────────────────── 실제 메일 (IMAP, 읽기 전용) — 첨부는 엔진으로, 본문은 원문 그대로 담당자에게

MAIL_DIR = "mail_files"         # 같이 온 첨부 중 급여대장이 아닌 것 (R.OUT 아래)


def _mail_fetch(P, **kw):
    """연결 방식에 따라: Gmail 구글 로그인(OAuth) 또는 IMAP. kw = sender, skip, days, limit."""
    if R.app.config.get("PT_MODE"):
        raise MC.MailError("PT 모드에서는 시연용 메일함만 사용할 수 있어요.")
    if P.get("mail_auth") == "google":
        return GC.fetch(P["mail_addr"], **kw)
    pw = MC.load_secret(P["mail_addr"])
    if not pw:
        raise MC.MailError("저장된 비밀번호가 없어요. 메일을 다시 연결해 주세요.")
    return MC.fetch(P["mail"], P["mail_addr"], pw, P.get("mail_host", ""), **kw)


def _safe_name(n, data):
    n = R._safe_name(n) or "첨부"
    base, ext = os.path.splitext(n)
    i = 1
    while True:
        path = os.path.join(R.UPLOADS, n)
        if os.path.isfile(path):
            with open(path, "rb") as f:
                if f.read() == data:
                    return n, False
        elif not os.path.exists(os.path.join(R.OUT, "mobile", "versions", n)):
            return n, True
        i += 1
        n = f"{base} ({i}){ext}"


PAIR_RANK = {".xlsx": 0, ".xlsm": 0, ".xls": 0, ".csv": 0, ".hwpx": 1, ".docx": 1, ".hwp": 1, ".pdf": 2}   # 칸 위치가 정확한 형식 먼저


def _keep_aside(n, data):
    """급여대장으로 쓰지 않는 첨부: R.OUT/mail_files 에 보관만."""
    d = os.path.join(R.OUT, MAIL_DIR)
    os.makedirs(d, exist_ok=True)
    n = R._safe_name(n) or "첨부"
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
    from jober_payroll.comparison import compare
    from jober_payroll.extract import extract_file
    name = os.path.basename(path)
    try:
        result = extract_file(path)
        other = result.records if not result.errors else []
    except Exception:
        other = []
    if not other:
        return {"file": name, "same": None, "detail": f"{name}의 전체 인원을 읽지 못해 대조하지 못했어요."}
    pair = compare(main_recs, other)

    total, other_total = _complete_net(main_recs), _complete_net(other)
    if total is None or other_total is None:
        return {"file": name, "same": None,
                "detail": f"{name} 대조 중 실지급액이 비어 있거나 중복된 행이 있어 합계를 비교하지 않았어요."}
    if pair.same and not pair.unverified:
        return {"file": name, "same": True,
                "detail": f"함께 온 {name}의 직원 {len(main_recs)}명과 지급일, 직원별 지급·공제가 같아요. 실지급 합계 {AS.won(total)}원이에요."}
    if pair.same:
        return {"file": name, "same": None,
                "detail": f"{name}의 행별 금액은 같지만 {pair.unverified}명의 생년월일·사번을 대조하지 못했어요."}
    detail = f"{name} 대조 결과 · {pair.issue} 확인이 필요해요."
    if total != other_total:
        detail += f" 실지급 합계 {AS.won(total)}원과 {AS.won(other_total)}원이 달라요."
    return {"file": name, "same": False, "detail": detail}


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
            n, new = _store_attachment(mst, name, data)
            wp, period, key = _after_saved(mst, n, m.from_name)
            if wp:
                entry = mst.data["mails"][-1]
                entry.update({"msg_id": m.msg_id, "subject": m.subject, "mail_at": m.date})
                got.append((wp, period, mst.data.pop("last_rev", None), entry))
                main_key = key
            else:                           # 국민연금 고지서 등: 급여대장이 아님 → 목록에서 빼고 보관
                mst.data["mails"].pop()
                if new:
                    mst.data["uploads"].remove(n)
                    mst.data["upload_sha"].pop(n)
                    R.ai_settings.remove_upload(R, os.path.join(R.UPLOADS, n))
                    R.load_all()
                _keep_aside(n, data)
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
        return "직원과 한 회사의 귀속월을 확인하지 못했어요"
    if not period or period == "미상":
        return "직원은 읽었는데 파일에 귀속월이 없어 어느 달 것인지 정하지 못했어요"
    if not co:
        return ""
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
    unread = mst.data.setdefault("unread", [])
    number = sum(x.get("period") == p for x in unread)
    for n in names:
        number += 1
        unread.append({"file": os.path.basename(n), "from": sender, "at": AS._now(), "period": p,
                       "event": secrets.token_hex(12), "number": number,
                       "fmt": (os.path.splitext(n)[1].lstrip(".") or "알 수 없는").upper()})
    planned = mst.data["scheduled"].pop(p, None)
    reserved = mst.data.get("reserved", {}).pop(p, None)
    note = ""
    if reserved:
        note = f" {month_label(p)} 발송 예약을 취소했어요. 확인한 뒤 다시 예약해 주세요."
    elif planned:
        note = f" 확인 전까지 {month_label(p)} 발송 준비는 멈췄어요."
    mst.say(lead + " 수정본일 수 있어서 할 일에 올려 둘게요." + note)
    refresh_alerts(mst, wp, p, ping=False)


def mail_note(mst, entry):
    """메일 본문 중 특이사항으로 보이는 줄을 원문 그대로 할 일 카드로. 금액을 바꾸지 않고, 이름만 같다고 그 직원으로 확정하지 않는다."""
    nt = entry.get("note") or {}
    for c in nt.get("pairs") or []:       # 같은 장부의 다른 형식(PDF↔엑셀) 대조 결과 — 다르면 '평소와 다른 점'으로 막힘
        mst.say(("[같은 장부 대조] " if c["same"] is True else "[같은 장부 대조 · 확인 필요] ") + c["detail"]
                + (" 확인 전에는 보내지 않아요." if c["same"] is not True else ""))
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
    person = _vkey(period, rec.employee)
    if not (rec.employee.birth or rec.employee.emp_no):
        person += f"|{rec.file_sha}|{rec.record_id}"
    return f"{person}|{q}"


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
    current = (r for r in (res.records if res else []) if r.workplace == wp and R._pkey(r) == period)
    for k, r in RM.index(current).items():
        out[k] = {"name": r.employee.name, "birth": r.employee.birth or "", "identity": list(r.employee.key(wp)),
                  "vals": _vals(r), "status": r.status.value, "details": RM.details(r),
                  "slice": row_slice(r, key), "file": r.file, "rid": r.record_id}
    return out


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
    new = RM.index(r for _, r in company_recs(wp, period) if r.file == new_file)
    old, soft = RM.align(old, new, wp, period)
    removed = [dict(v, key=k) for k, v in old.items() if k not in new]
    added = [{"key": k, "name": r.employee.name, "rid": r.record_id} for k, r in new.items() if k not in old]
    changed, detail_changes = [], []
    for k, r in new.items():
        if k not in old:
            continue
        detail_changes.extend(RM.changes(k, old, r))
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
        pk = next((k for k, row in old.items()
                   if row["name"] == a["name"] and row["identity"][2:] == [a.get("birth") or "", a.get("emp_no") or ""]),
                  f"{a['name']}|{a.get('birth') or a.get('emp_no') or ''}")
        if pk in soft:
            asked_res.append(f"{a['name']} 님은 식별 정보가 부족해 문의 답변을 연결하지 않았어요.")
            continue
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
        ticket = mst.data["alimtalk"].get(d["token"], {})
        identity = ticket.get("identity")
        if not identity or not any(identity[2:]) or ticket.get("workplace") != wp:
            continue
        k = next((k for k, v in old.items() if v.get("identity") == identity), None)
        # 이름만 같은 후보는 담당자의 전후 비교 화면에만 표시한다. 정정 확정과 직원 화면은 별도로 대조한다.
        if k in new and not old[k].get("soft") and list(new[k].employee.key(wp)) != identity:
            continue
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
            if not old[k].get("soft"):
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
        sent_aff = RM.targets(new, old, delivery.completed(R.read_log()))
        mst.data.get("corrections", {}).pop(period, None)
        if sent_aff:
            mst.data.setdefault("corrections", {})[period] = [_vkey(period, new[k].employee) for k in sent_aff]
    if soft:
        asked_res.append(f"식별 정보가 부족한 직원 {len(soft)}명은 이름으로만 맞춰 비교했어요 "
                         f"({', '.join(sorted(new[k].employee.name for k in soft))}) — 같은 사람인지 확인해 주세요.")
    people = {}                                # 바뀐 사람(이의제기 포함)마다 이전 판 ↔ 수정본 전체 항목표
    for k in sorted({c["key"] for c in changed}):
        people[k] = {"name": new[k].employee.name, "rid": new[k].record_id, "soft": bool(old[k].get("soft")),
                     "disputed": any(c["key"] == k for c in disputed), "rows": _person_table(old[k]["vals"], _vals(new[k]))}
    rev = {"at": AS._now(), "wp": wp, "period": period, "old_file": old_file, "new_file": new_file, "removed": removed, "added": added,
           "sources": {r.record_id: r.file_sha for r in new.values() if r.file == new_file},
           "changed": changed, "asked": asked_res, "disputed": disputed, "unasked": unasked, "unasked_add": unasked_add, "unasked_rm": unasked_rm,
           "sent_affected": sent_aff, "people": people, "soft": sorted(soft), "detail_changes": detail_changes,
           "formats": [os.path.splitext(old_file)[1].lower().lstrip("."), os.path.splitext(new_file)[1].lower().lstrip(".")]}
    mst.data.setdefault("revisions", {}).setdefault(period, []).append(rev)
    R.STORE.log({"event": "수정본 비교", "by": "모바일 비서", "workplace": wp, "period": period, "old_file": old_file,
                 "file": new_file, "reason": f"빠진 행 {len(removed)} · 새 행 {len(added)} · 바뀐 값 {len(changed)}"})
    return rev


def revision_card(mst, rev):
    records = mst.data.get("revisions", {}).get(rev["period"], [])
    by_message = {r["card_id"]: i for i, r in enumerate(records, 1) if r.get("card_id")}
    for message in mst.data["messages"]:
        index = by_message.get(message["id"])
        if index and index < len(records):
            message["used"] = True
            message["link"]["href"] = f"/m/diff/{rev['period']}?v={index}"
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
    if rev.get("detail_changes"):
        fields = set(x["label"] for x in rev["detail_changes"])
        lines.append("명세서에서 바뀐 내용이 있어요. " + ", ".join(sorted(fields)))
    if not (rev["asked"] or rev["unasked"] or rev["unasked_rm"] or rev["unasked_add"] or rev.get("detail_changes")):
        lines.append("이전 판과 금액·직원이 모두 같아요.")
    if rev["sent_affected"]:
        lines.append(f"수정본을 받을 때 발송 이력과 대조해 {len(rev['sent_affected'])}명의 정정본을 준비했어요.")
    btn = f"바뀐 {labs[0]}와 원본 보기" if len(labs) == 1 else "바뀐 내용과 원본 보기"
    message = mst.say("\n".join(lines), [chip("확인했어요", "revision_ok", period=rev["period"])], kind="revision",
                      link={"href": f"/m/diff/{rev['period']}", "label": btn})
    rev["card_id"] = message["id"]


def row_slice(rec, key=None, marks=(), *, scan_previews=False):
    """현재 직원과 직접 연결된 원본 칸만 보여 준다."""
    from phone_source import evidence
    key = key or R.STATE["index"].get(rec.record_id, (None,))[0]
    res = R.STATE["results"].get(key)
    path = R.STATE["paths"].get(key) if key else None
    if not res or not path or not os.path.isfile(path) or rec.row_source is None:
        return None
    return evidence(path, rec, res.tables, marks, scan_previews=scan_previews)


def company_recs(wp, period):
    return R._co_records(wp, period) if wp else []


def _contacts(mst, wp, period):
    # 정정본 한 명만 골라도 같은 달의 다른 명세서와 명부 행이 겹치는지 확인한다.
    all_rows = (r for _, r in company_recs(wp, period) if r.status != Status.EXCLUDED)
    return delivery.roster_contacts(all_rows, mst.profile["roster"])


def _complete_net(rows):
    from jober_payroll.comparison import repeated_rows
    if not rows or any(not r.net or r.net.value is None for r in rows) or repeated_rows(rows):
        return None
    return sum((r.net.value for r in rows), Decimal(0))


def _period_amount(s):
    if s.get("scope"):
        return "파일 선택 필요"
    if s["repeated"]:
        return "중복 확인 필요"
    if not s["ok"] and not s["hold"]:
        return "대상 없음"
    return "금액 확인" if s["missing"] else AS.won(s["net"]) + "원"


def _compare_link(wp, period):
    return {"href": url_for("co_files", wp=wp, period=period, _anchor="overlap"), "label": "자료함에서 대조하기"}


def _scope_link(wp, period):
    return {"href": url_for("mobile.resolve_scope", wp=wp, period=period), "label": "두 파일의 직원 비교", "big": True}


def _roster_link(period):
    return {"href": url_for("mobile.roster_page", period=period), "label": "직원 명부 확인", "big": True}


@bp.route("/m/scope/<company:wp>/<period>", methods=["GET", "POST"])
def resolve_scope(wp, period):
    """목록에 함께 보이는 두 원본에서 이번 달에 사용할 범위를 고른다. 보내는 동작은 별도다."""
    R._ensure()
    mst = M()
    source = "pc" if request.args.get("source") == "pc" else "mobile"
    home = url_for("co_home", wp=wp, period=period) if source == "pc" else url_for("mobile.home", p=period)
    if request.method == "POST":
        R.load_all()
    case = R.STATE.get("file_scope", {}).get((wp, period))
    if not case:
        if request.method == "GET":
            return redirect(home)
        return render_template("message.html", title="이미 결정했거나 파일이 바뀌었어요",
                               body="자료함에서 현재 대장을 확인해 주세요."), 409
    old, new = case["old"], case["new"]
    allow_add = case["separate"] and not mst.data.get("corrections", {}).get(period)
    def show(error="", status=200):
        return render_template("file_scope.html", case=case, home=home, allow_add=allow_add, error=error), status
    if request.method == "GET":
        return show()
    if (request.form.get("revision") != case["revision"]
            or not all(_mobile_owned(mst, f.file) for f in [*old, new])):
        return show("파일이나 검토 내용이 달라졌어요. 변경된 명단을 다시 확인해 주세요.", 409)
    choice = request.form.get("choice")
    names = {"keep": "기존 파일 유지", "add": "추가 자료로 반영", "replace": "전체 수정본으로 교체"}
    if (choice not in names or (choice == "add" and not allow_add)
            or (choice == "replace" and (len(old) != 1 or request.form.get("confirmed") != "yes"))):
        return show("직원 범위와 선택한 파일을 다시 확인해 주세요.", 400)
    snap = snapshot(wp, period, R._key("upload", old[0].file)) if choice == "replace" else None
    archive = new if choice == "keep" else old[0] if choice == "replace" else None
    pending = R.STORE.data["file_scope"]
    moved = False
    try:
        if archive:
            dest = os.path.join(R.OUT, "mobile", "versions", archive.file)
            src = os.path.join(R.UPLOADS, archive.file)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.exists(dest):
                return show("같은 이름으로 보관된 원본이 있어 중단했어요. 자료함에서 확인해 주세요.", 409)
            os.rename(src, dest)
            moved = True
        R.STORE.data["file_scope"] = [x for x in pending if x != case["entry"]]
        R.STORE._save()
        R.load_all()
    except OSError:
        R.STORE.data["file_scope"] = pending
        if moved:
            os.rename(dest, src)
        R.STORE._save()
        R.load_all()
        return show("파일을 보관하지 못했어요. 열려 있는 엑셀을 닫고 다시 시도해 주세요.", 409)
    if choice == "replace":
        for entry in mst.data["mails"]:
            if entry["file"] == new.file:
                entry["revision_of"] = old[0].file
        rev = compare_versions(mst, wp, period, snap, old[0].file, new.file)
        revision_card(mst, rev)
    R.STORE.log({"event": "급여대장 범위 확인", "file": new.file, "sha": new.sha, "workplace": wp,
                 "period": period, "by": R.reviewer(), "reason": names[choice], "originals": [x.file for x in old]})
    if mst.profile.get("company") == wp:
        mst.say(f"{month_label(period)} · {names[choice]}. 명세서를 보내지는 않았어요.")
        review_period(mst, wp, period)
    mst.save()
    return redirect(home)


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
    if s["scope"]:
        mst.data["scheduled"].pop(period, None)
        mst.say(f"{ml}에 온 파일의 직원 범위가 달라요. 기존 파일을 보관하고 발송을 멈췄어요.",
                link=_scope_link(wp, period), kind="scope")
        return
    if s["repeated"]:
        mst.data["scheduled"].pop(period, None)
        mst.say(f"{ml} 급여 내역 {s['repeated']}건이 겹쳐요. 중복 여부를 확인할 때까지 발송을 멈췄어요.",
                link=_compare_link(wp, period))
        return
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
        info = R._draft_info(locked[0], wp, period)
        args = dict(key=locked[0], wp=wp, period=period, revision=info["revision"])
        buttons = [chip("세무사 확정본 맞아요", "final_ok", dark=True, **args)]
        if not info["asked"]:
            buttons.append(chip("사무소에 확정본 요청", "final_ask", **args))
        waiting_for_office = "사무소에 확인을 요청했어요 (모의). 회신을 확인해 주세요." if info["asked"] else "세무사 확인 전 자료일 수 있어 발송을 멈췄어요."
        signal = res.signals[0]
        mst.say(f"{ml} ‘{res.file}’에서 ‘{signal['text']}’ 문구를 찾았어요. [{signal['loc']}] {waiting_for_office} "
                + info["scope"], buttons, kind="lock")
        return
    if not hold and alerts:
        mst.data["scheduled"].pop(period, None)
        if all(x["state"] == "asked" for x in alerts):
            mst.say(f"{ml} 명세서 {len(ok)}명은 확인됐어요. 작성처에 물어본 {len(alerts)}건의 답을 기다리는 중이에요. 수정본이 오면 이어서 볼게요.")
        else:
            mst.say(f"{ml} 명세서 {len(ok)}명은 확인됐어요. 평소와 다른 점 {len(alerts)}가지를 사장님이 먼저 봐 주시면 보낼 수 있어요.")
        return
    if not hold:
        mst.data["scheduled"].pop(period, None)
        if mst.data.get("corrections", {}).get(period):
            return
        if not ok:
            mst.say(f"{ml}에는 보낼 명세서가 없어요.")
            return
        done = delivery.completed(R.read_log())
        remaining = sum(delivery.version(r) not in done for r in ok)
        if not remaining:
            mst.say(f"{ml} 명세서 {len(ok)}명은 이미 보냈어요.")
            return
        if mst.stage == "ready" and _missing_contacts(mst, wp, period, ok):
            mst.say(f"{ml} 직원 명부에서 이름과 생년월일, 연락처를 확인해 주세요.", link=_roster_link(period))
            return
        pay = ", ".join(s["dates"]) or "미정"
        mst.data["scheduled"][period] = {"wp": wp, "at": AS._now(), "pay_date": pay}
        progress = f"미발송 {remaining}명" if remaining < len(ok) else "새로 확인할 내용이 없어요"
        mst.say(f"{ml} 명세서 {len(ok)}명, {progress}. 실지급 합계 {AS.won(s['net'])}원 · 지급일 {pay}.\n"
                "발송 대상과 시간을 확인해 주세요. 사장님이 누르기 전에는 나가지 않아요.",
                kind="schedule", link={"href": f"/m/confirm/{period}", "label": "발송 대상 확인"})
        return
    mst.data["scheduled"].pop(period, None)
    if not ok and s["missing"] == len(hold):
        mst.say(f"{ml} 실지급액이 들어 있는 원본을 먼저 확인해 주세요. 금액이 비어 있어 명세서 발송을 보류했어요.")
    elif not ok:
        mst.say(f"{ml} 급여 대상 {len(hold)}명 모두 확인할 내용이 있어요.")
    else:
        mst.say(f"{ml} 급여 대상 {len(ok) + len(hold)}명 중 {len(ok)}명은 확정했고, {len(hold)}명은 확인이 필요해요.")
    groups = [] if _single_net(hold) else _office_groups(mst, period, hold)
    if groups:
        mst.say(f"작성처에 확인할 내용은 {len(groups)}가지로 묶었어요.",
                link={"href": url_for("mobile.home", p=period) + "#office-" + period, "label": "월별 문의 보기"},
                kind="alert")
    if not ask_next(mst, wp, period, recs, bundled=bool(groups)) and not alerts and not groups:
        mst.say(f"{ml} 남은 확인은 작성처 답변을 기다리는 중이에요. 수정본이 오면 이어서 볼게요.")


def _check_numbers(r, q):
    """검산이 안 맞아 보류한 질문이면 원본 숫자로 한 줄 더 (사장님이 무엇이 틀렸는지 바로 보게). 숫자는 엔진 검산 결과 그대로."""
    for c in r.checks:
        if c.ok is False and c.name.startswith("지급총액 − 공제총액") and "실지급액과 다름" in q:
            m = __import__("re").match(r"([\d,.-]+) − ([\d,.-]+) = ([\d,.-]+) / 원본 ([\d,.-]+)", c.detail)
            if m:
                gap = ""
                if all(re.fullmatch(r"-?\d+(?:,\d{3})*", v) for v in m.group(3, 4)):
                    calc, original = (int(v.replace(",", "")) for v in m.group(3, 4))
                    gap = f" 원본이 {abs(original - calc):,}원 더 {'많아요' if original > calc else '적어요'}."
                return (f"\n계산하면 지급 {m.group(1)} − 공제 {m.group(2)} = {m.group(3)}원인데, "
                        f"급여대장 실지급액 칸은 {m.group(4)}원이에요." + gap)
            return f"\n({c.detail})"
    return ""


def _review_choice(rec):
    """한 번의 선택이 같은 열의 여러 행에 적용될 수 있어 월 전체를 대조한다."""
    wp, period = rec.workplace, R._pkey(rec)
    versions = sorted((r.record_id, R._review_revision(r)) for _, r in company_recs(wp, period))
    return dict(wp=wp, period=period, rid=rec.record_id, revision=AR.digest(versions))


def _current_choice(mst, action, args):
    hit = R.STATE["index"].get(args.get("rid"))
    if not hit:
        return False
    rec = hit[1]
    wp, period = rec.workplace, R._pkey(rec)
    if (wp != mst.profile.get("company") or rec.status != Status.REVIEW
            or any(args.get(k) != v for k, v in _review_choice(rec).items())):
        return False
    summary = R._summary(company_recs(wp, period))
    if summary["scope"] or summary["repeated"] or R._locked_files(R._co_files(wp, period)):
        return False
    if action in _CALC_ACTIONS:
        if period in mst.data["sent"]:
            return False
        group = _calc_group(period, company_recs(wp, period),
                            {x.get("rid") for x in open_alerts(mst, period)}, mst.data.get("asked", {}))
        return bool(group) and args.get("rids") == [r.record_id for r in group]
    if action == "reply_pick":
        latest = next((r for r in reversed(mst.data.get("replies", [])) if r["key"] == args["key"]), None)
        return latest is not None and args.get("reply") == AR.digest(latest)
    return True


def _save_review(rec, **data):
    response = _internal(f"/review/{rec.record_id}/act", dict(data, revision=R._review_revision(rec)))
    return response.status_code == 302 and "k=err" not in response.location


def ask_next(mst, wp, period, recs, bundled=False):
    """보류 하나를 골라 질문. 같은 '처음 보는 열'은 여러 직원이라도 한 번만 묻는다."""
    carded = {x.get("rid") for x in open_alerts(mst, period)}          # 특이점 카드로 이미 묻는 행
    asked = mst.data.get("asked", {})
    if calc_card(mst, wp, period, recs, carded, asked):
        return True
    for _, r in recs:
        if r.status != Status.REVIEW or r.record_id in carded:
            continue
        qs = [q for q in r.questions if _asked_key(period, r, q) not in asked
              and not (bundled and (MI.office_question(r, q) or R.RV.classify(q).code == "block_layout"))]
        if not qs:
            continue
        cands = R.candidates_for(r)
        for q, e in cands.items():
            if q not in qs:
                continue
            top = next((c for c in e["cands"] if c.get("number")), e["cands"][0] if e["cands"] else None)
            raw = e["raw"]
            n = sum(1 for _, x in recs if any(v["raw"] == raw for v in R.candidates_for(x).values()))
            why = ""
            if top:
                rs = [t for t, _ in top.get("reasons", [])]
                why = " 숫자로 계산해 보면 원본 금액과 딱 맞아요." if "숫자" in rs else " 이름이 비슷해요(숫자로는 확인 못 함)."
            chips = []
            if top:
                choice = dict(_review_choice(r), item=e["item_key"], std=top["code"], raw=raw)
                chips.append(chip(f"{top['code']} · 다음 달부터 자동", "pick_std", rule="on", dark=True, **choice))
                chips.append(chip(f"이번 달만 {top['code']}", "pick_std", rule="", **choice))
            chips.append(chip("사무소에 물어보기", "ask_office", rid=r.record_id, code="inferred_pay", raw=raw))
            mst.say(f"처음 보는 열 ‘{raw}’ ({n}명)이 있어요. " + (f"{top['code']}(으)로 보면 될까요?" if top else "어떤 항목인지 모르겠어요.") + why,
                    chips, kind="question", link={"href": f"/m/row/{r.record_id}", "label": "원본 한 줄 보기"})
            return True
        q = qs[0]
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


_CALC_ACTIONS = {"send_anyway", "ask_office_many"}


def _calc_group(period, recs, carded, asked):
    return [r for _, r in recs if _calc_only(r) and r.record_id not in carded
            and not any(_asked_key(period, r, q) in asked for q in r.questions)]


def calc_card(mst, wp, period, recs, carded=(), asked=None):
    """계산 근거만 빠진 직원들을 한 번에 보여 주고 월 전체의 상태를 함께 기록한다."""
    group = _calc_group(period, recs, carded, asked or {})
    if not group:
        return False
    args = dict(_review_choice(group[0]), rids=[r.record_id for r in group])
    topics = list(dict.fromkeys(R.RV.classify(q).label for r in group for q in r.questions))
    lines = []                                    # 누가 얼마 (원본 위치) — 사장님이 원본과 대조할 수 있게
    for r in group:
        for i in r.pay_items():
            if i.amount.value and any(q.startswith(f"{i.name_raw} ") for q in r.questions):
                loc = MI._loc(i.amount.source)
                lines.append(f"· {r.employee.name}{f'({r.employee.emp_no})' if r.employee.emp_no else ''} "
                             f"{i.name_raw} {AS.won(i.amount.value)}원" + (f" — {loc}" if loc else ""))
    names = ", ".join(r.employee.name for r in group[:5]) + (f" 외 {len(group)-5}명" if len(group)>5 else "")
    detail = "\n".join(lines[:12]) + (f"\n· 외 {len(lines)-12}건" if len(lines)>12 else "") if lines else names
    m = mst.say(f"{month_label(period)} · {len(group)}명 계산 근거 확인\n"
                f"금액 합계는 맞아요. 세무사에게 다음 항목을 확인해 주세요.\n{' · '.join(topics)}\n"
                f"{detail}\n\n⚠️ {CALC_WARN}\n여기서 계속해도 바로 발송되지 않아요.",
                [chip("세무사에게 묻기", "ask_office_many", **args, dark=True),
                 chip("계산방법 없이 계속", "send_anyway", **args)], kind="question")
    m["why"] = CALC_WHY
    return True


def _resolve_calc(mst, action, args):
    """같은 종류의 수당이 여럿이면 질문별로 처리하고, 실제 반영된 결과만 안내한다."""
    if not _current_choice(mst, action, args):
        mst.say("검토할 급여대장이 바뀌었어요. 최신 자료에서 다시 확인해 주세요.")
        return
    wp, period = args["wp"], args["period"]
    ask = action == "ask_office_many"
    done = 0
    for rid in args["rids"]:
        key, original = R.STATE["index"][rid]
        by_code = {}
        for q in original.questions:
            by_code.setdefault(R.RV.classify(q).code, []).append(q)
        if ask:
            to, _ = OF.recipient(R.STORE, wp, R.STATE["results"][key].origin)
            office = to["name"] if to else ""
        saved = True
        for code, questions in by_code.items():
            for q in questions[:1] if ask else questions:
                hit = R.STATE["index"].get(rid)
                if (not hit or hit[1].file_sha != original.file_sha or hit[1].workplace != wp
                        or R._pkey(hit[1]) != period or not _calc_only(hit[1]) or q not in hit[1].questions):
                    saved = False
                    break
                if ask:
                    saved = _save_review(hit[1], op="escalate", code=code, reason="모바일 비서에서 계산 근거 문의")
                else:
                    saved = _save_review(hit[1], op="ack", code=code, question=q,
                                         reason="사장님이 누락 경고를 보고 계산방법 없이 계속하기로 선택")
                if not saved:
                    break
            if not saved:
                break
            if ask:
                for q in questions:
                    mst.data.setdefault("asked", {})[_asked_key(period, original, q)] = dict(
                        period=period, name=original.employee.name, birth=original.employee.birth or "",
                        q=q, raw="", at=AS._now(), to=office, file=original.file)
                R.STORE.record_inquiry(original.file, wp, "이메일", len(questions), "모바일 비서",
                                       f"[{original.employee.name}] " + "\n".join(questions),
                                       kind="보류 사유", to=office)
        current = R.STATE["index"].get(rid)
        if not saved or not current or (not ask and current[1].status != Status.CONFIRMED):
            break
        done += 1
    total = len(args["rids"])
    if done != total:
        mst.say(f"{total}명 중 {done}명까지 처리했어요. 남은 항목은 직원별로 다시 확인해 주세요. "
                "직원에게 발송된 명세서는 없어요.")
    elif ask:
        mst.say(f"{done}명의 계산 근거 문의를 기록했어요. 실제 메일은 보내지 않았어요. "
                "답변을 확인하기 전까지 이 직원들의 명세서는 보류돼요.")
    else:
        mst.say(f"{done}명은 계산방법 없이 계속하도록 기록했어요. 아직 직원에게 발송하지 않았어요. "
                "명세서 아래에 계산방법이 빠진 사유를 표시해요.")
    if not ask or done != total:
        review_period(mst, wp, period, fresh_mail=False)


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
                [chip("매달 주는 고정 수당이에요", "annual_fixed", item=f"지급:{it.name_raw}", dark=True, **_review_choice(rec)),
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
    """동명이인과 식별 정보 충돌을 먼저 확인한 뒤 유일한 검토 행에만 답장을 연결한다."""
    wp = mst.profile.get("company")
    if not wp or a.get("wp", wp) != wp:
        return None
    original = Employee(a["name"], a.get("birth"), a.get("emp_no"))
    matches = []
    for _, r in company_recs(wp, a["period"]):
        if r.status == Status.EXCLUDED or r.employee.name != original.name:
            continue
        match = identity_fields(original, r.employee, a["period"])
        if match in {"conflict", "unknown"}:
            return None
        if match == "same":
            matches.append(r)
    if len(matches) != 1:
        return None
    rec = matches[0]
    if (rec.status == Status.REVIEW and a["q"] in rec.questions
            and _asked_key(a["period"], rec, a["q"]) == key):
        return rec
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
    choice = dict(_review_choice(rec), key=key, reply=AR.digest(mst.data["replies"][-1]))
    chips = [chip(("맞아요 · " if c == guess else "") + lab, "reply_pick", pick=c, dark=c == guess, **choice)
             for c, lab, _ in order]
    m = mst.say(head, chips, kind="reply", link={"href": f"/m/row/{rec.record_id}", "label": "원본 한 줄 보기"})
    m["why"] = ("답장은 원본 칸이 아니라 사람이 쓴 말이라 비서가 잘못 읽을 수 있어요. 담당자님이 고른 답이 명세서를 확정하는 근거로 "
                "답장 원문과 함께 기록돼요.")


def month_label(p):
    return AS.month_label(p)


def chip(label, action, dark=False, **args):
    return {"label": label, "action": action, "args": args, "dark": dark}


def _vkey(period, e):
    if e.birth and e.emp_no:
        return f"{period}|{e.name}|{e.birth}|{e.emp_no}"
    return f"{period}|{e.name}|{e.birth or e.emp_no or ''}"


def _notice(mst, rec, kind, phone=None):
    """정정 안내와 최초 발송 모두 같은 식별 정보와 명세서 버전을 남긴다."""
    token = mst.alimtalk(rec.record_id, rec.employee.name, rec.period, kind)
    mst.data["alimtalk"][token].update(
        version=delivery.version(rec), person=_vkey(rec.period, rec.employee),
        workplace=rec.workplace, identity=list(rec.employee.key(rec.workplace)),
        pay_date=rec.pay_date, phone=phone)
    return token


def _owns_dispute(mst, d, rec):
    """행 번호는 수정본에서 재사용될 수 있다. 최초 알림톡의 직원만 본인의 문의를 본다."""
    original = mst.data["alimtalk"].get(d["token"], {})
    return (d["period"] == rec.period == original.get("period")
            and rec.workplace == original.get("workplace")
            and original.get("identity") == list(rec.employee.key(rec.workplace))
            and bool(rec.employee.birth or rec.employee.emp_no))


def mock_send(mst, wp, period, kind="명세서", only=None):
    """모의 발송. 직원별로 '어느 판(파일 지문)을 보냈는지' 남기고, 같은 판을 같은 사람에게 두 번 보내지 않는다.
    only: 정정본처럼 일부 직원만 보낼 때 그 직원 키(_vkey) 집합."""
    recs, reason = _recipients(mst, wp, period, only)
    if reason:
        return 0
    history = R.send_history()
    done = delivery.completed(history.rows)
    dup = [r for r in recs if delivery.version(r) in done]
    recs = [r for r in recs if r not in dup]
    contacts = _contacts(mst, wp, period)
    now = AS._now()
    with history.batch() as entries:
        for r in recs:
            entries.append({"at": now, "record_id": r.record_id, "file": r.file, "sha": r.file_sha, "workplace": r.workplace,
                            "period": r.period, "name": r.employee.name, "birth": r.employee.birth,
                            "channel": "카카오 알림톡", "net": format(r.net.value, "f") if r.net else None, "kind": kind,
                            "version": delivery.version(r), "result": "모의 발송 완료 (실제 전송 없음)",
                            "contact": contacts[r.record_id].phone,
                            "by": "모바일 비서", "confirmed_by": r.confirmed_by})
    # 이력 저장이 끝나기 전에는 직원 링크나 발송 완료 표시를 만들지 않는다.
    sv = mst.data.setdefault("sent_versions", {})
    for r, entry in zip(recs, entries):
        _notice(mst, r, kind, entry["contact"])
        sv[_vkey(period, r.employee)] = {"sha": r.file_sha, "file": r.file, "at": now, "kind": kind, "net": entry["net"]}
    if only is None:
        mst.data["sent"][period] = {"at": now, "n": len(recs) + len(dup), "dup": len(dup)}
    else:
        mst.data["sent"].setdefault(period, {"at": now, "n": 0})["fixed_at"] = now
        mst.data.get("corrections", {}).pop(period, None)
        for d in mst.data.get("disputes", []):     # 수정본으로 바뀐 이의제기 건: 그 직원에게 정정본이 나가면 '정정 완료'
            if d.get("revised") and d["status"] != "정정 완료" and any(_owns_dispute(mst, d, r) for r in recs):
                d["status"] = "정정 완료"
                d["history"].append({"at": now, "what": "정정본 발송 (모의)"})
    mst.data["scheduled"].pop(period, None)
    _close_send_msgs(mst, period)
    return len(recs)


def _clock_time(t):
    return isinstance(t, str) and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", t) is not None


def _next_9am(mst, pay_date=None):
    """지급일에 설정한 시각. 지급일이 이미 지났으면 다음 시각. 잘못된 설정으로는 예약하지 않는다."""
    clock = mst.profile.get("send_time", "09:00")
    if not _clock_time(clock):
        return None
    hh, mm = clock.split(":")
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
    if not when:
        return ""
    date = _reservation_date(when)
    if date is None:
        return "예약 시각 확인 필요"
    part = "오전" if date.hour < 12 else "오후"
    minute = f" {date.minute:02d}분" if date.minute else ""
    return f"{date.month}/{date.day} {part} {date.hour % 12 or 12}시{minute}"


def _reservation_date(when):
    try:
        return dt.datetime.strptime(when, "%Y-%m-%dT%H:%M")
    except (TypeError, ValueError):
        return None


def _close_merged(mst, period, rid):
    for x in mst.data.get("alerts", {}).get(period, {}).get("items", []):
        if x.get("merged") == rid:
            x["state"] = "ok"


def _missing_contacts(mst, wp, period, recs):
    contacts = _contacts(mst, wp, period)
    sent = delivery.completed(R.read_log())
    return sum(bool(contacts[r.record_id].issue) and delivery.version(r) not in sent for r in recs)


def _recipients(mst, wp, period, only=None):
    """명세서 대상만 추려 발송 직전 인원, 식별 근거, 번호를 다시 확인한다."""
    recs = [r for _, r in company_recs(wp, period) if r.status != Status.EXCLUDED
            and (only is None or _vkey(period, r.employee) in only)]
    people = {_vkey(period, r.employee) for r in recs}
    reason = ""
    if R.send_history().problem:
        reason = R.send_history().problem
    elif (wp, period) in R.STATE.get("file_scope", {}):
        reason = "같은 달에 온 파일의 직원 범위를 먼저 확인해 주세요."
    elif not recs or (only is not None and people != set(only)):
        reason = "보낼 직원을 찾지 못했어요. 급여대장과 귀속월을 확인해 주세요."
    elif any(R._repeated(r) for r in recs):
        reason = "같은 급여 내역이 중복됐을 수 있어요. 자료함에서 원본을 대조해 주세요."
    elif len(people) != len(recs):
        reason = "같은 직원으로 보이는 행이 두 개 이상 있어요. PC 자료함에서 중복 파일이나 동명이인을 확인해 주세요."
    elif _missing_contacts(mst, wp, period, recs):
        reason = "직원과 번호를 한 명씩 연결할 수 없어요. 표시된 직원의 이름, 생년월일이나 사번, 휴대폰 번호를 확인해 주세요."
    elif any(r.status != Status.CONFIRMED for r in recs) or R._locked_files(R._co_files(wp, period)):
        reason = "급여대장에 확인할 내용이 남아 있어요. 홈에서 먼저 확인해 주세요."
    elif any(x.get("kind") == "unread" for x in open_alerts(mst, period)):
        reason = "읽지 못한 파일이 있어요. 수정본인지 확인할 때까지 발송을 멈췄어요."
    elif not only and open_alerts(mst, period):
        reason = "평소와 다른 점이 있어요. 홈에서 먼저 확인해 주세요."
    return recs, reason


def _batch(mst, recs):
    # 예약 후 같은 파일에서 직접 금액·연락처만 고친 경우도 다시 확인한다.
    return hashlib.sha256(json.dumps([sorted((r.file_sha, delivery.version(r)) for r in recs),
                                     mst.profile["roster"]], sort_keys=True).encode()).hexdigest()


def _confirmation(batch, action, pending, corr, reserved, when):
    """확인한 화면과 같은 발송 종류·미발송 대상·예약 시각일 때만 단추를 처리한다."""
    shown = [batch, action, sorted(delivery.version(r) for r in pending),
             bool(corr), reserved, when if action == "reserve" else None]
    return hashlib.sha256(json.dumps(shown, sort_keys=True).encode()).hexdigest()


def fire_reservations(mst, force=False):
    """사람이 예약한 발송만 그 시각에 보낸다. 보내기 직전에 다시 본다: 확인할 게 생겼거나 파일이 바뀌었으면 보내지 않고 예약을 푼다."""
    out = 0
    for p, rv in list(mst.data.get("reserved", {}).items()):
        when = _reservation_date(rv.get("when")) if isinstance(rv, dict) else None
        if (when is None or not rv.get("wp") or rv["wp"] != mst.profile.get("company")
                or not AS.valid_period(p)):
            mst.data["reserved"].pop(p)
            mst.say("예약 정보를 확인할 수 없어 발송을 멈췄어요. 회사와 귀속월, 시각을 확인한 뒤 다시 예약해 주세요.")
            continue
        if not force and dt.datetime.now() < when:
            continue
        recs, blocked = _recipients(mst, rv["wp"], p)
        changed = _batch(mst, recs) != rv.get("batch")
        mst.data["reserved"].pop(p)
        if changed or blocked:
            why = "예약한 뒤 급여대장이나 연락처가 바뀌었어요." if changed else blocked
            mst.say(f"{month_label(p)} 예약 발송을 멈췄어요. {why}",
                    link={"href": f"/m/confirm/{p}", "label": "발송 대상 확인"})
            continue
        done = delivery.completed(R.read_log())
        if all(delivery.version(r) in done for r in recs):
            mst.say(f"{month_label(p)} 명세서는 모두 발송돼서 예약을 해제했어요. 다시 보내지 않았어요.")
            continue
        try:
            n = mock_send(mst, rv["wp"], p)
        except R.HistoryError as exc:
            mst.say(f"{month_label(p)} 예약 발송을 멈췄어요. {exc}",
                    link={"href": f"/m/confirm/{p}", "label": "발송 대상 확인"})
            continue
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
    # PC에 앞선 달 자료가 있어도, 방금 비서로 받은 급여대장과 첫 화면의 달을 맞춘다.
    active = [m["period"] for m in mst.data["mails"] if m["company"] == wp and m["period"] in ps]
    return max(active or [p for p in ps if p != "미상"] or ps, default=None)


def hero(mst, focus=None):
    """달 카드(기본은 이번 달): 금액·인원·언제 나가는지·누를 버튼. 지난 달을 누르면 그 달이 같은 모양으로 크게 뜬다."""
    wp, cur = mst.profile.get("company"), current_period(mst)
    p = focus or cur
    if not p:
        return None
    recs = company_recs(wp, p)
    s = R._summary(recs)
    n = len(s["ok"]) + len(s["hold"])
    pay = s["dates"][0] if len(s["dates"]) == 1 else None
    finished = delivery.completed(R.read_log())
    sent_n = sum(delivery.version(r) in finished for r in s["ok"])
    sent, sch = mst.data["sent"].get(p), mst.data["scheduled"].get(p)
    locked = R._locked_files(R._co_files(wp, p))
    amount = AS.won(s["net"]) + "원" if s["missing"] < n else "금액 확인 필요" if n else "대상 없음"
    h = {"period": p, "year": p[:4], "label": month_label(p), "n": n, "amount": amount, "pay": pay,
         "wp": wp, "buttons": [], "focus": p != cur, "missing": s["missing"], "sent_n": sent_n,
         "review": bool(s["hold"] or locked)}
    if s["scope"]:
        choice = s["scope"]
        h.update(tone="orange", scope=True, amount="파일 선택 필요", missing=0,
                 state=f"기존 {choice['prior_count']}명 · 새 파일 {len(choice['new'].records)}명. 선택 전까지 보내지 않아요.",
                 link=_scope_link(wp, p))
        return h
    if s["repeated"]:
        h.update(tone="orange", repeated=True, amount=_period_amount(s), missing=0,
                 state=f"급여 내역 {s['repeated']}건이 겹쳐요. 대조하기 전에는 보내지 않아요.",
                 link=_compare_link(wp, p))
        return h
    if R.send_history().problem:
        h.update(tone="orange", state="발송 이력 확인이 필요해요. 중복 방지를 위해 발송을 잠시 멈췄어요.",
                 link={"href": url_for("sent", wp=wp, period=p), "label": "발송 이력 확인"})
        return h
    if sent and (sent_n == n or mst.data.get("corrections", {}).get(p)):
        history = mst.data.get("revisions", {}).get(p, [])
        if history and history[-1].get("wp", wp) == wp and not mst.data.get("corrections", {}).get(p):
            h["diff"] = url_for("mobile.diff", period=p)
        h.update(tone="mint", state=f"명세서 {sent_n}명 발송 완료 · {sent['at'][5:10].replace('-', '/')}",
                 link={"href": url_for("mobile.employee_list", period=p), "label": "받은 알림톡 보기"})
        if mst.data.get("corrections", {}).get(p):
            h.update(tone="orange", state=f"수정본이 와서 {len(mst.data['corrections'][p])}명 정정본을 준비했어요",
                     link={"href": f"/m/confirm/{p}", "label": "정정본 보낼 사람 확인", "big": True})
    elif n and sent_n == n:
        h.update(tone="mint", state=f"명세서 {n}명 발송 완료",
                 link={"href": url_for("sent", wp=wp, period=p), "label": "발송 이력 보기"})
    elif mst.data.get("reserved", {}).get(p):
        rv = mst.data["reserved"][p]
        prefix = f"{sent_n}명 발송 완료 · 남은 직원 {n - sent_n}명" if sent_n else f"직원 {n}명"
        h.update(tone="lime", state=f"{prefix} · {_when_label(rv['when'])} 알림톡 예약",
                 link={"href": f"/m/confirm/{p}", "label": "예약 보기"})
        h["buttons"] = [chip("예약 취소", "stop", wp=wp, period=p, revision=_reservation_id(rv))]
    elif not n:
        h.update(tone="gray", state="이번 달은 명세서 발송 대상이 없어요")
    elif sch and not locked and not s["hold"] and not open_alerts(mst, p):
        when = f"{pay[5:7].lstrip('0')}/{pay[8:10].lstrip('0')}" if pay else "여러 날짜" if s["dates"] else "미정"
        h.update(tone="lime", state=f"새로 확인할 내용이 없어요 · 지급일 {when}",
                 link={"href": f"/m/confirm/{p}", "label": "발송 대상 확인", "big": True})
    elif locked:
        h.update(tone="orange", state="세무사 확인 전 자료라 기다리는 중")
    elif s["hold"]:
        h.update(tone="lavender", state=f"확인할 것 {len(s['hold'])}명")
    elif open_alerts(mst, p) and all(x["state"] == "asked" for x in open_alerts(mst, p)):
        h.update(tone="lavender", state="작성처 답변 대기 · 수정본이 오면 이어서 볼게요")
    elif open_alerts(mst, p) and not s["hold"]:
        h.update(tone="lavender", state="평소와 다른 점 확인 후 보낼 수 있어요")
    elif _sendable(wp, p):
        h.update(tone="lime", state="보낼 준비 됐어요",
                 link={"href": f"/m/confirm/{p}", "label": "발송 대상 확인", "big": True})
    else:
        h.update(tone="gray", state="확인 중")
    if (not mst.data.get("corrections", {}).get(p) and n and not locked and not s["hold"] and not open_alerts(mst, p)
            and sent_n < n and p not in mst.data.get("reserved", {})):
        people, why = _recipients(mst, wp, p)
        if why and "번호" in why:
            need = _missing_contacts(mst, wp, p, people)
            prefix = f"{sent_n}명 발송 완료 · " if sent_n else ""
            h.update(tone="orange", roster=True, state=f"{prefix}{need}명의 연락처를 확인해 주세요.",
                     link=_roster_link(p))
        elif why:
            h.update(tone="orange", state=why,
                     link={"href": url_for("mobile.confirm", period=p), "label": "발송 대상 확인"})
        elif sent_n:
            h.update(state=f"{sent_n}명 발송 완료 · 남은 직원 {n - sent_n}명")
    return h


def _report_items(mst, p):
    wp = mst.profile.get("company")
    if (wp, p) in R.STATE.get("file_scope", {}):
        return []
    items = [x for x in open_alerts(mst, p) if x["state"] == "new" and not _merged_live(mst, x)]
    if items and p in mst.data["sent"]:
        done = delivery.completed(R.read_log())
        if all(delivery.version(r) in done for _, r in company_recs(wp, p) if r.status != Status.EXCLUDED):
            return [x for x in items if x.get("kind") == "unread"]
    return items


def _alert_revision(mst, p, items, mail=None):
    wp = mst.profile.get("company")
    versions = sorted(R._review_revision(r) for _, r in company_recs(wp, p))
    return AR.digest([wp, p, versions, items, mail, offices(mst) if mail else None])


def todos(mst):
    """사장님이 눌러야 하는 것만: 평소와 다른 점·질문·발송 잠금·처리 중 이의제기."""
    cards = []
    choosing = {p for wp, p in R.STATE.get("file_scope", {}) if wp == mst.profile.get("company")}
    for p in sorted(mst.data.get("alerts", {}), reverse=True):     # 평소와 다른 점: 달마다 요약 카드 하나 + 선택지 3개
        if p in choosing:
            continue
        items = _report_items(mst, p)
        if items:
            cards.append({"type": "report", "period": p, "items": items, "revision": _alert_revision(mst, p, items)})
    seen, msgs = set(), []
    for x in reversed(mst.data["messages"]):          # 같은 질문이 여러 번 남았으면 마지막 것만, 지난 판·보낸 달 질문은 빼기
        if choosing and _msg_period(x) in choosing:
            continue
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
    cards += [{"type": "dispute", "d": d, "available": bool(_dispute_record(mst, d))}
              for d in mst.data["disputes"] if d["status"] != "정정 완료" and not d.get("mailed")]
    return cards


def _merged_live(mst, al):
    """질문 카드에 합친 특이점: 그 질문이 아직 열려 있으면 따로 보여 주지 않는다."""
    rid = al.get("merged")
    return bool(rid) and any(m.get("kind") == "question" and not m["used"] and (m.get("link") or {}).get("href", "").endswith(rid)
                             for m in mst.data["messages"])


def _live_q(mst, x):
    if x.get("chips") and x["chips"][0]["action"] in _CALC_ACTIONS:
        c = x["chips"][0]
        return _current_choice(mst, c["action"], c["args"])
    if x.get("kind") == "reply":
        args = x["chips"][0].get("args", {})
        return args.get("key") in mst.data.get("asked", {}) and _current_choice(mst, "reply_pick", args)
    if x.get("kind") == "revision":
        period = _msg_period(x)
        history = mst.data.get("revisions", {}).get(period) or []
        if not history:
            return False
        last = history[-1]
        if last.get("card_id", x["id"]) != x["id"]:
            return False
        return bool(last.get("added") or last.get("removed") or last.get("soft") or not last.get("sent_affected")
                    or mst.data.get("corrections", {}).get(period))
    if x.get("kind") == "lock":
        args = x["chips"][0].get("args", {})
        key, wp, period = args.get("key"), args.get("wp"), args.get("period")
        return (wp == mst.profile.get("company") and key in R._locked_files(R._co_files(wp, period))
                and args.get("revision") == R._draft_info(key, wp, period)["revision"])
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
            if x["state"] == "asked" and (p not in mst.data["sent"] or x.get("kind") == "unread"):
                out.append({"period": p, "title": x["title"], "to": x.get("to") or mst.profile.get("office") or "작성처",
                            "revision": _alert_revision(mst, p, [x]),
                            "at": x.get("asked_at", ""), "rid": x.get("rid"), "code": x["code"]})
    for a in mst.data.get("asked", {}).values():
        out.append({"period": a["period"], "title": f"{a['name']} — {a['q']}", "to": a.get("to") or "작성처", "at": a["at"], "rid": None})
    for d in mst.data["disputes"]:
        if d["status"] != "정정 완료" and d.get("mailed"):
            out.append({"period": d["period"], "title": f"이의제기 #{d['no']} {d['name']} · {d['label']}", "to": d.get("office") or "세무사",
                        "at": d["mailed"], "rid": None, "dispute": d["no"], "available": bool(_dispute_record(mst, d))})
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


def _previous_month(period):
    if not AS.valid_period(period):
        return None
    first = dt.date.fromisoformat(period + "-01")
    return (first - dt.timedelta(days=1)).isoformat()[:7]


def detect_alerts(mst, wp, p):
    """이번 달 급여대장에서 지난달과 다른 점. 각 항목은 근거(사람·항목·금액)를 함께 단다."""
    cur = [r for _, r in company_recs(wp, p) if r.status != Status.EXCLUDED]
    ps = R._companies().get(wp, {}).get("periods", [])
    before = _previous_month(p)
    out = []
    files = [x["file"] for x in mst.data["mails"] if x["period"] == p]
    for x in mst.data["mails"]:
        if x["period"] == p and x["company"] == wp and R._key("upload", x.get("file")) in R.STATE["results"]:
            for c in x.get("pairs") or []:
                if c["same"] is not True:
                    out.append({"code": f"pair:{c['file']}", "title": f"함께 온 {c['file']} 확인이 필요해요",
                                "detail": c["detail"] + " 어떤 자료로 처리할지 작성처에 확인해 주세요."})
    for u in mst.data.get("unread", []):
        if u["period"] == p:
            received = u["at"][5:16].replace("T", " ").replace("-", "/")
            label = f"미확인 첨부 {u['number']} · " if u.get("number") else "미확인 첨부 · "
            out.append({"code": f"unread:{u.get('event') or u['file']}", "kind": "unread", "file": u["file"],
                        "event": u.get("event"), "title": label + u["file"],
                        "detail": f"{received} 수신 · {u['from']}\n급여대장으로 읽지 못했어요. "
                                  "엑셀로 다시 받거나 작성처에 확인해 주세요."})
    if is_yearend(cur, files):
        out.append({"code": "yearend", "title": "연말정산분이 들어 있어요",
                    "detail": "연말정산 결과(환급·추가 납부)가 이번 급여에 반영된 것 같아요. 보관함 ‘연말정산’ 폴더에도 넣어 둘게요."})
    # 사번·생년월일이 모두 없는 행: '새 직원'이라고 묻지 않고, 명세서에 넣을 행인지 한 장으로 묻는다 (엔진 보류 질문과 합침)
    for r in cur:
        if not (r.employee.birth or r.employee.emp_no):
            out.append({"code": f"noid:{r.employee.name}", "kind": "noid", "rid": r.record_id, "pkey": f"{r.employee.name}|",
                        "title": f"‘{r.employee.name}’ 행을 직원 명세서에 포함해야 할지 확인이 필요해요",
                        "detail": "급여대장에는 이름이 있지만 사번과 생년월일이 모두 비어 있어요."})
    if not before or before not in ps:
        return out
    prev = [r for _, r in company_recs(wp, before) if r.status != Status.EXCLUDED]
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
    f1, f0 = fm(p), fm(before)
    if f1 and f0 and not (f1 & f0):
        out.append({"code": f"fmt:{'/'.join(sorted(f1))}", "title": "파일 형식이 평소와 달라요",
                    "detail": f"지난달 {'·'.join(sorted(f0)).upper()} → 이번 달 {'·'.join(sorted(f1)).upper()}. 칸 위치가 달라 잘못 읽힐 수 있어서 금액을 한 번 더 봐 주세요."})
    sd = lambda per: {x["from"] for x in mst.data["mails"] if x["period"] == per and x["company"] == wp and x.get("from")}
    s1, s0 = sd(p), sd(before)
    if s1 and s0 and not (s1 & s0):
        out.append({"code": f"from:{'/'.join(sorted(s1))}", "title": "보낸 곳이 평소와 달라요",
                    "detail": f"지난달 {', '.join(sorted(s0))} → 이번 달 {', '.join(sorted(s1))}."})
    d1 = sorted({r.pay_date for r in cur if r.pay_date})
    d0 = sorted({r.pay_date for r in prev if r.pay_date})
    if len(d1) == len(d0) == 1 and d1[0][8:10] != d0[0][8:10]:
        out.append({"code": "paydate", "title": "지급일이 바뀌었어요", "detail": f"지난달 {d0[0][8:10]}일 → 이번 달 {d1[0][8:10]}일."})
    n1, n0 = _complete_net(cur), _complete_net(prev)
    if n1 is None or n0 is None:
        return out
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
    pct = mst.profile.get("alert_pct", ALERT_PCT_DEFAULT)
    if n0 and abs(n1 - n0) * 100 / n0 >= pct:
        diffs = sorted(((sn.get(k, 0) - sp.get(k, 0), k) for k in set(sn) | set(sp)), key=lambda x: (-abs(x[0]), x[1]))
        where = [f"{k} {'+' if d > 0 else ''}{AS.won(d)}원" for d, k in diffs[:2] if d]
        out.append({"code": "net", "title": f"실지급 합계가 지난달보다 {'+' if n1 > n0 else '−'}{abs(n1 - n0) * 100 / n0:.0f}%",
                    "detail": f"{AS.won(n0)}원 → {AS.won(n1)}원 (기준 {pct}%)" + (" · 바뀐 곳: " + ", ".join(where) if where else "")})
    return out


def refresh_alerts(mst, wp, p, ping=True):
    """메일·파일이 들어올 때 다시 본다. 이미 확인한 것은 확인한 채로 둔다. 새로 생기면 담당자에게 알림톡(모의)."""
    old = mst.data.setdefault("alerts", {}).get(p, {})
    items = detect_alerts(mst, wp, p)
    fresh = AR.combine(old.get("items", []), items)
    mst.data["alerts"][p] = {"items": items, "at": AS._now()}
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


def _single_net(records):
    """한 명의 실지급액만 틀린 달에는 질문 카드에 원본의 산식까지 표시한다."""
    issues = [(r, q) for r in records if r.status == Status.REVIEW for q in r.questions]
    if len(issues) == 1 and R.RV.classify(issues[0][1]).code == "net":
        return issues[0][0].record_id


def _office_groups(mst, period, records):
    if not AS.valid_period(period):
        return []
    asked = mst.data.get("asked", {})
    # 계산방법(시간)만 빠진 직원은 '세무사에게 묻기 / 그냥 보내기' 카드(calc_card) 하나로 묻는다 — 여기서는 빼서 두 번 묻지 않음
    return MI.topics(records, lambda r, q: _asked_key(period, r, q) in asked
                     or (_calc_only(r) and R.RV.classify(q).code in R.RV.WAIVABLE))


def _net_card(cards, rid):
    return next((t for t in cards if t.get("m", {}).get("kind") == "question"
                 and any(c["action"] == "ask_office" and c["args"].get("code") == "net"
                         and c["args"].get("rid") == rid for c in t["m"]["chips"])), None)


def _monthly(mst, period):
    """현재 회사와 귀속월의 자료만 쓴다. 문의 기록이 바뀐 급여표에 따라가지 않도록 검증."""
    wp = mst.profile.get("company")
    if not wp or not AS.valid_period(period):
        return None
    pairs = company_recs(wp, period)
    if not pairs or (wp, period) in R.STATE.get("file_scope", {}) or R._summary(pairs)["repeated"]:
        return None
    R._notice_lines(wp, period, pairs)
    records = [r for _, r in pairs if r.status != Status.EXCLUDED]
    ref = MI.advisory(records)
    # 확정 전 자료도 문의할 수 있다. 파일 단위 발송 잠금은 별도 절차로만 풀린다.
    groups = _office_groups(mst, period, records)
    locked = R._locked_files(R._co_files(wp, period))
    card = dict(type="office", wp=wp, period=period, groups=groups, ref=ref, waiting=False, locked=bool(locked))
    if not groups:
        return card
    tax = [o for o in offices(mst) if o["role"] == "세무사"]
    contact = _period_office(mst, period) or (tax[0] if len(tax) == 1 else {})
    card["office"] = contact or None
    office = contact.get("name") or "급여대장 작성처"
    subject, body = MI.draft(wp, period, office, groups, ref)
    if locked:
        body = body.replace("\n자료", "\n아울러 이 자료가 확정본인지 알려 주세요.\n자료", 1)
    stamp = [wp, period, offices(mst), subject, body, [(r.record_id, R._review_revision(r)) for r in records]]
    revision = hashlib.sha256(json.dumps(stamp, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    previous = mst.data.get("office_months", {}).get(period, {})
    card.update(single=_single_net(records) if not locked else None,
                mail=dict(subject=subject, body=body, office=office, to=contact.get("email", ""), revision=revision),
                file=groups[0]["lines"][0]["origin"][0], revision=revision)
    if previous.get("revision") == revision and previous.get("wp") == wp:
        card.update(waiting=True, at=previous["at"], to=previous["to"], bundle=True,
                    title=f"급여대장 문의 {len(groups)}가지 · 답변 확인 후 직원별 검토")
        card["mail"].update(previous["mail"])
    return card


def tag_offices(mst, cards, waits):
    """할 일·답변 대기 카드에 사무소 꼬리표(이름·역할·색)를 붙인다."""
    for c in cards:
        if c["type"] == "dispute":
            c["office"] = office_of(mst, c["d"].get("office")) or _period_office(mst, c["d"]["period"])
        else:
            per = c.get("period") or next((x for x in [_msg_period(c["m"])] if x), None)
            c["office"] = c.get("office") or (_period_office(mst, per) if per else next((o for o in offices(mst) if o["sender"]), None))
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
    if True:                       # 전용 주소(CC)는 뺐다 — NO_INBOX 참고. 예전 상태 파일에 주소가 남아 있어도 열지 않음
        return redirect(url_for("mobile.home"))
    text = inbox_notice(mst)
    to = next((c.get("email") for c in contacts(mst) if c.get("email")), "")
    phone = next((tel(c.get("phone")) for c in contacts(mst) if len(tel(c.get("phone"))) >= 8), "")
    return render_template("mobile_inbox.html", title="급여대장 받는 주소", addr=P["inbox_addr"], text=text,
                           mailto=f"mailto:{to}?subject={quote('급여대장 받는 주소 안내')}&body={quote(text)}",
                           sms=f"sms:{phone}?&body={quote(text)}", setup=request.args.get("setup") == "1", m=mst.data)


def _missing_company(mst, name):
    """직접 올린 단일 표에서 회사명만 비어 있는 경우에 한해 일괄 지정할 수 있다."""
    if mst.stage != "upload" or mst.profile.get("company") or not _mobile_owned(mst, name):
        return None
    key = R._key("upload", name)
    res = R.STATE["results"].get(key)
    if not res or res.errors or not res.records or len(res.tables) != 1 or pdf_issue(res):
        return None
    periods = {r.period for r in res.records}
    if len(periods) != 1 or not AS.valid_period(res.records[0].period):
        return None
    if any(r.workplace_source or not missing_workplace(r.workplace) for r in res.records):
        return None
    if not any(r.status != Status.EXCLUDED for r in res.records):
        return None
    snapshot = [name, res.sha, [R._review_revision(r) for r in res.records]]
    revision = hashlib.sha256(json.dumps(snapshot, ensure_ascii=False).encode()).hexdigest()
    return dict(key=key, file=name, period=res.records[0].period, revision=revision, result=res)


@bp.route("/m/company/<token>", methods=["GET", "POST"])
def company_setup(token):
    """회사명을 빈칸으로 제시하고 담당자가 확인한 근거를 파일 판본에 남긴다."""
    R._ensure()
    mst = M()
    prompt = mst.data.get("company_prompt") or {}
    back = url_for("mobile.home", _anchor="end")
    if prompt.get("token") != token:
        return redirect(back) if request.method == "GET" else (
            render_template("message.html", title="이전 설정 화면이에요", body="모바일 비서에서 현재 파일을 다시 확인해 주세요."), 409)
    R.load_all()
    case = _missing_company(mst, prompt["file"])
    if (not case or prompt["revision"] != case["revision"]
            or request.method == "POST" and request.form.getlist("revision") != [case["revision"]]):
        return render_template("message.html", title="파일이나 검토 내용이 달라졌어요",
                               body="사업장명을 저장하지 않았어요. 모바일 비서에서 파일을 다시 올려 주세요."), 409
    sources = ("작성처 회신", "거래처 목록", "근로계약서", "사업자등록증")
    def show(msg="", code=200):
        return render_template("mobile_company.html", case=case, back=back, sources=sources, error=msg), code
    if request.method == "GET":
        return show()
    wp = request.form.get("company", "").strip()
    reason = request.form.get("source")
    if (missing_workplace(wp) or wp in {"미상", "미입력", "회사명", "사업장명", "중소기업", "소상공인"}
            or len(wp) > 80 or not re.search(r"[^\W_]", wp) or re.search(r"[\x00-\x1f\x7f]", wp)):
        return show("확인한 사업장명을 80자 이내로 입력해 주세요.", 400)
    if reason not in sources or request.form.get("confirm") != "yes":
        return show("확인한 자료와 파일 전체가 같은 회사인지 확인해 주세요.", 400)
    if R._co_files(wp, case["period"]):
        return show("같은 회사·같은 달의 대장이 이미 있어요. 두 파일이 섞이지 않도록 PC 자료함에서 확인해 주세요.", 409)
    res = case["result"]
    entry = R.STORE.add_action("set_workplace", {"file": res.file, "sha": res.sha}, {"value": wp},
                               R.reviewer(), reason, {"file": res.file, "period": case["period"], "workplace": wp})
    R.load_all()
    rows = R.STATE["results"][case["key"]].records
    if len(rows) != len(res.records) or not all((r.workplace, r.period) == (wp, case["period"]) for r in rows):
        R.STORE.undo_action(entry["id"], R.reviewer())
        R.load_all()
        return show("모든 행에 같은 회사를 적용하지 못해 되돌렸어요. 원본을 다시 확인해 주세요.", 409)
    mst.data.pop("company_prompt", None)
    mst.data["mails"].append({"at": AS._now(), "from": UPLOAD_SENDER, "file": res.file,
                              "company": wp, "period": case["period"], "revision_of": None})
    mst.me(f"{reason}에서 사업장명 ‘{wp}’ 확인")
    _upload_found(mst, wp, case["period"], res.file)
    mst.save()
    return redirect(back)


def _upload_found(mst, wp, period, name):
    """초기 설정 '직접 올리기': 올린 파일에서 회사를 찾으면 연락처 단계로, 못 찾으면 다시 올리게 한다."""
    P = mst.profile
    mst.data.pop("company_prompt", None)
    if not wp:
        if mst.data["mails"] and mst.data["mails"][-1].get("file") == name:
            mst.data["mails"].pop()
        case = _missing_company(mst, name)
        if case:
            token = secrets.token_hex(12)
            mst.data["company_prompt"] = dict(file=name, token=token, revision=case["revision"])
            mst.say(f"‘{name}’에서 {month_label(case['period'])} 급여 내역 {len(case['result'].records)}건을 읽었어요. "
                    "사업장명이 없어 확인이 필요해요.", kind="upload",
                    link={"href": url_for("mobile.company_setup", token=token), "label": "사업장명 확인하고 계속하기"})
            return
        res = R.STATE["results"].get(R._key("upload", name))
        why = upload_issue(res)
        recs = res.records if res and not res.errors else []
        cos = sorted({r.workplace for r in recs if r.workplace and not missing_workplace(r.workplace)})
        months = sorted({r.period for r in recs if r.period and r.period != "미상"})
        if not why and (len(cos) > 1 or len(months) > 1):
            # 여러 회사·여러 달이 든 파일(거래처 모음, 1년치 등) — 모바일 비서는 한 회사·한 달씩. PC 화면은 나눠서 읽는다
            what = " · ".join(x for x in [f"회사 {len(cos)}곳" if len(cos) > 1 else "",
                                          f"{len(months)}개월({month_label(months[0])}~{month_label(months[-1])})" if len(months) > 1 else ""] if x)
            mst.say(f"‘{name}’에서 직원 {len(recs)}건을 읽었는데, {what}이 한 파일에 들어 있어요.\n"
                    "모바일 비서는 한 회사·한 달씩 받아요. 이 파일은 PC 화면에 올리면 회사·달별로 나눠서 확인할 수 있어요.",
                    [chip("시연 파일로 해 보기", "upload_demo"), chip("메일 연결로 바꿀래요", "way_mail")], kind="upload",
                    link={"href": url_for("home_root", pick=1), "label": "PC 화면에서 이 파일 올리기"})
            return
        mst.say(f"‘{name}’ {why}" if why else
                f"‘{name}’에서 직원과 회사·귀속월을 함께 확인하지 못했어요. 회사와 귀속월이 한 가지인 급여대장을 올려 주세요.",
                [chip("시연 파일로 해 보기", "upload_demo"), chip("메일 연결로 바꿀래요", "way_mail")], kind="upload")
        return
    P["company"] = wp
    n = sum(r.status != Status.EXCLUDED for _, r in company_recs(wp, period))
    mst.say(f"급여대장 ‘{name}’을 읽었어요. {wp} · {month_label(period)}분 · 급여 대상 직원 {n}명.")
    ask_contacts(mst)


def _after_contacts(mst):
    if mst.stage == "contacts":
        _ask_roster(mst)


def _ask_roster(mst):
    wp = mst.profile["company"]
    mst.set_stage("roster")
    people = _staff(wp)
    cnt = {}
    for n, _, _ in people:
        cnt[n] = cnt.get(n, 0) + 1
    names = [(f"{n}({b[2:4]}년생)" if b else f"{n}({e})" if e else n) if cnt[n] > 1 else n
             for n, b, e in people]                 # 동명이인: 생년월일, 없으면 사번으로 구분해 보여 준다
    mst.say(f"직원 {len(names)}명을 찾았어요. {' · '.join(names)}\n알림톡 받을 휴대폰 번호가 필요해요.\n"
            "직원 명단 파일을 올리면 이름과 생년월일 또는 사번으로 대조해요. 엑셀·CSV 파일을 끌어다 놓아도 돼요."
            + (" 알림톡은 실제로 보내지 않아요." if real() else ""),
            ([] if real() else [chip("시연용 번호로 채우기", "roster_fill", dark=True)])
            + [chip("번호는 나중에 넣을게요", "roster_fill", blank=True)], kind="roster",
            link={"href": url_for("mobile.roster_page"), "label": "직접 입력 · 명부 엑셀 올리기"})


def _staff(wp):
    return sorted({(r.employee.name, r.employee.birth or "", r.employee.emp_no or "")
                   for _, r in company_recs(wp, None) if r.status != Status.EXCLUDED})


def _roster_ready(mst):
    mst.set_stage("rules")
    rows = mst.profile["roster"]
    count = sum(bool(x.get("phone")) for x in rows)
    summary = (f"{len(rows)}명 연락처를 넣었어요." if count == len(rows) else
               f"{len(rows)}명 중 {count}명 번호를 저장했어요. 빈 번호는 직원 명부에서 채워 주세요.")
    mst.say(summary + "\n마지막으로 보내는 규칙이에요.\n"
            "· 전원 확인되면 발송 대상을 알려 드려요. 마지막 발송은 사장님이 눌러요.\n"
            "· 이상이 있으면 발송을 멈춰요.\n· 직원 이의제기는 사장님이 먼저 받아요.",
            [chip("좋아요", "rules_ok", dark=True)])


def _save_roster_files(mst, files):
    """초기 설정에서만 직원 명단을 대조한다. 원본은 임시 폴더에만 두고 급여대장과 분리한다."""
    import tempfile
    if mst.stage != "roster":
        mst.say("직원 명부에서 현재 정보를 확인한 뒤 명단을 올려 주세요.",
                link={"href": url_for("mobile.roster_page"), "label": "직원 명부"})
        return
    if len(files) != 1 or not files[0].filename.lower().endswith((".xls", ".xlsx", ".xlsm", ".csv")):
        mst.say("직원 명단 엑셀이나 CSV 파일 한 개를 선택해 주세요.", kind="roster")
        return
    f = files[0]
    name = R._safe_name(f.filename)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "roster" + os.path.splitext(name)[1].lower())
        f.save(path)
        roster_from_file(mst, path, name)


def roster_from_file(mst, path, fname):
    P = mst.profile
    wp = P.get("company")
    rows, how = RF.read(path, workplace=wp, period=current_period(mst))
    direct = {"href": url_for("mobile.roster_page"), "label": "번호 확인 · 직접 고치기"}
    if not rows:
        mst.say(f"‘{fname}’에서 직원 명단을 읽지 못했어요. {how}", kind="roster", link=direct)
        return
    people = _staff(wp)
    matched = delivery.matched_rows(people, rows)
    new = []
    for i, (n, b, emp) in enumerate(people):
        x = matched.get(i)
        new.append({"name": n, "birth": b, "emp_no": emp, "phone": x["phone"] if x else "",
                    "src": x["src"] if x else ""})
    P["roster"] = new
    R.STORE.log({"event": "직원 명단 파일로 번호 넣기", "by": "담당자", "workplace": wp,
                 "reason": f"{len(matched)}명 / 급여대장 {len(people)}명"})
    lines = [how, f"급여대장 직원 {len(people)}명 중 {len(matched)}명 번호를 넣었어요."]
    missing = [x["name"] for x in new if not x["phone"]]
    if missing:
        lines.append("번호를 확인할 직원 · " + ", ".join(missing[:8]))
        lines.append("식별 정보나 번호가 맞지 않거나 한 번호가 반복되면 비워 둬요. 직접 고치기에서 확인해 주세요.")
    mst.say("\n".join(lines), [chip("이대로 좋아요", "roster_fill", dark=True, keep=True)], kind="roster", link=direct)


@bp.post("/m/roster/upload")
def roster_upload():
    R._ensure()
    mst = M()
    mst.data["flash"] = len(mst.data["messages"])
    _save_roster_files(mst, [f for f in request.files.getlist("file") if f and f.filename])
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
    batches = Counter((x["at"], x["channel"], x.get("kind")) for x in R._co_sent(wp, p)
                      if not x["result"].startswith("차단"))
    for (at, channel, kind), count in batches.items():
        label = "정정본 " if kind == "정정 안내" else ""
        ev.append((at, f"{label}{channel} {count}명 발송 (모의)"))
    for d in mst.data["disputes"]:
        if d["period"] == p:
            for h in d["history"]:
                ev.append((h["at"], f"이의제기 #{d['no']} {d['name']} · {h['what']}"))
    return sorted(ev)


def _month_status(mst, wp, p, summary, done):
    """PC·모바일을 합쳐 현재 명세서가 실제로 발송 처리된 인원만 센다."""
    if summary.get("scope"):
        return "파일 선택 필요", False
    if summary["repeated"]:
        return "중복 확인", False
    n = len(summary["ok"]) + len(summary["hold"])
    count = sum(delivery.version(r) in done for r in summary["ok"])
    if mst.data.get("corrections", {}).get(p):
        return "정정본 확인", False
    if not n:
        return "대상 없음", False
    if R.send_history().problem:
        return "발송 이력 확인", False
    if count == n:
        return f"발송 완료 · {count}명", True
    if R._locked_files(R._co_files(wp, p)):
        return "확정본 대기", False
    if summary["hold"]:
        return f"확인 {len(summary['hold'])}명", False
    if open_alerts(mst, p):
        return "변동 확인", False
    if p in mst.data.get("reserved", {}):
        return "발송 예약", False
    if count:
        return f"{count}/{n}명 발송", False
    _, reason = _recipients(mst, wp, p)
    return ("명부 확인" if reason else "보낼 준비"), False


def blocks(mst):
    wp = mst.profile.get("company")
    if not wp or wp not in R._companies():
        return []
    out = []
    done = delivery.completed(R.read_log())
    for i, p in enumerate(sorted(R._companies()[wp]["periods"], reverse=True)):
        recs = company_recs(wp, p)
        s = R._summary(recs)
        state, sent = _month_status(mst, wp, p, s, done)
        disp = sum(1 for d in mst.data["disputes"] if d["period"] == p and d["status"] != "정정 완료")
        if disp:
            state += f" · 이의 {disp}"
        out.append({"period": p, "year": p[:4], "label": month_label(p), "amount": _period_amount(s),
                    "state": state, "color": COLORS[i % 5] if sent else "#fff", "dashed": not sent})
    return out


# ───────────────────────── 화면

@bp.post("/m/try")
def try_demo():
    """기존 설정·메일함은 보존하고, 처음 시작할 때만 가상 사업장으로 설정 과정을 한 번에 실행한다."""
    R._ensure()
    mst = M()
    if mst.stage != "start" or mst.profile.get("company") or mst.data["mails"] or not demo_files():
        return redirect(url_for("mobile.home"))
    for msg in mst.data["messages"]:
        msg["used"] = True
    mst.me("가상 급여대장과 시연용 번호로 시작")
    for action in ("connect_demo", "office_ok", "contacts_later", "roster_fill", "rules_ok"):
        start = len(mst.data["messages"])
        handle(mst, action, {})
        if action != "rules_ok":
            for msg in mst.data["messages"][start:]:
                msg["used"] = True
    mst.data.pop("goto", None)
    mst.data["tour"] = "done"
    mst.save()
    return redirect(url_for("mobile.home"))


@bp.route("/m")
def home():
    R._ensure()
    mst = M()
    if not mst.data["messages"]:
        mst.say("안녕하세요! 자버 급여 비서예요. 세무사·노무사에게 받은 급여대장으로 직원 명세서를 알림톡까지 보내 드려요.\n초기 설정을 시작할까요?",
                [chip("네, 시작할게요", "start", dark=True)])
        mst.save()
    auto_check(mst, OPEN_GAP_MIN, "앱 열 때")                # 실제 메일 연결: 마지막 확인이 10분 넘었으면 새 메일 확인
    if mst.data.get("reserved") and fire_reservations(mst) is not None:   # 먼저 도착한 수정본을 확인한 다음 예약을 처리
        mst.save()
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
    if tour == "intro":  # 급여 카드와 중복되는 첫 달 처리 요약은 대화 기록에 남긴다.
        note = [n for n in note if not n["text"].startswith(("설정 끝!", "[메일] 아까 찾은"))
                and "새로 확인할 내용이 없어요" not in n["text"]]
    if mst.data.get("flash") is not None and view == "home":
        mst.data["flash"] = None
        mst.save()
    tds, wts = todos(mst), waiting(mst)
    monthly = None
    if view == "home":
        p = focus or current_period(mst)
        wp = mst.profile.get("company")
        monthly = _monthly(mst, p)
        if monthly and monthly["groups"]:
            question = _net_card(tds, monthly["single"]) if monthly["single"] else None
            if question and not monthly["waiting"]:
                question["draft_period"] = p
            else:
                (wts if monthly["waiting"] else tds).insert(0, monthly)
        covered = {t.get("period") or _msg_period(t.get("m", {})) for t in tds}
        if p and (wp, p) not in R.STATE.get("file_scope", {}) and p not in covered and not tds and not wts:
            hold = R._summary(company_recs(wp, p))["hold"]
            if hold or R._locked_files(R._co_files(wp, p)):
                tds.append({"type": "review", "period": p, "count": len(hold), "wp": wp})
    tag_offices(mst, tds, wts)
    offs = offices(mst)
    pick = request.args.get("o") or ""
    for o in offs:
        o["n"] = sum(1 for c in tds + wts if (c.get("office") or {}).get("name") == o["name"])
    if pick:
        tds = [c for c in tds if (c.get("office") or {}).get("name") == pick]
        wts = [w for w in wts if (w.get("office") or {}).get("name") == pick]
    return render_template("mobile.html", m=mst.data, stage=mst.stage, view=view, help=AS.HELP, offs=offs, opick=pick,
                           demo_revision=lambda action: _demo_revision(mst, action),
                           recent=[x for x in mst.data["messages"] if x["who"] == "bot" and x.get("at")][-6:][::-1],
                           hero=hero(mst, focus) if view == "home" else None, todos=tds, waits=wts, notes=note, monthly=monthly,
                           past=[b for b in bl if b["period"] != p] if view == "home" else [], blocks=bl, demo_left=demo_left, demo_next=_demo_label(mst.data["demo_next"]),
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


def _demo_revision(mst, action):
    """시연 버튼을 눌렀을 때 화면에 보였던 순서와 대상만 처리한다."""
    data = mst.data
    if action == "next_mail":
        target = [data["demo_next"], _demo_label(data["demo_next"])]
    elif action == "demo_reply":
        target = [list(data.get("asked", {}).items()), len(data.get("replies", []))]
    else:
        target = data.get("reserved", {})
    first = data["messages"][0]["id"] if data["messages"] else None
    return AR.digest([first, mst.stage, mst.profile.get("company"), action, target])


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
    if hosted():
        return render_template("message.html", title="이 링크에서는 메일을 연결하지 않아요", body=HOSTED_MAIL), 403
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
    if hosted():
        return render_template("message.html", title="이 링크에서는 메일을 연결하지 않아요", body=HOSTED_MAIL), 403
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
    if (a in {"next_mail", "demo_reply", "reserve_due"} and "demo_revision" in request.form
            and request.form["demo_revision"] != _demo_revision(mst, a)):
        return redirect(url_for("mobile.home", demo="stale"))
    try:
        args = json.loads(request.form.get("args") or "{}")
    except ValueError:
        return redirect(url_for("mobile.home"))
    if not isinstance(args, dict):
        return redirect(url_for("mobile.home"))
    label = request.form.get("label")
    mid = request.form.get("mid")
    msg = next((x for x in mst.data["messages"] if x["id"] == mid), None)
    if mid and (not msg or (msg.get("used") and msg.get("kind") != "dispute")):
        return redirect(url_for("mobile.home"))
    if a in {"pick_std", "annual_fixed", "reply_pick"} or a in _CALC_ACTIONS:
        if not msg or not any(c["action"] == a and c["args"] == args for c in msg["chips"]):
            return redirect(url_for("mobile.home"))
        if not _current_choice(mst, a, args):
            mst.use(mid)
            mst.data["flash"] = len(mst.data["messages"])
            wp, period = mst.profile.get("company"), args.get("period")
            if wp and wp == args.get("wp") and period and period not in mst.data["sent"] and company_recs(wp, period):
                review_period(mst, wp, period, fresh_mail=False)
            mst.say("자료나 답장이 바뀌어 선택을 적용하지 않았어요. 최신 내용을 다시 확인해 주세요.")
            mst.save()
            return redirect(url_for("mobile.home"))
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
    reference = request.form.get("visible_period") or current_period(mst)
    if reference not in R._companies().get(mst.profile.get("company"), {}).get("periods", []):
        reference = None
    it = AS.intent(text, reference)
    if it["do"] == "send" and not it["month"] and reference and AS.valid_period(reference):
        it.update(year=reference[:4], month=int(reference[5:]))
    it["text"] = text
    shown_period = _intent(mst, it)
    mst.save()
    goto = mst.data.pop("goto", None)
    if goto:                     # '보내줘' → 발송 대상 확인 화면 (말로는 바로 보내지 않음)
        mst.save()
        return redirect(goto)
    if shown_period and request.form.get("back") != "chat":
        return redirect(url_for("mobile.month", period=shown_period))
    return _back()


# ───────────────────────── 월 상세 · 직접 올리기 · 세무사 메일 초안

def _employee_entry(mst, rec, done):
    """월 상세와 검색에서 동일한 발송 기준으로 판정한다. 새 판에 옛 알림톡을 붙이지 않는다."""
    current = delivery.version(rec)
    sent = rec.status == Status.CONFIRMED and current in done
    dest = (url_for("statement", rid=rec.record_id) if sent else
            url_for("mobile.row", rid=rec.record_id, back="month", revision=R._review_revision(rec)))
    if sent:
        token = next((t for t, a in reversed(mst.data["alimtalk"].items())
                      if a.get("version") == current), None)
        if token:
            dest = url_for("mobile.employee", token=token)
    state = ("excluded" if rec.status == Status.EXCLUDED else "hold" if rec.status == Status.REVIEW
             else "sent" if sent else "pending")
    disputes = [d for d in mst.data["disputes"] if _owns_dispute(mst, d, rec)]
    return {"r": rec, "net": AS.won(rec.net.value) + "원" if rec.net and rec.net.value is not None else "금액 확인",
            "href": dest, "sent": sent, "state": state, "had_dispute": bool(disputes),
            "disp": sum(1 for d in disputes if d["status"] != "정정 완료")}


@bp.route("/m/month/<period>")
def month(period):
    R._ensure()
    mst = M()
    wp = mst.profile.get("company")
    recs = company_recs(wp, period)
    if not recs:
        return redirect(url_for("mobile.home"))
    s = R._summary(recs)
    done = delivery.completed(R.read_log())
    rows = [_employee_entry(mst, r, done) for _, r in recs]
    rows.sort(key=lambda x: (not x["disp"], ("hold", "pending", "sent", "excluded").index(x["state"]), x["r"].employee.name))
    b = next((x for x in blocks(mst) if x["period"] == period), None)
    action = (hero(mst, period) or {}).get("link")
    return render_template("mobile_month.html", m=mst.data, period=period, label=month_label(period), s=s, rows=rows,
                           comparison=R._period_comparison(wp, period, recs), mobile_compare=True,
                           action=action, b=b, events=month_events(mst, period), amount=_period_amount(s), wp=wp)


def _archive_search(mst, wp, periods, query, done):
    year, month, rest = AS.month_query(query)
    name = re.sub(r"\s+|명세서|찾아줘|찾기", "", rest).casefold()
    filters = {"미발송": "pending", "안보낸": "pending", "안보냄": "pending", "보낸": "sent", "발송완료": "sent",
               "보류": "hold", "확인필요": "hold", "이의제기": "dispute"}
    match = next((term for term in filters if term in name), None)
    status = filters.get(match)
    if match:
        name = name.replace(match, "")
    for p in periods:
        if year and p[:4] != year or month and p[5:] != f"{month:02d}":
            continue
        for _, rec in company_recs(wp, p):
            if name and name not in re.sub(r"\s+", "", rec.employee.name).casefold():
                continue
            entry = _employee_entry(mst, rec, done)
            if status == "dispute":
                if not entry["had_dispute"]:
                    continue
            elif status == "pending":
                if entry["state"] not in ("pending", "hold"):
                    continue
            elif status and entry["state"] != status:
                continue
            yield dict(entry, p=p, label=month_label(p))


@bp.route("/m/archive")
def archive():
    """보관함: 연도별로 달 폴더가 겹쳐 쌓이고, 누르면 그 달만 펼쳐진다. 이름·달로 찾기. 연말정산은 따로."""
    R._ensure()
    mst = M()
    wp = mst.profile.get("company")
    ps = sorted(R._companies().get(wp, {}).get("periods", []), reverse=True) if wp else []
    years, yearend = {}, []
    done = delivery.completed(R.read_log())
    for p in ps:
        recs = [r for _, r in company_recs(wp, p)]
        s = R._summary(company_recs(wp, p))
        files = [x for x in mst.data["mails"] if x["period"] == p and x["company"] == wp]
        sent = mst.data["sent"].get(p)
        f = {"period": p, "label": month_label(p), "amount": _period_amount(s), "n": len(s["ok"]) + len(s["hold"]), "repeated": s["repeated"],
             "sent": sent, "files": files, "disp": [d for d in mst.data["disputes"] if d["period"] == p],
             "alerts": mst.data.get("alerts", {}).get(p, {}).get("items", []),
             "state": _month_status(mst, wp, p, s, done)[0]}
        f["open_disputes"] = sum(d["status"] != "정정 완료" for d in f["disp"])
        f["open_alerts"] = sum(a["state"] != "ok" for a in f["alerts"])
        years.setdefault(p[:4], []).append(f)
        if is_yearend(recs, [x["file"] for x in files]):
            yearend.append(f)
    q = (request.args.get("q") or "").strip()
    try:
        hits = list(_archive_search(mst, wp, ps, q, done)) if q else []
    except ValueError:
        hits = []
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
            name, new = _store_attachment(mst, name, f.read())
            if not new and any(x["file"] == name for x in mst.data["mails"]):
                mst.say(f"‘{name}’은 이미 받은 파일이에요. 한 번만 반영했어요.")
                continue
            mst.me(f"(파일 올림) {name}")
            wp, period, _ = _after_saved(mst, name, UPLOAD_SENDER)
            got.append((wp, period, name))
        if bad:
            mst.say(f"{', '.join('‘' + b + '’' for b in bad)}은(는) 읽을 수 없는 형식이에요. 엑셀·CSV·PDF·한글(HWP·HWPX)·워드(DOCX)·사진을 올려 주세요. 옛 워드나 Google 문서는 DOCX 또는 PDF로 저장해 주세요.",
                    kind="upload" if not got else "")
        if not files:
            mst.say("올린 파일이 없어요.", kind="upload")
        elif got:
            hit = [g for g in got if g[0]]
            for wp, period, name in got:
                if not wp and hit:
                    mst.say(f"‘{name}’에서는 직원과 회사·귀속월을 함께 확인하지 못했어요. 나머지 파일로 이어갈게요.")
            wp, period, name = max(hit, key=lambda g: g[1]) if hit else got[-1]
            if len(got) == 1 or hit:
                _upload_found(mst, wp, period, name)
            else:
                mst.data.pop("company_prompt", None)
                for _, _, item in got:
                    _drop_mail(mst, item)
                mst.say("회사와 귀속월을 확인하기 어려운 파일이 여러 개예요. 한 번에 한 파일씩 올려 주세요.",
                        kind="upload")
        mst.save()
        return redirect(url_for("mobile.home") + "#end")
    if mst.stage != "ready":
        mst.say("초기 설정을 먼저 마친 뒤에 파일을 올려 주세요.")
    elif not files:
        mst.say("올린 파일이 없어요.")
    for f in files if mst.stage == "ready" else []:
        name = R._safe_name(f.filename)
        if not name.lower().endswith(R.SUPPORTED):
            mst.say(f"‘{name}’은(는) 읽을 수 없는 형식이에요. 엑셀·CSV·PDF·한글(HWP·HWPX)·워드(DOCX)·사진을 올려 주세요. 옛 워드나 Google 문서는 DOCX 또는 PDF로 저장해 주세요.")
            continue
        name, new = _store_attachment(mst, name, f.read())
        if not new and any(x["file"] == name for x in mst.data["mails"]):
            mst.say(f"‘{name}’은 이미 받은 파일이에요. 한 번만 반영했어요.")
            continue
        wp, period, _ = _after_saved(mst, name, "직접 올림")
        reason = upload_issue(R.STATE["results"].get(R._key("upload", name)))
        why = reason or misplaced(mst, wp, period)
        if why:
            _drop_mail(mst, name)
            mst.data.pop("last_rev", None)
            mst.say(f"‘{name}’ {reason}" if reason else
                    f"‘{name}’: {why}. PC 화면에서 원본과 나란히 확인해 주세요 — 회사·귀속월을 짐작해서 넣지 않아요.",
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
    """직전 달에 식별 근거가 일치하는 행이 한 개일 때만 문의 초안에 포함한다."""
    from jober_payroll.comparison import identity
    ps = R._companies().get(wp, {}).get("periods", [])
    if not AS.valid_period(period):
        return None, "귀속월 확인 필요"
    prev = _previous_month(period)
    if prev not in ps:
        return None, "지난달 자료 없음"
    matches = [r for _, r in company_recs(wp, prev) if r.employee.name == rec.employee.name and identity(rec, r) == "same"]
    if len(matches) == 1:
        return matches[0], ""
    if len(matches) > 1:
        return None, "지난달 같은 직원의 내역이 여럿이라 비교 보류"
    return None, "지난달 같은 사람을 확인하지 못함 (생년월일·사번 없음 또는 다름)"


def _dispute_record(mst, d):
    """사무소 문의와 정정 재알림에는 이의제기를 접수한 명세서만 사용한다."""
    notice = mst.data["alimtalk"].get(d["token"])
    if not notice or notice.get("workplace") != mst.profile.get("company"):
        return None
    hit = _notice_hit(notice)
    if hit and _owns_dispute(mst, d, hit[1]):
        return hit[1]
    return None


def draft_mail(mst, d):
    """이의제기 → 세무사에게 보낼 메일 초안. 금액은 원본 칸에서 읽은 값만 쓰고 (지어내지 않음), 출처 칸을 함께 적는다."""
    rec = _dispute_record(mst, d)
    if not rec:
        return None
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
    rec = _dispute_record(mst, d)
    if not rec:
        return render_template("message.html", title="명세서가 바뀌었어요",
                               body="접수 당시 명세서가 없어 메일 초안을 만들거나 발송 기록을 남길 수 없어요. "
                                    "수정본과 해당 직원의 금액을 먼저 확인해 주세요.",
                               resume_url=url_for("mobile.month", period=d["period"])), 409
    if request.method == "POST":           # 담당자가 메일 앱에서 직접 보낸 뒤 '보냈어요'를 누름 → 기록만
        R.STORE.record_inquiry(rec.file, rec.workplace, "이메일", 1, "모바일 비서",
                               (request.form.get("subject") or "")[:200] + "\n" + (request.form.get("body") or "")[:3000],
                               kind="이의제기", to=d.get("office") or "")
        d["to_office"] = True
        d["mailed"] = AS._now()
        if d["status"] == "접수":
            d["status"] = "확인 중"
        what = "모의 문의 기록" if R.app.config.get("PT_MODE") else "메일 (담당자가 직접 보냄)"
        d["history"].append({"at": AS._now(), "what": f"{d.get('office') or '세무사'}에 {what}"})
        mst.data["flash"] = len(mst.data["messages"])
        mst.say(f"#{d['no']} 세무사 문의를 기록했어요. 답이 오면 ‘정정 완료 · 다시 알림’을 눌러 주세요.")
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
    wp = M().profile.get("company")
    if not hit or not wp or hit[1].workplace != wp:
        abort(404)
    return hit


@bp.route("/m/row/<rid>")
def row(rid):
    """선택한 직원의 급여대장 위치와 읽은 원문."""
    R._ensure()
    key, rec = _rec(rid)
    if "revision" in request.args and request.args["revision"] != R._review_revision(rec):
        return render_template("message.html", title="직원 내역이 달라졌어요",
                               body="최신 자료에서 직원 이름과 금액을 다시 확인해 주세요.",
                               resume_url=url_for("mobile.month", period=R._pkey(rec))), 409
    period = R._pkey(rec)
    back = url_for("mobile.month", period=period) if request.args.get("back") == "month" else url_for("mobile.home", p=period)
    sl = row_slice(rec, key, scan_previews=True)
    return render_template("mobile_row.html", rec=rec, sl=sl, month=month_label(R._pkey(rec)),
                           back=back, title=f"원본 대조 · {rec.employee.name}"), {"Cache-Control": "private, no-store"}


ALL = "_all"


def _alert(mst, period, code):
    items = _report_items(mst, period)
    if code == ALL:                 # 요약 카드의 '메일 보내기': 이 달의 아직 안 본 점 전부를 한 통으로
        if not items:
            return None
        return {"code": ALL, "all": items, "title": f"평소와 다른 점 {len(items)}가지", "rid": items[0].get("rid") if len(items) == 1 else None,
                "kind": items[0].get("kind") if len(items) == 1 else None, "detail": ""}
    return next((x for x in items if x["code"] == code), None)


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
        item = (al.get("all") or [al])[0]
        filename = item.get("file") or item["code"].split(":", 1)[1]
        ask = (f"보내 주신 파일({filename})을 급여대장으로 열지 못했습니다. "
               "급여대장 수정본이라면 엑셀(xlsx) 파일로 다시 보내 주실 수 있을까요?")
    elif al.get("all"):
        ask = (f"{mth}월 급여대장에서 평소와 다른 점이 있어 맞는지 확인 부탁드립니다.\n"
               + "\n".join(f"■ {x['title']} — {x['detail']}" for x in al["all"]))
    else:
        ask = f"{mth}월 급여대장에서 아래 내용이 지난달과 달라 맞는지 확인 부탁드립니다.\n■ {al['title']} — {al['detail']}"
    if rec:
        sl = row_slice(rec)
        lines.append(f"■ 위치: {rec.file}" + (f" · {sl['sheet']} {sl['source']}" if sl else ""))
        for i in rec.items:
            if i.amount.value:
                now, where = _item_line(i)
                lines.append(f" - {now}" + (f"  [원본 {where}]" if where else ""))
    body = "\n".join([f"{office} 담당자님께,", "", f"{wp} 급여 담당자입니다.", ask, "", *lines,
                      *([""] if lines else []), "수정이 필요하면 수정본을 보내 주시면 이어서 처리하겠습니다.", "감사합니다.", f"{wp} 급여 담당 드림"])
    return {"to": addr, "office": office, "subject": f"[{wp}] {y}년 {mth}월 급여대장 확인 요청 — {al['title'][:30]}", "body": body,
            "file": res.records[0].file if res and res.records else ""}


@bp.route("/m/office/<period>", methods=["GET", "POST"])
def office_month(period):
    """한 달 문의 초안과 수동 기록만. 회신 처리·금액 수정·보류 해제는 직원별 검토에서 한다."""
    R._ensure()
    mst = M()
    card = _monthly(mst, period) if mst.stage == "ready" else None
    if not card or not card["groups"]:
        abort(404)
    back = url_for("mobile.home", p=period) + "#office-" + period
    if request.method == "POST":
        form = request.form
        if form.get("revision") != card["revision"]:
            return render_template("message.html", title="문의 내용이 바뀌었어요",
                                   body="기록하지 않았어요. 모바일 홈에서 최신 급여대장과 받는 곳을 다시 확인해 주세요."), 409
        if card["waiting"]:
            return redirect(back)
        to = (form.get("office") or "").strip() or card["mail"]["office"]
        subject = (form.get("subject") or "").strip()
        body = (form.get("body") or "").strip()
        if not subject or not body or len(subject) > 200 or len(body) > 60000 or len(to) > 200:
            return render_template("message.html", title="문의 기록을 남기지 않았어요",
                                   body="제목과 내용을 확인해 주세요. 제목은 200자, 내용은 6만 자까지 기록할 수 있어요."), 400
        # 단일 오류도 초안을 검토한 뒤 기록한다. 수정본이 오면 그 직원의 질문과 대조한다.
        question = _net_card(todos(mst), card["single"]) if card["single"] else None
        if question:
            mst.data["flash"] = len(mst.data["messages"])
            handle(mst, "ask_office", {"rid": card["single"], "code": "net"}, draft=(to, subject, body))
            if any(_asked_key(period, r, q) in mst.data.get("asked", {})
                   for _, r in company_recs(card["wp"], period) if r.record_id == card["single"] for q in r.questions):
                mst.use(question["m"]["id"])
            mst.save()
            return redirect(url_for("mobile.home", p=period))
        wp, n = card["wp"], len(card["groups"])
        R.STORE.record_inquiry(card["file"], wp, "이메일", n, "모바일 비서", subject + "\n" + body,
                               kind="월별 문의", to=to, revision=card["revision"])
        mst.data.setdefault("office_months", {})[period] = dict(
            wp=wp, revision=card["revision"], at=AS._now(), to=to,
            mail=dict(office=to, subject=subject, body=body, to=(form.get("to") or "").strip()[:320]))
        mst.data["flash"] = len(mst.data["messages"])
        mst.say(f"{month_label(period)} 문의 {n}가지를 한 건으로 기록했어요. 답을 받은 뒤 직원별로 확인해 주세요.")
        mst.save()
        return redirect(back)
    return render_template("mobile_mail.html", mail=card["mail"], back=back, offs=offices(mst),
                           title="월별 문의", head="문의 기록" if card["waiting"] else "문의 초안",
                           readonly=card["waiting"], sub=period,
                           note="받는 사람과 원본 위치를 검토한 뒤 메일 앱에서 직접 보내 주세요. 자동 발송은 없어요.",
                           foot="문의 기록은 한 건으로 남아요. 답변을 받은 뒤 원본과 대조해야 보류를 풀 수 있어요.")


@bp.route("/m/ask/<period>/<path:code>", methods=["GET", "POST"])
def ask(period, code):
    R._ensure()
    mst = M()
    al = _alert(mst, period, code)
    if not al:
        if request.method == "GET":
            return redirect(url_for("mobile.home", p=period))
        return render_template("message.html", title="이미 처리했거나 내용이 달라졌어요",
                               body="문의를 기록하지 않았어요. 모바일 홈에서 현재 자료를 확인해 주세요."), 409
    mail = ask_mail(mst, period, al)
    items = al.get("all") or [al]
    mail["revision"] = _alert_revision(mst, period, items, mail)
    if request.method == "POST":           # 담당자가 메일 앱에서 직접 보낸 뒤 → 기록만, 카드는 '작성처 답변 대기'로
        wp = mst.profile.get("company")
        if request.form.getlist("revision") != [mail["revision"]]:
            return render_template("message.html", title="문의 내용이 달라졌어요",
                                   body="문의 초안을 다시 열어 변경된 항목과 받는 곳을 확인해 주세요."), 409
        to_office = (request.form.get("office") or "").strip() or mail["office"]
        subject, body = ((request.form.get(k) or "").strip() for k in ("subject", "body"))
        if not subject or not body or len(subject) > 200 or len(body) > 60000 or len(to_office) > 200:
            return render_template("message.html", title="문의를 기록하지 않았어요",
                                   body="제목과 내용을 확인해 주세요. 제목은 200자, 내용은 6만 자까지 기록할 수 있어요."), 400
        R.STORE.record_inquiry(mail["file"], wp, "이메일", len(items), "모바일 비서", subject + "\n" + body,
                               kind="특이점", to=to_office, revision=mail["revision"])
        R.STORE.log({"event": "특이점 문의", "by": "담당자", "workplace": wp, "period": period, "reason": al["title"]})
        for x in items:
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
            days = R.RV.parse_won((request.form.get("days") or "").strip().removesuffix("일"))
            daily = R.RV.parse_won(request.form.get("daily"))
            R.RV.check_target(rec, f"지급:{it.name_raw}", pay_only=True)
        except ValueError:
            days = daily = None
        if "revision" in request.form and request.form["revision"] != R._review_revision(rec):
            err = "급여 내역이 바뀌었어요. 현재 금액과 원본 위치를 다시 확인해 주세요."
        elif not days or not daily or days <= 0 or daily <= 0:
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
                           form=request.form, revision=R._review_revision(rec))


@bp.route("/m/diff/<period>")
def diff(period):
    R._ensure()
    mst = M()
    revs = mst.data.get("revisions", {}).get(period) or abort(404)
    v = request.args.get("v", str(len(revs)))
    if not re.fullmatch(r"[1-9][0-9]{0,6}", v) or int(v) > len(revs):
        abort(404)
    rev = revs[int(v) - 1]
    wp = mst.profile.get("company")
    if not wp or (rev.get("wp") and rev["wp"] != wp):
        abort(404)
    current = {r.record_id for _, r in company_recs(wp, period)
               if r.file == rev["new_file"] and r.file_sha and rev.get("sources", {}).get(r.record_id) == r.file_sha
               and int(v) == len(revs)}

    def sl(rid, labs):
        rec = R.STATE["index"][rid][1]
        marks = [a.source for lab in labs for a in _label_amounts(rec, lab)]
        return row_slice(rec, marks=marks)
    rows, drows = {}, {}
    for kind, src in (("d", rev.get("disputed", [])), ("u", rev["unasked"])):
        for rid in dict.fromkeys(c["rid"] for c in src):
            if rid in current and rid not in drows and rid not in rows:
                (drows if kind == "d" else rows)[rid] = sl(rid, {c["label"] for c in rev["changed"] if c["rid"] == rid})
    people = rev.get("people") or {}
    return render_template("mobile_diff.html", rev=rev, rows=rows, drows=drows, people=people, current=current, month=month_label(period),
                           historic=int(v) != len(revs), pending=mst.data.get("corrections", {}).get(period) if current else None,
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
    corr = mst.data.get("corrections", {}).get(period)
    recs, reason = _recipients(mst, wp, period, corr)
    batch = _batch(mst, recs)
    s = R._summary(company_recs(wp, period))
    if s["scope"]:
        return redirect(_scope_link(wp, period)["href"])
    done = delivery.completed(R.read_log())
    already = not R.send_history().problem and bool(recs) and all(delivery.version(r) in done for r in recs)
    can = not reason and not already
    single_date = len(s["dates"]) == 1 and all(r.pay_date for r in recs)
    when = _next_9am(mst, s["dates"][0]) if single_date else None
    pending = [r for r in recs if delivery.version(r) not in done]
    reserved = mst.data.get("reserved", {}).get(period)
    choices = {}
    if can:
        choices["now"] = _confirmation(batch, "now", pending, corr, reserved, when)
        if not corr and when and not reserved:
            choices["reserve"] = _confirmation(batch, "reserve", pending, corr, reserved, when)
    if request.method == "POST":
        if not can:
            return redirect(url_for("mobile.confirm", period=period))
        actions = request.form.getlist("do")
        if (len(actions) != 1 or actions[0] not in choices
                or request.form.getlist("batch") != [choices[actions[0]]]):
            return redirect(url_for("mobile.confirm", period=period, changed=1))
        if actions[0] == "reserve":
            mst.data.setdefault("reserved", {})[period] = {"wp": wp, "when": when, "at": AS._now(), "by": "담당자",
                                                          "batch": batch, "id": secrets.token_hex(12)}
            R.STORE.log({"event": "발송 예약", "by": "담당자", "workplace": wp, "period": period, "reason": f"{when} 알림톡 (모의)"})
            count = len(pending)
            mst.say(f"{month_label(period)} 명세서 {count}명을 {_when_label(when)}에 보내도록 예약했어요 (모의). "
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
    rev = (mst.data.get("revisions", {}).get(period) or [None])[-1]
    contacts = _contacts(mst, wp, period)
    people = []
    for r in sorted(recs, key=lambda item: delivery.version(item) in done):
        vk = _vkey(period, r.employee)
        if corr and vk not in corr:
            continue
        def differences(field):
            return [c for c in (rev or {}).get(field, []) if c.get("rid") == r.record_id] if corr else []
        people.append({"r": r, "net": AS.won(r.net.value) if r.net and r.net.value is not None else "—",
                       "phone": contacts[r.record_id].phone, "issue": contacts[r.record_id].issue,
                       "ok": r.status == Status.CONFIRMED,
                       "sent": done.get(delivery.version(r)), "changed": differences("changed"),
                       "detail": differences("detail_changes")})
    rules = sorted({d.split(":", 1)[1].strip() for r in recs for d in r.delegated})
    files = sorted({r.file for r in recs})
    pending_net = sum((r.net.value for r in pending if r.net and r.net.value is not None), Decimal(0))
    return render_template("mobile_confirm.html", wp=wp, people=people, rules=rules, month=month_label(period), period=period, corr=corr,
                           overlap=_compare_link(wp, period) if s["repeated"] else None,
                           pending_n=len(pending), pending_net=AS.won(pending_net),
                           total=AS.won(s["net"]), missing=s["missing"], pay=", ".join(s["dates"]) or "—", can=can, files=files, title="발송 대상 확인", already=already,
                           won=lambda v: AS.won(Decimal(v)) + "원" if v not in (None, "") else "없음",
                           reserved=reserved, when_label=_when_label, choices=choices, reason=reason,
                           when=_when_label(when), single_date=single_date)


def _reservation_id(reservation):
    return hashlib.sha256(json.dumps(reservation, sort_keys=True).encode()).hexdigest()


def _requested_periods(periods, it):
    year, month = it.get("year"), it["month"]
    return sorted(p for p in periods if AS.valid_period(p)
                  and (not year or p[:4] == year) and (not month or p[5:] == f"{month:02d}"))


def _sendable(wp, p):
    """멈춘 달이라도 전원 확정·잠금 없음이면 말로 보낼 수 있다."""
    recs = company_recs(wp, p)
    return (any(r.status == Status.CONFIRMED for _, r in recs)
            and not any(r.status == Status.REVIEW or R._repeated(r) for _, r in recs)
            and not R._locked_files(R._co_files(wp, p)))


def _intent(mst, it):
    wp = mst.profile.get("company")
    if it["do"] == "ambiguous":
        mst.say("변경하지 않았어요. ‘2026년 7월 예약 취소’처럼 한 달씩 말씀해 주세요.")
        return
    if it["do"] in ("send", "stop", "month"):
        reservations = mst.data.get("reserved", {})
        if it["do"] == "stop":
            periods = [p for p, rv in reservations.items() if isinstance(rv, dict) and rv.get("wp") == wp]
        elif it["month"]:
            periods = R._companies().get(wp, {}).get("periods", [])
        else:
            periods = [current_period(mst)]
        matches = _requested_periods(periods, it)
        if len(matches) > 1:
            mst.say("해당하는 달이 여러 개라 변경하지 않았어요. 연도와 월을 함께 말씀해 주세요. "
                    + " · ".join(matches))
            return
        if not matches:
            mst.say("해당 월에 예약된 발송이 없어요." if it["do"] == "stop" else "해당 월 급여대장이 없어요.")
            return
        p = matches[0]
        if it["do"] == "stop":
            handle(mst, "stop", {"wp": wp, "period": p, "revision": _reservation_id(reservations[p])})
            return
        if it["do"] == "month":
            handle(mst, "show_month", {"period": p})
            return p
        s = R._summary(company_recs(wp, p))
        state, complete = _month_status(mst, wp, p, s, delivery.completed(R.read_log()))
        if complete:
            mst.say(f"{month_label(p)} 명세서는 이미 보냈어요. {state}")
        elif _sendable(wp, p):
            handle(mst, "send", {"wp": wp, "period": p})
        else:
            mst.say(f"{month_label(p)} 급여는 먼저 확인할 내용이 있어요. {state}",
                    link={"href": url_for("mobile.month", period=p), "label": "직원별로 보기"})
    elif it["do"] == "disputes":
        open_ = [d for d in mst.data["disputes"] if d["status"] != "정정 완료" and _requested_periods([d["period"]], it)]
        if not open_:
            mst.say("처리 중인 이의제기가 없어요.")
        for d in open_:
            _dispute_msg(mst, d, again=True)
    elif it["do"] == "status":
        last = next((m for m in reversed(mst.data["mails"]) if _requested_periods([m["period"]], it)), None)
        mst.say(f"마지막으로 받은 급여대장: {last['from']} · {month_label(last['period'])}분 ({last['at'][:10]})." if last else "아직 받은 급여대장이 없어요.")
    elif any(k in it.get("text", "") for k in SETTING_WORDS):
        mst.say("설정을 바꾸려면 여기서 하나씩 고칠 수 있어요 — 받는 방법, 사무소·연락처, 직원 번호, 보내는 시각.",
                link={"href": url_for("mobile.settings"), "label": "설정 · 고치기"})
    else:
        mst.say("아직 그 말은 이해하지 못했어요. 설정을 바꾸려면 메뉴 → ‘설정 · 고치기’예요. " + AS.HELP)


def handle(mst, a, g, *, draft=None):
    P = mst.profile
    if (real() and a in DEMO_ACTIONS) or a in NO_INBOX:
        return
    if R.app.config.get("PT_MODE"):
        if a == "start":
            mst.set_stage("way")
            mst.say("시연용 메일함으로 세무사에게 받은 급여대장을 읽어 볼게요. 가상 파일을 직접 올릴 수도 있어요.",
                    [chip("시연 메일함으로 시작", "connect_demo", provider="시연 메일함", dark=True),
                     chip("파일을 직접 올릴게요", "way_upload")])
            return
        if a in ("connect", "way_mail"):
            mst.say("PT 모드에서는 시연용 메일함을 사용해요.",
                    [chip("시연 메일함으로 시작", "connect_demo", provider="시연 메일함", dark=True)])
            return
    if a == "start":               # 먼저 받는 방법: 메일 연결(자동) 또는 파일 직접 올리기
        mst.set_stage("way")
        mst.say("세무사·노무사에게 급여대장을 어떻게 받으세요?\n"
                "· 내 메일 연결: Gmail은 구글 로그인 한 번(메일 보기 권한만), 네이버 등은 IMAP 설정 후 아이디·비밀번호.\n"
                "· 직접 올리기: 받은 파일을 그때그때 올려요 (노트북은 창에 끌어다 놓아도 돼요).",
                [chip("내 메일 연결하기", "way_mail", dark=True), chip("파일을 직접 올릴게요", "way_upload")])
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
    elif a == "way_mail" and hosted():
        mst.set_stage("mail")
        mst.say(HOSTED_MAIL, [chip("시연 메일함으로 해 보기", "connect_demo", provider="시연 메일함", dark=True),
                              chip("파일을 직접 올릴게요", "way_upload")])
    elif a == "connect" and hosted():
        mst.say(HOSTED_MAIL, [chip("시연 메일함으로 해 보기", "connect_demo", provider="시연 메일함", dark=True)])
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
            mst.say("네이버 메일을 직접 연결하려면 PC 웹에서 IMAP 사용 설정과 2단계 인증·애플리케이션 비밀번호가 필요할 수 있어요 — 휴대폰으로는 번거로워요.\n"
                    "번거로우면 ‘파일 직접 올리기’도 돼요.\n"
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
        names = _staff(P["company"])
        if not g.get("keep"):
            demo = not g.get("blank") and not real()
            P["roster"] = [{"name": n, "birth": b, "emp_no": emp,
                            "phone": f"010-0000-{i + 1:04d} (시연용)" if demo else ""}
                           for i, (n, b, emp) in enumerate(names)]
        _roster_ready(mst)
    elif a == "rules_ok":
        mst.set_stage("ready")
        mst.data["tour"] = "intro"                 # 홈 카드로 넘어가며 '설정 끝' 화면 → 기능 소개(화살표 안내)
        mst.data["goto"] = url_for("mobile.home")
        mst.say("설정 끝! 이제 메일만 오면 제가 알아서 읽을게요. 달마다 위에 블록이 쌓여요.\n"
                "바꿀 게 생기면 메뉴 → ‘설정 · 고치기’에서 하나씩 고칠 수 있어요. 처음부터 다시 할 필요 없어요.\n" + AS.HELP)
        active = current_period(mst)
        m0 = next((m for m in reversed(mst.data["mails"]) if m["period"] == active and m["company"] == P["company"]), None)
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
        p = g.get("period")
        rv = mst.data.get("reserved", {}).get(p) if AS.valid_period(p) else None
        if rv and (rv.get("wp") != P.get("company") or g.get("wp") != P.get("company")
                   or g.get("revision") != _reservation_id(rv)):
            mst.say("화면을 연 뒤 예약이 바뀌어 취소하지 않았어요. 현재 예약을 다시 확인해 주세요.")
        elif rv:
            mst.data["reserved"].pop(p)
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
        if not (x and rp and rec and rec.record_id == g["rid"]):
            mst.say("이 답장으로 처리할 건을 찾지 못했어요. 이미 처리됐을 수 있어요.")
            return
        k = R.RV.classify(x["q"])
        basis = f"작성처 답장({rp['from']}, {rp['at'][:10]}): “{rp['text']}” — 담당자 확인"
        pick, rid = g["pick"], rec.record_id
        if pick == "ignore":
            if x["q"] not in rec.questions or k.code not in R.RV.ACKABLE:
                mst.say("이전 답장과 지금 확인할 내용이 달라요. 해당 직원의 최신 자료를 다시 확인해 주세요.")
                return
            if not _save_review(rec, op="ack", code=k.code, question=x["q"], reason=basis):
                mst.say("답장을 반영하지 못했어요. 해당 직원의 최신 자료를 확인해 주세요.")
                return
            mst.data["asked"].pop(g["key"], None)
            R.load_all()
            mst.say(f"{x['name']} 님 건을 답장대로 처리했어요 — 명세서와 무관한 숫자. 답장 원문을 근거로 남겼어요.")
            review_period(mst, rec.workplace, x["period"], fresh_mail=False)
        elif pick == "fixed":
            it = _annual_item(rec)
            if not it or not _save_review(rec, op="set_item_std", item=f"지급:{it.name_raw}", std="연차수당",
                                          rule="on", reason=basis):
                mst.say("연차수당을 반영하지 못했어요. 해당 직원의 최신 자료를 확인해 주세요.")
                return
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
        if not _save_review(rec, op="set_item_std", item=g["item"], std="연차수당", rule="on",
                            reason="모바일 비서: 담당자 답 — 매달 주는 고정 연차수당"):
            mst.say("고정 수당으로 저장하지 못했어요. 해당 직원의 최신 자료를 확인해 주세요.")
            return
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
        targets = [r for _, r in company_recs(wp, period) if r.status == Status.REVIEW
                   and any(v["raw"] == g["raw"] and v["item_key"] == g["item"] for v in R.candidates_for(r).values())]
        if not any(t.record_id == rid for t in targets):
            mst.say("지금 확인할 수당과 달라 적용하지 않았어요. 최신 급여대장을 확인해 주세요.")
            return
        if g.get("rule"):
            targets = [rec]     # 회사 규칙 한 번이면 같은 열에 모두 적용된다.
        for t in targets:
            if not _save_review(t, op="set_item_std", item=g["item"], std=g["std"],
                                rule=g.get("rule") or "", reason="모바일 비서에서 선택"):
                review_period(mst, wp, period, fresh_mail=False)
                mst.say("수당 분류를 모두 저장하지 못했어요. 직원별 보기에서 남은 항목을 확인해 주세요.")
                return
        if g.get("rule"):
            mst.say(f"알겠어요. 다음 달부터 {wp}의 ‘{g['raw']}’ 열은 {g['std']}(으)로 처리할게요. 합계 검산은 매달 다시 해요.")
        review_period(mst, wp, period, fresh_mail=False)
    elif a in _CALC_ACTIONS:
        _resolve_calc(mst, a, g)
    elif a == "ask_office":
        rid = g.get("rid")
        key, rec = R.STATE["index"].get(rid, (None, None)) if isinstance(rid, str) else (None, None)
        code = g.get("code")
        # 묶음 문의에 들어간 합계 오류 등이 개별 질문보다 먼저 있을 수 있다.
        q = next((q for q in rec.questions if R.RV.classify(q).code == code
                  and (not g.get("raw") or str(g["raw"]) in q)), None) if rec else None
        if not q or rec.workplace != P.get("company") or rec.status != Status.REVIEW:
            mst.say("지금 확인할 내용과 달라 문의하지 않았어요. 최신 급여대장을 확인해 주세요.")
            return
        ticket = _asked_key(R._pkey(rec), rec, q)
        if ticket in mst.data.get("asked", {}):
            mst.say("이미 같은 내용을 문의했어요. 작성처 답변 대기에서 확인해 주세요.")
            return
        response = _internal(f"/review/{rid}/act", {"op": "escalate", "code": code, "reason": "모바일 비서에서 사무소에 문의"})
        if response.status_code != 302:
            mst.say("문의 기록을 남기지 못했어요. 사무소와 문의할 항목을 확인해 주세요.")
            return
        to, _ = OF.recipient(R.STORE, rec.workplace, R.STATE["results"][key].origin)
        recipient, inquiry = (draft[0], draft[1] + "\n" + draft[2]) if draft else (
            to["name"] if to else "", f"[{rec.employee.name}] {q}")
        mst.data.setdefault("asked", {})[ticket] = {
            "wp": rec.workplace, "period": R._pkey(rec), "name": rec.employee.name, "birth": rec.employee.birth or "",
            "emp_no": rec.employee.emp_no or "", "q": q,
            "raw": g.get("raw") or "", "at": AS._now(), "to": recipient, "file": rec.file}
        for x in mst.data.get("alerts", {}).get(R._pkey(rec), {}).get("items", []):
            if x.get("merged") == rid and x["state"] == "new":
                x.update(state="ok", resolved="같은 내용을 질문 카드로 작성처에 물음")   # 답변 대기는 질문 쪽 하나만
        R.STORE.record_inquiry(rec.file, rec.workplace, "이메일", 1, "모바일 비서", inquiry,
                               kind="보류 사유", to=recipient)
        R.load_all()
        mst.say(f"{recipient or '사무소'}에 확인 요청을 남겼어요 (모의). 답이 오면 이어서 할게요. 그동안 이 직원은 보내지 않아요.")
    elif a in ("final_ok", "final_ask"):
        wp, period = P.get("company"), g.get("period")
        if not wp or wp != g.get("wp") or not AS.valid_period(period):
            mst.say("회사나 귀속월이 달라 처리하지 않았어요. 현재 급여대장을 다시 확인해 주세요.")
            return
        response = _internal(url_for("co_final", wp=wp, period=period),
                             {"key": g.get("key", ""), "revision": g.get("revision", ""),
                              "do": "confirm" if a == "final_ok" else "ask", "reason": "모바일 비서에서 확인"})
        if response.status_code != 302:
            mst.say("이전 화면의 선택은 처리하지 않았어요. 현재 파일과 확정본 상태를 다시 확인해 주세요.",
                    link={"href": url_for("co_home", wp=wp, period=period, _anchor="draft"), "label": "현재 파일 확인하기"})
            return
        review_period(mst, wp, period, fresh_mail=False)
    elif a == "show_month":
        p = g.get("period")
        wp = P.get("company")
        recs = company_recs(wp, p)
        s = R._summary(recs)
        state, _ = _month_status(mst, wp, p, s, delivery.completed(R.read_log()))
        disp = [d for d in mst.data["disputes"] if d["period"] == p]
        if s["repeated"]:
            mst.say(f"{month_label(p)} 급여 내역 {s['repeated']}건이 겹쳐서 합계를 표시하지 않았어요.",
                    link=_compare_link(wp, p))
            return
        mst.say(f"{p[:4]}년 {month_label(p)} — 실지급 {_period_amount(s)} · 직원 {s['n'] - len(s['ex'])}명\n"
                + state
                + (f"\n이의제기 {len(disp)}건" if disp else ""),
                link={"href": url_for("co_send", wp=wp, period=p), "label": "이 달 명세서 목록"})
    elif a == "dispute_status":
        no = str(g.get("no", ""))
        d = mst.dispute(int(no)) if re.fullmatch(r"[1-9][0-9]{0,8}", no) else None
        if not d or g.get("status") not in ("확인 중", "정정 완료") or d["status"] in ("정정 완료", g["status"]):
            return
        rec = _dispute_record(mst, d)
        if not rec:
            mst.say("접수 당시 명세서가 바뀌어 처리하지 않았어요. 직원과 수정본을 먼저 확인해 주세요.",
                    link={"href": url_for("mobile.month", period=d["period"]), "label": "직원별로 보기"})
        else:
            d["status"] = g["status"]
            d["history"].append({"at": AS._now(), "what": g["status"]})
            if g["status"] == "정정 완료":
                token = _notice(mst, rec, "정정 안내")
                mst.data["alimtalk"][token]["follow_up"] = d["no"]
                mst.say(f"#{d['no']} {d['name']}님께 ‘정정했어요’ 알림톡을 다시 보냈어요 (모의).")
            else:
                mst.say(f"#{d['no']} 상태를 ‘{g['status']}’(으)로 바꿨어요. {d['name']}님 화면에도 보여요.")
    elif a in ("alert_ok", "alerts_ok", "alert_ask", "alert_roster"):
        p, wp = g.get("period"), P.get("company")
        if not wp or not AS.valid_period(p):
            return
        if a == "alerts_ok":
            items = _report_items(mst, p)
        elif a == "alert_ok":
            items = [x for x in open_alerts(mst, p) if x["state"] == "asked" and x["code"] == g.get("code")]
            if len(items) != 1:
                items = []
        else:
            items = []  # 이전 화면에 남은 연락처 자동 입력·바로 문의 단추
        if (not items or (wp, p) in R.STATE.get("file_scope", {})
                or g.get("revision") != _alert_revision(mst, p, items)):
            mst.say("확인할 내용이 바뀌어 반영하지 않았어요. 새로 온 항목까지 다시 확인해 주세요.")
            return
        for item in items:
            item.update(state="ok", resolved="사장님 확인")
        R.STORE.log({"event": "특이점 확인", "by": "담당자", "workplace": wp, "period": p,
                     "revision": g["revision"], "reason": " / ".join(x["title"] for x in items)})
        mst.say(f"{month_label(p)} 평소와 다른 점 {len(items)}가지를 확인한 것으로 기록했어요.")
        if not open_alerts(mst, p):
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
            chips, kind="dispute", link={"href": f"/m/dispute/{d['no']}/review", "label": "명세서·원본 보기"})


@bp.get("/m/dispute/<int:no>/review")
def dispute_review(no):
    R._ensure()
    mst = M()
    d = mst.dispute(no) or abort(404)
    rec = _dispute_record(mst, d)
    if not rec:
        return redirect(url_for("mobile.month", period=d["period"]))
    return redirect(url_for("review_view", rid=rec.record_id))


# ───────────────────────── 직원 쪽 (알림톡에서 여는 화면)

@bp.route("/m/sent/<period>")
def employee_list(period):
    """시연용: 이번 달 알림톡을 받은 직원 목록 (실제로는 각자 휴대폰)."""
    R._ensure()
    mst = M()
    rows = []
    for token, notice in mst.data["alimtalk"].items():
        if notice["period"] != period:
            continue
        info = dict(company=notice.get("workplace"), pay_date=notice.get("pay_date"),
                    phone=notice.get("phone"), available=bool(_notice_hit(notice) or _newer_token(mst, notice)))
        rows.append((token, notice, info))
    return render_template("employee_list.html", rows=rows, period=period, month=month_label(period),
                           year=period[:4], m=int(period[5:7]) if len(period) >= 7 and period[5:7].isdigit() else period)


def _matching_statement(a):
    """같은 파일명과 행 번호로 교체돼도 발송한 내용과 같은 명세서만 연다."""
    hit = R.STATE["index"].get(a["rid"])
    return hit if (hit and hit[1].status == Status.CONFIRMED
                   and delivery.version(hit[1]) == a.get("version")) else None


def _newer_token(mst, a):
    """다른 직원의 동명 알림톡으로 넘어가지 않게 발송 때 기록한 식별 근거를 대조한다."""
    if not a.get("person") or a["person"].endswith("|"):
        return None
    for token, other in reversed(list(mst.data["alimtalk"].items())):
        if (other.get("person") == a["person"] and other.get("workplace") == a.get("workplace")
                and other.get("identity") == a.get("identity") and _matching_statement(other)):
            return token
    return None


def _notice_hit(a):
    """파일명이나 행 위치만 바뀐 경우 원래 보낸 내용이 정확히 한 건일 때 다시 연결한다."""
    if hit := _matching_statement(a):
        return hit
    hits = [(key, r) for key, r in company_recs(a.get("workplace"), a["period"])
            if r.status == Status.CONFIRMED and delivery.version(r) == a.get("version")
            and r.record_id in R.STATE["index"]]
    return hits[0] if len(hits) == 1 else None


def _rebind(mst, a):
    hit = _notice_hit(a)
    if not hit:
        return False
    a["rid"] = hit[1].record_id
    return True


@bp.route("/e/<token>")
def employee(token):
    R._ensure()
    mst = M()
    a = mst.data["alimtalk"].get(token) or abort(404)
    hit = _matching_statement(a)
    if not hit and (newer := _newer_token(mst, a)):
        return redirect(url_for("mobile.employee", token=newer, v=request.args.get("v", "")))
    if not hit and _rebind(mst, a):
        mst.save()
        hit = R.STATE["index"].get(a["rid"])
    if not hit:
        return render_template("message.html", title="명세서를 찾을 수 없어요", body="회사 담당자에게 문의해 주세요."), 404
    rec = hit[1]
    office = mst.profile.get("office")
    disputes = [d for d in mst.data["disputes"] if _owns_dispute(mst, d, rec)]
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
    if not _matching_statement(a) and not _rebind(mst, a):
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
        if do == "way_upload":
            P["mail"] = UPLOAD_WAY
            msg = "이제 받은 파일을 메뉴 → ‘급여대장 직접 올리기’로 올려 주세요."
        elif do == "send":
            t = (request.form.get("send_time") or "").strip()
            pct = (request.form.get("alert_pct") or "").strip()
            if not _clock_time(t) or not re.fullmatch(r"[0-9]{1,3}", pct) or not 1 <= int(pct) <= 100:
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
    return render_template("mobile_settings.html", title="설정 · 고치기", P=P, way=way, hosted=hosted(), offs=offices(mst), msg=msg, err=err,
                           roster=P.get("roster", []), pct=P.get("alert_pct", ALERT_PCT_DEFAULT), m=mst.data,
                           ready=mst.stage == "ready", gmail=not R.app.config.get("PT_MODE") and GC.enabled())


def _roster_suggestions(roster, people):
    """기존 명부는 건드리지 않고 식별 근거가 분명한 신규 직원만 빈 행으로 제안한다."""
    numbers = {r["emp_no"] for r in roster if r.get("emp_no")}
    names = [r.employee.name for r in people]
    ids = [r.employee.emp_no for r in people if r.employee.emp_no]
    out = []
    for r in people:
        e = r.employee
        if (not (e.birth or e.emp_no) or r.identity_conflicts
                or e.emp_no and (e.emp_no in numbers or ids.count(e.emp_no) != 1)):
            continue
        others = [delivery.normalize_birth(x.get("birth")) for x in roster if x["name"] == e.name]
        if others or names.count(e.name) > 1:
            # 같은 달에 기존 직원도 그대로 있고, 전원의 생년월일이 뚜렷이 다른 경우만 동명이인으로 제안한다.
            current = [x.employee.birth for x in people if x.employee.name == e.name]
            if (not all(R.valid_birth(b, r.period) for b in current) or len(set(current)) != len(current)
                    or e.birth in others or not set(others) <= set(current)):
                continue
        out.append({"name": e.name, "birth": e.birth or "", "emp_no": e.emp_no or "", "phone": "", "suggested": True})
    return out


@bp.route("/m/roster", methods=["GET", "POST"])
def roster_page():
    """직원 알림톡 번호: 한 줄씩 고치고, 더하고, 지운다 (비운 줄은 지움)."""
    R._ensure()
    mst = M()
    P = mst.profile
    err = None
    setup = mst.stage == "roster"
    rows = P.get("roster", []) or [{"name": n, "birth": b, "emp_no": emp, "phone": ""}
                                   for n, b, emp in _staff(P.get("company"))]
    period = request.args.get("period")
    people = ([r for _, r in company_recs(P.get("company"), period) if r.status != Status.EXCLUDED]
              if period and AS.valid_period(period) else [])
    revision = _batch(mst, people)
    suggested = []
    if (request.method == "GET" and people and not setup and P.get("roster")
            and (P.get("company"), period) not in R.STATE.get("file_scope", {})):
        suggested = _roster_suggestions(rows, people)
        if (not real() and P.get("company") == "데모카페" and mst.data.get("demo_next")
                and all(str(x.get("phone", "")).startswith("010-0000-") for x in rows)):
            used = {str(x.get("phone")).split()[0] for x in rows}
            numbers = (f"010-0000-{i:04}" for i in range(1, 10000) if f"010-0000-{i:04}" not in used)
            for added in suggested:
                added["demo_number"] = next(numbers, "")
        rows = suggested + rows
    preview = False
    if request.method == "POST" and request.form.get("do") == "import":
        imported, err = desk_roster.import_rows(request.files.get("roster"), P.get("company"),
                                                period or current_period(mst))
        if not err:
            rows = imported
            preview = True
    elif request.method == "POST":
        f = request.form
        if (period or "revision" in f) and f.get("revision") != revision:
            return render_template("mobile_roster.html", title="직원 알림톡 번호", rows=rows, m=mst.data,
                                   preview=False, setup=setup, suggested=[], revision=revision,
                                   err="급여대장이나 명부가 바뀌어 저장하지 않았어요. 현재 명부를 다시 확인해 주세요."), 409
        employees = f.getlist("emp_no") or [""] * len(f.getlist("name"))
        if len({len(f.getlist(k)) for k in ("name", "birth", "phone")} | {len(employees)}) != 1:
            return render_template("mobile_roster.html", title="직원 알림톡 번호", rows=rows, m=mst.data,
                                   preview=False, setup=setup, suggested=[], revision=revision,
                                   err="명부 일부가 빠져 저장하지 않았어요. 행마다 각 칸을 확인해 주세요."), 400
        new = [{"name": n.strip(), "birth": delivery.normalize_birth(b), "phone": ph.strip(), "emp_no": emp.strip()}
               for n, b, ph, emp in zip(f.getlist("name"), f.getlist("birth"), f.getlist("phone"), employees) if n.strip()]
        bad = [r["name"] for r in new if r["phone"] and not delivery.target(None, "카카오 알림톡", r["phone"])]
        bad_birth = [r["name"] for r in new if r["birth"] and not R.valid_birth(r["birth"], period)]
        duplicates = delivery.duplicate_targets({i: r["phone"] for i, r in enumerate(new)}, "카카오 알림톡")
        rows = new
        if len({(r["name"], r["birth"], r["emp_no"]) for r in new}) < len(new):
            err = "명부에 같은 직원이 두 번 있어요. 생년월일과 사번을 확인해 주세요."
        elif bad_birth:
            err = f"{', '.join(bad_birth[:8])} 님의 생년월일을 확인해 주세요. YYYY-MM-DD 형식으로 입력해 주세요."
        elif bad:
            err = f"휴대폰 번호를 확인해 주세요: {', '.join(bad)}"
        elif duplicates:
            err = "같은 번호가 여러 줄에 있어 저장하지 않았어요. 표시된 직원의 번호를 확인해 주세요."
        elif setup and not new:
            err = "직원 정보를 입력해 주세요."
        else:
            P["roster"] = new
            R.STORE.log({"event": "직원 번호 수정", "by": "담당자", "workplace": P.get("company"), "reason": f"{len(new)}명"})
            mst.data["flash"] = len(mst.data["messages"])
            if setup:
                _roster_ready(mst)
                mst.save()
                return redirect(url_for("mobile.home") + "#end")
            mst.say(f"직원 알림톡 번호 {len(new)}명을 저장했어요.")
            mst.save()
            if request.args.get("period"):
                return redirect(url_for("mobile.confirm", period=request.args["period"]))
            return redirect(url_for("mobile.settings"))
    duplicates = delivery.duplicate_targets({i: r.get("phone") for i, r in enumerate(rows)}, "카카오 알림톡")
    return render_template("mobile_roster.html", title="직원 알림톡 번호", rows=rows, err=err, m=mst.data,
                           duplicates=duplicates,
                           preview=preview, setup=setup, suggested=suggested, revision=revision)


@bp.post("/m/reset")
def reset():
    """시연 처음부터: 모바일 대화·설정, 모바일로 받은 파일, 그 회사의 조치·규칙·사무소·발송 기록만 지운다."""
    R._ensure()
    R.send_history().check()
    mst = M()
    wp = mst.profile.get("company")
    removed = set()
    for name in mst.data["uploads"]:
        p = os.path.join(R.UPLOADS, name)
        if _mobile_owned(mst, name):
            R.ai_settings.remove_upload(R, p)
            removed.add(name)
    # PC 자료함에 남은 회사의 검토·발송 이력은 유지한다.
    shared = wp and any(os.path.isfile(R.STATE["paths"][k]) for k, r in R._co_records(wp, None))
    if wp and not shared:
        st = R.STORE.data
        st["actions"] = [x for x in st["actions"] if (x.get("ctx") or {}).get("workplace") != wp]
        st["rules"] = [x for x in st["rules"] if x["params"].get("workplace") != wp]
        st.setdefault("offices", {}).pop(wp, None)
        st["inquiries"] = [x for x in st["inquiries"] if x.get("workplace") != wp]
        R.STORE._save()
        R.send_history().remove_company(wp)
    for k in mst.data.get("hidden_samples", []):      # 실제 메일 때문에 목록에서 뺐던 시험 파일은 되돌린다
        R.STORE.unhide_file(k)
    if removed and R.STORE.data.get("file_scope"):
        R.STORE.data["file_scope"] = [x for x in R.STORE.data["file_scope"] if x["new"] not in removed]
        R.STORE._save()
    shutil.rmtree(os.path.join(R.OUT, "mobile"), ignore_errors=True)
    R.load_all()
    return redirect(url_for("mobile.home"))
