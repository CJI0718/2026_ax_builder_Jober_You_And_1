"""인터넷 공개용 시작점 app/server.py (docs/24)와 AI 사용 상한."""
import base64
import os
import sys

import pytest
from werkzeug.test import Client

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "app"))
import server  # noqa: E402

PW = "test-password-123"
CASE_A = os.path.join(ROOT, "data", "llm_cases", "회사A_2026-11_급상여대장.pdf")


def _inner(environ, start):
    start("200 OK", [("Content-Type", "text/plain")])
    return [b"inside"]


def _auth(pw):
    return {"Authorization": "Basic " + base64.b64encode(f"team:{pw}".encode()).decode()}


def test_refuses_to_start_without_password(monkeypatch):
    for pw in ("", "short"):
        monkeypatch.setenv("JOBER_PASSWORD", pw)
        with pytest.raises(RuntimeError):
            server.create()


def test_gate():
    c = Client(server.Gate(_inner, PW))
    assert c.get("/healthz").status_code == 200
    r = c.get("/")
    assert r.status_code == 401 and b"inside" not in r.data
    assert c.get("/", headers=_auth("wrong-password")).status_code == 401
    assert c.get("/", headers={"Authorization": "Basic %%%"}).status_code == 401
    assert c.get("/", headers=_auth(PW)).data == b"inside"
    assert c.post("/", headers={**_auth(PW), "Origin": "https://evil.example"}).status_code == 403
    assert c.post("/", headers={**_auth(PW), "Origin": "http://localhost"}).status_code == 200


@pytest.mark.skipif(not os.path.isfile(CASE_A), reason="회사A 없음")
def test_unsolved_file_is_not_sent_twice_and_daily_cap(tmp_path, monkeypatch):
    from jober_payroll.extract import extract_file
    from jober_payroll.llm import assist as A, config as C
    monkeypatch.setattr(A, "CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(A, "_TRIED", {})
    monkeypatch.setattr(A, "_DAY", {"date": "", "n": 0})
    calls = []
    empty = lambda body: calls.append(1) or {"answers": [], "usage": {}}

    def go(**kw):
        res = extract_file(CASE_A)
        A.assist(CASE_A, res, transport=empty, cfg=C.Config(mode="decisions", **kw), log_dir=str(tmp_path))
        return res
    go()
    n = len(calls)
    assert n > 0
    go()
    assert len(calls) == n                 # 같은 파일은 다시 보내지 않는다
    res = go(cache=False, daily_files=1)   # 오늘 1개를 이미 썼다
    assert len(calls) == n and any("상한" in x for x in res.skipped)
