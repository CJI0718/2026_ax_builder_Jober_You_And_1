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
CASE_A = os.environ.get("JOBER_TEST_CASE_A") or os.path.join(ROOT, "data", "llm_cases", "회사A_2026-11_급상여대장.pdf")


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


@pytest.fixture
def web(tmp_path, monkeypatch):
    """업로드 폴더를 임시 폴더로 바꾼 앱."""
    import run
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setattr(run, "UPLOADS", str(tmp_path / "uploads"))
    monkeypatch.setattr(run, "STORE", run.RV.Store(str(tmp_path / "review")))
    monkeypatch.setattr(run, "PRELOAD_SAMPLES", False)
    monkeypatch.setattr(run, "STATE", {"results": {}, "index": {}, "processed_at": None, "paths": {}})
    return run, run.app.test_client()


def _post(client, path):
    with open(path, "rb") as f:
        return client.post("/upload", data={"file": (f, os.path.basename(path))}, follow_redirects=True).get_data(as_text=True)


@pytest.mark.skipif(not os.path.isfile(CASE_A), reason="회사A 없음")
def test_unreadable_upload_says_why_instead_of_looking_reset(web, monkeypatch):
    run, c = web
    page = _post(c, CASE_A)
    assert "읽지 못한 파일 1개" in page and os.path.basename(CASE_A) in page
    assert "아직 올린 급여대장이 없어요" not in page and "파일을 읽었어요" not in page
    res = next(iter(run.STATE["results"].values()))
    for log, want in (("호출 실패: RuntimeError: HTTP 401: b'sk-abc'", "AI 키가 맞지 않아요"), ("호출 실패: RuntimeError: HTTP 429: b''", "한도")):
        monkeypatch.setattr(res, "skipped", [log])
        page = c.get("/?pick=1").get_data(as_text=True)
        assert want in page and "sk-abc" not in page


def test_readable_upload_then_lost_files_are_explained(web):
    import shutil
    run, c = web
    f = os.path.join(ROOT, "data", "raw", "카페소라결_급여대장_2026-11.csv")
    assert "카페소라결" in _post(c, f)
    assert "/c/" in c.get("/").headers["Location"]           # 고른 회사를 기억한다
    c.get("/", follow_redirects=True)
    shutil.rmtree(run.UPLOADS); run.load_all()                # 서버가 다시 켜져 파일이 사라진 상황
    page = c.get("/").get_data(as_text=True)
    assert "카페소라결" in page and "다시 올려 주세요" in page


def test_page_tells_where_files_are_processed(web, monkeypatch):
    _, c = web
    monkeypatch.delenv("JOBER_PASSWORD", raising=False)
    assert "내 PC에서 처리, 외부 전송 없음" in c.get("/?pick=1").get_data(as_text=True)
    monkeypatch.setenv("JOBER_PASSWORD", PW); monkeypatch.setenv("JOBER_LLM", "1")
    page = c.get("/?pick=1").get_data(as_text=True)
    assert "인터넷 시험 서버" in page and "OpenAI" in page and "외부 전송 없음" not in page


FAKE = "sk-proj-FAKE_fake-1234567890"


@pytest.mark.parametrize("raw", [FAKE + "\n", f" {FAKE}\r\n", f'"{FAKE}"', FAKE + "​", "OPENAI_API_KEY=" + FAKE, "﻿" + FAKE])
def test_key_paste_noise_is_removed(monkeypatch, raw):
    from jober_payroll.llm import config as C
    monkeypatch.setenv("OPENAI_API_KEY", raw)
    assert C._key() == FAKE


def test_errors_never_contain_the_key(monkeypatch, capsys):
    import io
    import urllib.error
    import urllib.request
    from jober_payroll.llm import config as C
    monkeypatch.setenv("OPENAI_API_KEY", "키" + FAKE)
    with pytest.raises(RuntimeError) as e:
        C._key()
    assert FAKE not in str(e.value) and "형식 오류" in str(e.value)
    monkeypatch.setenv("OPENAI_API_KEY", FAKE)
    body = ('{"error": {"message": "bad %s", "code": "model_not_found", "type": "invalid_request_error"}}' % FAKE).encode()
    for exc, want in ((urllib.error.HTTPError("u", 400, "x", {}, io.BytesIO(body)), "HTTP 400 model_not_found"),
                      (ValueError(f"Invalid header value b'Bearer {FAKE}'"), "ValueError"),
                      (TimeoutError(FAKE), "TimeoutError")):
        monkeypatch.setattr(urllib.request, "urlopen", lambda *a, _e=exc, **k: (_ for _ in ()).throw(_e))
        with pytest.raises(RuntimeError) as e:
            C.transport(C.Config(), "decisions")({"model": "m"})
        assert want in str(e.value) and FAKE not in str(e.value) + capsys.readouterr().err


def test_unknown_ai_error_is_named_on_the_page(web, monkeypatch):
    run, c = web
    if not os.path.isfile(CASE_A):
        pytest.skip("회사A 없음")
    _post(c, CASE_A)
    res = next(iter(run.STATE["results"].values()))
    monkeypatch.setattr(res, "skipped", ["LLM 보조: 배치표를 찾지 못함 (decisions: 호출 실패: RuntimeError: HTTP 400 model_x → react: 호출 실패)"])
    assert "HTTP 400 model_x" in c.get("/?pick=1").get_data(as_text=True)



@pytest.mark.parametrize("enabled", [True, False])
def test_hosted_upload_discloses_shared_scope_and_only_enabled_ai(web, monkeypatch, enabled):
    run, client = web
    monkeypatch.setitem(run.app.config,"HOSTED",True)
    monkeypatch.setitem(run.app.config,"PT_MODE",False)
    monkeypatch.setenv("JOBER_LLM",str(int(enabled)))
    monkeypatch.delenv("JOBER_PASSWORD",raising=False)
    for path in ("/?pick=1","/admin"):
        html = client.get(path).get_data(as_text=True)
        assert "내 PC에서 처리" not in html and "인터넷 시험 서버" in html
        assert ("OpenAI" in html) == enabled
        assert html.index("공용 시연 · 가상 자료만") < html.index('type="file"')
    import mobile
    state = mobile.M()
    state.set_stage("upload")
    state.say("시연용 급여대장을 올려 주세요.",kind="upload")
    state.save()
    html = client.get("/m").get_data(as_text=True)
    assert "공용 시연 · 가상 자료만" in html
    assert ("OpenAI" in html) == enabled
    monkeypatch.setitem(run.app.config,"PT_MODE",True)
    html = client.get("/?pick=1").get_data(as_text=True)
    assert "공용 시연 · 가상 자료만" not in html and "OpenAI" not in html


def test_busy_reading_does_not_blame_file_or_expose_provider_error(web):
    run, _ = web
    from types import SimpleNamespace
    result = SimpleNamespace(records=[], llm={"retry_after":12}, skipped=["HTTP 503 sensitive-text"])
    why = run.worklist.upload_issue(result)
    assert "잠시 후" in why and "sensitive-text" not in why and "형식" not in why
