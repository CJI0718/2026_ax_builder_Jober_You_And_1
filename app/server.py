"""인터넷에 올릴 때의 시작점 (docs/24) — run.py 앱 앞에 비밀번호·한 번에 한 요청·출처 확인을 씌운다.

로컬에서는 예전처럼 python app/run.py 를 쓴다. 서버에서는 gunicorn이 이 파일의 application을 띄운다.
- JOBER_PASSWORD가 없거나 짧으면 시작하지 않는다 (앱 자체에는 로그인이 없으므로 실수로 공개되는 것을 막음)
- 앱은 전역 상태(STATE)를 쓰므로 요청을 하나씩 처리한다. /healthz는 기다리지 않는다
"""
from __future__ import annotations

import base64
import hmac
import os
import sys
import threading
from urllib.parse import urlsplit

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

MIN_PASSWORD = 12
MAX_UPLOAD = 20 * 1024 * 1024


class Gate:
    def __init__(self, app, password: str):
        if len(password or "") < MIN_PASSWORD:
            raise RuntimeError(f"JOBER_PASSWORD를 {MIN_PASSWORD}자 이상으로 정해야 서버를 열 수 있음")
        self.app, self.password, self.lock = app, password.encode(), threading.Lock()

    def _allowed(self, environ) -> bool:
        kind, _, token = environ.get("HTTP_AUTHORIZATION", "").partition(" ")
        if kind.lower() != "basic":
            return False
        try:
            _, sep, pw = base64.b64decode(token, validate=True).partition(b":")
        except ValueError:
            return False
        return bool(sep) and hmac.compare_digest(pw, self.password)

    def __call__(self, environ, start):
        def reply(status, text, *headers):
            body = text.encode()
            start(status, [("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(body))), *headers])
            return [body]

        if environ.get("PATH_INFO") == "/healthz":
            return reply("200 OK", "ok")
        if not self._allowed(environ):
            return reply("401 Unauthorized", "비밀번호가 필요해요", ("WWW-Authenticate", 'Basic realm="Jober", charset="UTF-8"'))
        # 다른 사이트가 로그인된 브라우저로 몰래 보내는 POST를 막는다
        origin = environ.get("HTTP_ORIGIN")
        if environ.get("REQUEST_METHOD") not in ("GET", "HEAD") and origin \
                and urlsplit(origin).netloc != environ.get("HTTP_HOST"):
            return reply("403 Forbidden", "다른 사이트에서 온 요청은 받지 않아요")
        with self.lock:
            return self.app(environ, start)


def create():
    password = os.environ.get("JOBER_PASSWORD", "")
    if len(password) < MIN_PASSWORD:        # 앱을 불러오기 전에 멈춘다
        raise RuntimeError(f"JOBER_PASSWORD를 {MIN_PASSWORD}자 이상으로 정해야 서버를 열 수 있음")
    from run import app
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD
    app.config["HOSTED"] = True             # 공용 링크: 평가자들이 화면을 함께 쓴다 → 실제 메일함 연결은 열지 않음 (mobile.hosted)
    return Gate(app, password)
