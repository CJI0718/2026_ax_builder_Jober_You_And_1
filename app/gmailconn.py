"""Gmail — 'Google로 계속하기'(OAuth) 한 번으로 연결. 권한은 gmail.readonly(메일 보기만).

원칙 (docs/05 2026-12-08)
- 사장님은 구글 화면에서 '허용'만 누른다. 비밀번호를 우리 앱에 넣지 않는다.
- 구글 앱 정보(GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET)는 환경변수나 .env(git 제외)에만.
- 구글이 준 refresh token은 윈도우 자격 증명 관리자(keyring, mailconn.save_secret)에만. 상태 파일·로그에 남기지 않는다.
- 메일은 Gmail API로 '보기'만 한다 (읽음 표시·삭제·보내기 권한 자체를 받지 않음).
- 준비 순서: docs/22_구글_메일연결_준비.md
"""
from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

import mailconn as MC

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
CALLBACK_PATH = "/m/mail/google/callback"
_cache = {}                     # addr → (access token, 만료 시각) — 메모리에만


def _env(key):
    """환경변수 → 없으면 저장소 루트의 .env (KEY=VALUE 줄)."""
    v = os.environ.get(key)
    if v:
        return v.strip()
    p = os.path.join(ROOT, ".env")
    if os.path.exists(p):
        with open(p, encoding="utf-8-sig") as f:
            for ln in f:
                k, _, val = ln.strip().partition("=")
                if k.strip() == key and val.strip():
                    return val.strip().strip('"').strip("'")
    return ""


def enabled():
    return bool(_env("GOOGLE_CLIENT_ID") and _env("GOOGLE_CLIENT_SECRET"))


def redirect_uri(port=None):
    return _env("GOOGLE_REDIRECT_URI") or f"http://localhost:{port or os.environ.get('PORT', 5000)}{CALLBACK_PATH}"


def auth_url(state, redirect, login_hint=""):
    q = {"client_id": _env("GOOGLE_CLIENT_ID"), "redirect_uri": redirect, "response_type": "code", "scope": SCOPE,
         "access_type": "offline", "prompt": "consent", "state": state}
    if login_hint:
        q["login_hint"] = login_hint
    return AUTH_URL + "?" + urllib.parse.urlencode(q)


# ───────────────────────── HTTP (시험에서 가짜로 바꿔 끼운다)

def _http(method, url, data=None, token=None):
    """→ (상태 코드, JSON dict)."""
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if body is not None:
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except OSError as e:
        raise MC.MailError(f"구글 서버에 연결하지 못했어요. 인터넷 연결을 확인해 주세요. ({type(e).__name__})")


def _key(addr):
    return f"google:{addr.lower()}"


def connect(code, redirect):
    """구글이 돌려준 code → 토큰. 메일 주소를 돌려주고 refresh token은 keyring에만 둔다."""
    st, tok = _http("POST", TOKEN_URL, {"code": code, "client_id": _env("GOOGLE_CLIENT_ID"),
                                         "client_secret": _env("GOOGLE_CLIENT_SECRET"), "redirect_uri": redirect,
                                         "grant_type": "authorization_code"})
    if st != 200 or "access_token" not in tok:
        raise MC.MailError("구글 연결을 마치지 못했어요. 다시 ‘Google로 계속하기’를 눌러 주세요."
                           + (f" (구글 답: {tok.get('error')})" if tok.get("error") else ""))
    if SCOPE not in (tok.get("scope") or SCOPE).split():
        raise MC.MailError("메일 보기 권한에 체크가 빠졌어요. 다시 연결하면서 ‘이메일 보기’를 허용해 주세요.")
    st, prof = _http("GET", f"{API}/profile", token=tok["access_token"])
    if st != 200 or not prof.get("emailAddress"):
        raise MC.MailError("Gmail 주소를 확인하지 못했어요. 이 구글 계정에 Gmail이 있는지 확인해 주세요.")
    addr = prof["emailAddress"].lower()
    if tok.get("refresh_token"):
        MC.save_secret(_key(addr), tok["refresh_token"])
    _cache[addr] = (tok["access_token"], time.time() + int(tok.get("expires_in", 3600)) - 60)
    return addr


def _access(addr):
    addr = addr.lower()
    t = _cache.get(addr)
    if t and t[1] > time.time():
        return t[0]
    rt = MC.load_secret(_key(addr))
    if not rt:
        raise MC.MailError("구글 연결 정보가 없어요. 메뉴에서 Gmail을 다시 연결해 주세요.")
    st, tok = _http("POST", TOKEN_URL, {"refresh_token": rt, "client_id": _env("GOOGLE_CLIENT_ID"),
                                         "client_secret": _env("GOOGLE_CLIENT_SECRET"), "grant_type": "refresh_token"})
    if st != 200 or "access_token" not in tok:
        raise MC.MailError("구글 연결이 만료됐어요 (시험용 구글 앱은 약 7일마다). ‘Google로 계속하기’로 다시 연결해 주세요.")
    _cache[addr] = (tok["access_token"], time.time() + int(tok.get("expires_in", 3600)) - 60)
    return tok["access_token"]


def forget(addr):
    _cache.pop(addr.lower(), None)
    MC.forget_secret(_key(addr))


def fetch(addr, sender=None, days=120, limit=60, skip=()):
    """최근 메일 (새 것부터) → mailconn.Mail 목록. sender가 있으면 그 주소에서 온 것만."""
    tok = _access(addr)
    q = f"in:inbox newer_than:{days}d" + (f" from:{sender}" if sender else "")
    st, res = _http("GET", f"{API}/messages?" + urllib.parse.urlencode({"q": q, "maxResults": limit}), token=tok)
    if st == 401:
        _cache.pop(addr.lower(), None)
        raise MC.MailError("구글 연결이 만료됐어요. ‘Google로 계속하기’로 다시 연결해 주세요.")
    if st != 200:
        raise MC.MailError(f"Gmail 메일 목록을 가져오지 못했어요 (코드 {st}).")
    out = []
    for it in res.get("messages") or []:
        st, m = _http("GET", f"{API}/messages/{it['id']}?format=raw", token=tok)
        if st != 200 or not m.get("raw"):
            continue
        raw = base64.urlsafe_b64decode(m["raw"] + "=" * (-len(m["raw"]) % 4))
        mail = MC.parse(it["id"], raw)
        if sender and mail.from_addr != sender.lower():
            continue
        if mail.msg_id in skip:
            continue
        out.append(mail)
    return out
