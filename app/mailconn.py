"""메일함 읽기 (IMAP + 앱 비밀번호) — 네이버·Gmail·그 밖의 IMAP 메일. 읽기 전용.

원칙 (docs/05 2026-12-08)
- 받은편지함을 **읽기 전용**으로 연다 (`select(readonly=True)` + `BODY.PEEK[]`) → 읽음 표시·삭제·이동을 하지 않는다.
- 앱 비밀번호는 사용자가 앱 화면에 직접 넣고, 윈도우 자격 증명 관리자(keyring)에 둔다. 저장소·.env·로그에 남기지 않는다.
- 본문은 원문 그대로 보여 줄 줄만 고른다. 본문 숫자로 명세서 금액을 바꾸지 않는다 (금액은 첨부 원본 칸에서만).
"""
from __future__ import annotations

import email
import imaplib
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email import policy
from email.utils import parseaddr, parsedate_to_datetime
from html.parser import HTMLParser

PROVIDERS = {
    "네이버 메일": {"host": "imap.naver.com", "port": 993, "how": [
        "네이버 메일 → 환경설정 → POP3/IMAP 설정 → IMAP ‘사용함’ → 저장 (처음 한 번만)"]},
    "Gmail": {"host": "imap.gmail.com", "port": 993, "how": [
        "구글 계정 → 보안 → ‘2단계 인증’ 켜기",
        "구글 계정 → 보안 → ‘앱 비밀번호’에서 하나 만들기 (16자리)",
        "아래 칸에는 Gmail 주소와 그 앱 비밀번호를 넣어요 (구글 로그인 비밀번호 아님)"]},
    "다른 메일": {"host": "", "port": 993, "how": [
        "쓰는 메일의 설정에서 IMAP 사용을 켜요",
        "아래 칸에 IMAP 서버 주소(예: imap.daum.net)와 메일 주소·비밀번호를 넣어요"]},
}
KEYRING_SERVICE = "jober-mail"
FILE_EXT = (".xlsx", ".xlsm", ".xls", ".csv", ".pdf", ".docx", ".hwpx", ".hwp", ".png", ".jpg", ".jpeg", ".tif", ".tiff")
PAYROLL_WORDS = re.compile(r"급여|급상여|급/상여|임금|월급|상여대장|payroll|salary", re.I)
NOTE_WORDS = re.compile(r"특이|차이|변경|수정|추가|누락|확인|정산|보너스|bonus|retention|gross|그로스|상여|퇴사|입사|소급|휴직|"
                        r"반영|업데이트|일치|다릅|틀|오류|공제|수당|보험|소득세|원\b|\d[\d,]*\s*원", re.I)
QUOTE_START = re.compile(r"^(-{2,}\s*(original message|원본 메시지|forwarded message)|from:|보낸 사람:|보낸사람:|"
                         r"on .+ wrote:|.+님이 작성:|-----)", re.I)


class MailError(Exception):
    """사용자에게 보여 줄 말이 담긴 오류 (비밀번호는 담지 않는다)."""


@dataclass
class Mail:
    uid: str
    msg_id: str
    from_addr: str
    from_name: str
    subject: str
    date: str                       # ISO
    body: str
    attachments: list = field(default_factory=list)   # [(파일 이름, bytes)]

    def files(self):
        return [(n, b) for n, b in self.attachments if os.path.splitext(n)[1].lower() in FILE_EXT]

    def looks_payroll(self):
        names = " ".join(n for n, _ in self.files())
        return bool(self.files()) and bool(PAYROLL_WORDS.search(f"{self.subject} {names} {self.body[:400]}"))


# ───────────────────────── 접속

def _connect(host, port):          # 시험에서 가짜 서버로 바꿔 끼운다
    return imaplib.IMAP4_SSL(host, port, timeout=20)


def server_for(provider, host=""):
    p = PROVIDERS.get(provider) or PROVIDERS["다른 메일"]
    h = (host or p["host"]).strip()
    if not h:
        raise MailError("IMAP 서버 주소를 넣어 주세요 (예: imap.daum.net).")
    return h, p["port"]


def open_box(provider, addr, password, host=""):
    h, port = server_for(provider, host)
    try:
        im = _connect(h, port)
    except OSError as e:
        raise MailError(f"메일 서버({h})에 연결하지 못했어요. 인터넷 연결이나 서버 주소를 확인해 주세요. ({type(e).__name__})")
    users = [addr]
    if provider == "네이버 메일" and addr.lower().endswith("@naver.com"):
        users.append(addr.split("@")[0])          # 네이버는 아이디만으로 로그인하는 경우도 있어서
    last = None
    for u in users:
        try:
            im.login(u, password)
            break
        except imaplib.IMAP4.error as e:
            last = e
    else:
        try:
            im.logout()
        except Exception:
            pass
        raise MailError("로그인이 안 됐어요. ① 메일 설정에서 IMAP을 켰는지 ② 앱 비밀번호(네이버: 애플리케이션 비밀번호)를 "
                        "넣었는지 확인해 주세요." + (f" (서버 답: {str(last)[:80]})" if last else ""))
    typ, _ = im.select("INBOX", readonly=True)
    if typ != "OK":
        im.logout()
        raise MailError("받은편지함을 열지 못했어요.")
    return im


def test_login(provider, addr, password, host=""):
    im = open_box(provider, addr, password, host)
    try:
        im.logout()
    except Exception:
        pass
    return True


# ───────────────────────── 비밀번호 보관 (윈도우 자격 증명 관리자)

def save_secret(addr, password):
    import keyring
    keyring.set_password(KEYRING_SERVICE, addr, password)


def load_secret(addr):
    import keyring
    return keyring.get_password(KEYRING_SERVICE, addr)


def forget_secret(addr):
    import keyring
    try:
        keyring.delete_password(KEYRING_SERVICE, addr)
    except Exception:
        pass


# ───────────────────────── 읽기

class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script"):
            self.skip += 1
        if tag in ("br", "p", "div", "li", "tr", "h1", "h2", "h3"):
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("style", "script"):
            self.skip -= 1
        if tag in ("p", "div", "li", "tr"):
            self.out.append("\n")

    def handle_data(self, d):
        if not self.skip:
            self.out.append(d)


def html_to_text(h):
    p = _Text()
    p.feed(h)
    return re.sub(r"\n{3,}", "\n\n", "".join(p.out).replace("\xa0", " "))


def parse(uid, raw) -> Mail:
    m = email.message_from_bytes(raw, policy=policy.default)
    name, addr = parseaddr(str(m.get("from", "")))
    try:
        dt = parsedate_to_datetime(str(m.get("date"))).astimezone(timezone.utc).isoformat(timespec="seconds")
    except Exception:
        dt = ""
    body = ""
    part = m.get_body(preferencelist=("plain", "html"))
    if part is not None:
        try:
            c = part.get_content()
        except Exception:
            c = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "replace")
        body = html_to_text(c) if part.get_content_type() == "text/html" else c
    atts = []
    for a in m.iter_attachments():
        fn = a.get_filename()
        if fn:
            atts.append((os.path.basename(fn.replace("\\", "/")), a.get_payload(decode=True) or b""))
    return Mail(str(uid), str(m.get("message-id", "") or f"uid-{uid}"), addr.lower(), name or addr, str(m.get("subject", "")),
                dt, body, atts)


def _uids(im, *criteria):
    typ, data = im.uid("search", None, *criteria)
    if typ != "OK" or not data or not data[0]:
        return []
    return data[0].split()


def _fetch(im, uid):
    typ, data = im.uid("fetch", uid, "(BODY.PEEK[])")     # PEEK: 읽음 표시를 바꾸지 않는다
    for it in data or []:
        if isinstance(it, tuple) and len(it) == 2:
            return it[1]
    return None


def fetch(provider, addr, password, host="", sender=None, days=120, limit=60, skip=()):
    """최근 메일 (새 것부터). sender가 있으면 그 주소에서 온 것만. skip: 이미 처리한 Message-ID."""
    im = open_box(provider, addr, password, host)
    try:
        since = (datetime.now() - timedelta(days=days)).strftime("%d-%b-%Y")
        crit = ["SINCE", since] + (["FROM", f'"{sender}"'] if sender else [])
        out = []
        for uid in reversed(_uids(im, *crit)[-limit:]):
            raw = _fetch(im, uid)
            if raw is None:
                continue
            m = parse(uid.decode() if isinstance(uid, bytes) else uid, raw)
            if sender and m.from_addr != sender.lower():
                continue
            if m.msg_id in skip:
                continue
            out.append(m)
        return out
    finally:
        try:
            im.logout()
        except Exception:
            pass


def find_offices(mails):
    """급여대장을 보내는 곳 후보: 급여 낱말 + 읽을 수 있는 첨부가 있는 메일을 보낸 주소별로 묶는다 (많은 순)."""
    by = {}
    for m in mails:
        if not m.looks_payroll():
            continue
        x = by.setdefault(m.from_addr, {"addr": m.from_addr, "name": m.from_name, "n": 0, "last": m})
        x["n"] += 1
        if m.date > x["last"].date:
            x["last"] = m
    return sorted(by.values(), key=lambda x: (-x["n"], x["addr"]))


# ───────────────────────── 본문에서 담당자에게 보여 줄 줄 (원문 그대로)

def body_lines(body, limit=14):
    """답장 인용·빈 줄을 빼고 본문 줄을 원문 그대로. 인사·서명도 남기되 많으면 앞에서 limit줄."""
    out = []
    for ln in (body or "").splitlines():
        s = ln.strip()
        if QUOTE_START.match(s):
            break
        if not s or s.startswith(">"):
            continue
        out.append(s)
    return out[:limit]


def note_lines(body, names=()):
    """특이사항으로 보이는 줄: 낱말 규칙(차이·변경·정산·보너스·원 금액 등) 또는 직원 이름이 나오는 줄. 원문 그대로."""
    lines = body_lines(body, limit=40)
    out = []
    for s in lines:
        who = sorted({n for n in names if n and len(n) >= 2 and n in s})
        if NOTE_WORDS.search(s) or who:
            out.append({"text": s, "names": who})
    return out[:10]


# ───────────────────────── 메일 서명에서 연락처 (원문에 있는 것만 — 지어내지 않음)

PHONE = re.compile(r"(?<!\d)(0\d{1,2}|1[5-9]\d{2})[-.)\s]?(\d{3,4})[-.\s]?(\d{4})(?!\d)")
FAX_WORDS = re.compile(r"팩스|fax|\bF[.:)]", re.I)
MOBILE_WORDS = re.compile(r"휴대|핸드폰|모바일|mobile|\bHP\b|\bM[.:)]", re.I)
TITLE_NAME = re.compile(r"(세무사|노무사|회계사)\s*([가-힣]{2,4})(?![가-힣])|([가-힣]{2,4})\s*(세무사|노무사|회계사)(?![가-힣])")


def find_contact(body):
    """서명·본문에서 전화번호와 '세무사 홍길동' 같은 이름을 찾는다. 팩스는 뺀다. 원문에 없는 값은 만들지 않는다.
    → {"phones": [{"num", "kind"}], "person": "홍길동" | "", "title": "세무사" | ""}"""
    phones, person, title = [], "", ""
    for s in body_lines(body, limit=60):
        for m in PHONE.finditer(s):
            if FAX_WORDS.search(s[:m.start()][-8:]):          # 번호 바로 앞 글자만 본다 (T. … F. … 가 한 줄에 있어도)
                continue
            num = "-".join(g for g in m.groups())
            if not any(p["num"] == num for p in phones):
                kind = "휴대폰" if num.startswith("010") or MOBILE_WORDS.search(s) else "사무실"
                phones.append({"num": num, "kind": kind})
        if not person:
            t = TITLE_NAME.search(s)
            if t and (t.group(2) or t.group(3)) not in ("사무소", "법인", "담당", "드림", "올림"):
                person, title = (t.group(2), t.group(1)) if t.group(1) else (t.group(3), t.group(4))
    return {"phones": phones[:3], "person": person, "title": title}
