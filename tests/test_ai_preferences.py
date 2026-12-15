"""공통 설정에서 고른 모델로만 승인된 제목을 보내는지 실제 업로드 경로로 확인한다."""
import io
import json
from pathlib import Path
import re
import sys

import pytest

from jober_payroll.llm import assist, config, gateway, titles
from jober_payroll.schema import Status

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import ai_settings
import run
from scripts import bench_live as B

SECRET = "dedicated-test-key-1234567890"
URL = "/preferences/ai"


@pytest.fixture
def web(tmp_path, monkeypatch):
    for name, value in dict(JOBER_LLM="1", JOBER_LLM_PROVIDER="openai", JOBER_LLM_CACHE="1",
                            JOBER_LLM_TRUST="1", JOBER_AI_HEADERS="0", JOBER_LLM_DAILY_FILES="4",
                            OPENGATEWAY_API_KEY=SECRET, OPENGATEWAY_API_KEY_FILE="",
                            OPENAI_API_KEY="openai-unit-test-123456789", JOBER_LLM_REPLAY="").items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(run, "OUT", str(tmp_path))
    monkeypatch.setattr(run, "UPLOADS", str(tmp_path/"uploads"))
    monkeypatch.setattr(run, "SEND_LOG", str(tmp_path/"send_log.jsonl"))
    monkeypatch.setattr(run, "STORE", run.RV.Store(str(tmp_path/"review")))
    monkeypatch.setattr(run, "STATE", dict(results={}, index={}, processed_at=None, paths={}))
    monkeypatch.setattr(run, "PRELOAD_SAMPLES", False)
    monkeypatch.setitem(run.app.config, "PT_MODE", False)
    monkeypatch.setitem(run.app.config, "HOSTED", False)
    monkeypatch.setattr(assist, "CACHE_DIR", tmp_path/"cache")
    monkeypatch.setattr(assist, "LOG_DIR", tmp_path/"logs")
    monkeypatch.setattr(assist, "_DAY", {"date": "", "n": 0})
    monkeypatch.setattr(titles, "_PAUSED", {})
    monkeypatch.setattr(config, "transport", lambda *a, **kw: pytest.fail("Unexpected OpenAI request"))
    monkeypatch.setattr(gateway, "exchange", lambda *a, **kw: pytest.fail("Unexpected gateway request"))
    return run.app.test_client()


def form(web, choice):
    html = web.get(URL).get_data(as_text=True)
    assert SECRET not in html and "openai-unit-test" not in html
    return dict(provider=choice, **{k: re.search(f'name="{k}" value="([^"]+)"', html)[1]
                                   for k in ("previous", "token")})


def select(web, choice):
    r = web.post(URL, data=form(web, choice), follow_redirects=True)
    assert r.status_code == 200 and "저장했어요" in r.get_data(as_text=True)
    assert ai_settings.current(run) == choice


def upload(web, path, name="test.xlsx"):
    r = web.post("/upload", data={"file": (io.BytesIO(path.read_bytes()), name),
                                  "ai_at_open": ai_settings.current(run)})
    assert r.status_code == 302
    return run.STATE["results"]["upload:" + name]


def fake_api(monkeypatch, data, provider="sionic-ai", region="global", status="completed", wrong=False,
             model_override=None):
    calls = []
    expected = [B.W.FIELDS[k] + (":"+k if B.W.FIELDS[k] in ("pay", "ded") else "")
                for k in data.cols if B.W.FIELDS[k] != "id"]

    def exchange(ep, key=None, body=None, **kw):
        if ep == "models":
            assert not key and not body
            return dict(data=[dict(id=m, endpoints=["responses"], modalities=dict(input=["text"]),
                                   status="active", providers=[dict(id=provider, region="global")])
                              for m in config.GATEWAY_MODELS.values()])
        assert ep == "responses" and key == SECRET
        assert set(json.loads(body["input"])) == set(B.EN.values())
        assert body == {**titles.request(body["model"], json.loads(body["input"])),
                        "extra": {"debug": ["routing"]}}
        calls.append(body["model"])
        return dict(model=model_override or body["model"], status=status, usage={"input_tokens": 14},
                    debug={"routing": [dict(status="succeeded", provider="sionic-ai", region=region)]},
                    output=[dict(type="message", content=[dict(type="output_text",
                            text=json.dumps(["net"]*7 if wrong else expected))])])
    monkeypatch.setattr(gateway, "exchange", exchange)
    return calls


def test_pc_mobile_roundtrip_and_old_files_do_not_change_provider(web, tmp_path, monkeypatch):
    assert ai_settings.current(run) == "openai"
    assert URL in web.get("/admin").get_data(as_text=True)
    assert URL in web.get("/m/settings").get_data(as_text=True)
    path, data = B.make_case(tmp_path, 6121510, "english", 1)
    calls = fake_api(monkeypatch, data)
    for key in ("ergo", "deepseek"):
        select(web, key)
        assert config.PROVIDERS[key] in web.get("/m/settings").get_data(as_text=True)
        result = upload(web, path, key+".xlsx")
        assert result.llm["adopted"] and result.llm["model"] == config.GATEWAY_MODELS[key]
        assert len(result.records) == len(data.rows)
        assert all(r.status == Status.REVIEW and assist.TRUST_Q in r.questions for r in result.records)
        run.load_all()
        assert run.STATE["results"]["upload:"+key+".xlsx"].llm["source"] == "캐시"
    select(web, "openai")
    run.load_all()
    assert [r.ai_provider for r in run.STATE["results"].values()] == ["deepseek", "ergo"]
    assert calls == list(config.GATEWAY_MODELS.values())
    assert assist._DAY["n"] == 2
    for p in [*(tmp_path/"ai").rglob("*"), *(tmp_path/"cache").rglob("*")]:
        if p.is_file():
            contents = p.read_text("utf8")
            assert SECRET not in contents and data.sheet not in contents and data.rows[0]["성명"] not in contents


@pytest.mark.parametrize("bad", [dict(provider="other"), dict(region="us"), dict(status="incomplete"),
                                 dict(wrong=True), dict(model_override="other")])
def test_untrusted_route_or_response_never_falls_back(web, tmp_path, monkeypatch, bad):
    path, data = B.make_case(tmp_path, 6121510, "english", 1)
    calls = fake_api(monkeypatch, data, **bad)
    select(web, "deepseek")
    result = upload(web, path)
    assert not result.records and not result.llm["adopted"] and run._unread()[0][1] == result.llm["notice"]
    run.load_all()
    assert len(calls) == (0 if "provider" in bad else 1)
    select(web, "openai")
    run.load_all()
    assert not run.STATE["results"]["upload:test.xlsx"].records


def test_unknown_title_and_no_key_are_local(web, tmp_path, monkeypatch):
    select(web, "ergo")
    path, data = B.make_case(tmp_path, 6121510, "english", 1)
    book = B.load_workbook(path)
    book.active.cell(data.first-1, data.cols["기본급"], "Contract Pay 개인 정보")
    book.save(path)
    book.close()
    assert "보내지 않았어요" in upload(web, path).llm["notice"]
    monkeypatch.setenv("OPENGATEWAY_API_KEY", "")
    assert web.post(URL, data=form(web, "deepseek")).status_code == 400
    path, _ = B.make_case(tmp_path, 6121510, "english", 1)
    assert "키" in upload(web, path, "next.xlsx").llm["notice"]
    assert assist._DAY["n"] == 0


def test_cross_tab_settings_and_upload_protection(web):
    old = form(web, "ergo")
    assert web.post(URL, data={**old, "provider": "anything"}).status_code == 400
    assert web.post(URL, data={**old, "token": "no"}).status_code == 403
    select(web, "deepseek")
    assert web.post(URL, data=old).status_code == 409
    for url in ("/upload", "/m/upload", "/file/upload:test.xlsx/replace"):
        assert web.post(url, data={"ai_at_open": "openai"}).status_code == 409
    assert ai_settings.current(run) == "deepseek"
    assert not Path(run.UPLOADS).exists()


def test_master_switch_pt_replay_and_rules(web, tmp_path, monkeypatch):
    data = form(web, "ergo")
    monkeypatch.setitem(run.app.config, "PT_MODE", True)
    assert web.post(URL, data=data).status_code == 403
    monkeypatch.setitem(run.app.config, "PT_MODE", False)
    monkeypatch.setenv("JOBER_LLM", "0")
    assert web.post(URL, data=data).status_code == 403
    monkeypatch.delenv("JOBER_LLM")
    assert ai_settings.current(run) == "off"
    select(web, "ergo")
    monkeypatch.setenv("JOBER_LLM_REPLAY", "test-only")
    path, _ = B.make_case(tmp_path, 6121510, "english", 1)
    assert not upload(web, path).records
    select(web, "off")
    run.load_all()
    assert not upload(web, path, "rules.xlsx").llm


def test_existing_openai_default_is_preserved_and_pinned(web, tmp_path, monkeypatch):
    calls = []
    def stub(path, result, cfg):
        assert cfg.provider == "openai" and cfg.mode == "cascade"
        calls.append(cfg.cache_only)
    monkeypatch.setattr(assist, "assist", stub)
    path, _ = B.make_case(tmp_path, 6121510, "english", 1)
    upload(web, path)
    select(web, "ergo")
    assert calls == [False]
    run.load_all()
    assert calls == [False, True]


def test_daily_limit_and_key_file(web, tmp_path, monkeypatch):
    keyfile = tmp_path/"key"
    keyfile.write_text(SECRET, encoding="utf-8-sig")
    monkeypatch.setenv("OPENGATEWAY_API_KEY", "")
    monkeypatch.setenv("OPENGATEWAY_API_KEY_FILE", str(keyfile))
    assert gateway.api_key() == SECRET
    monkeypatch.setenv("JOBER_LLM_DAILY_FILES", "1")
    select(web, "ergo")
    path, data = B.make_case(tmp_path, 6121510, "english", 1)
    calls = fake_api(monkeypatch, data)
    assert upload(web, path).llm["adopted"]
    select(web, "deepseek")
    assert "상한" in upload(web, path, "other.xlsx").llm["notice"]
    assert len(calls) == 1


def test_new_upload_after_explicit_removal_uses_current_model(web, tmp_path, monkeypatch):
    path, data = B.make_case(tmp_path, 6121510, "english", 1)
    calls = fake_api(monkeypatch, data)
    select(web, "off")
    assert not upload(web, path).records
    select(web, "ergo")
    assert not upload(web, path).records
    assert web.post("/file/upload:test.xlsx/remove").status_code == 302
    assert upload(web, path).llm["adopted"]
    assert calls == [config.GATEWAY_MODELS["ergo"]]


def test_broken_preference_does_not_fall_back_to_openai(web, tmp_path, monkeypatch):
    select(web, "ergo")
    (tmp_path/"ai"/"provider").write_text("removed-model", encoding="utf8")
    path, _ = B.make_case(tmp_path, 6121510, "english", 1)
    assert not upload(web, path).llm
    assert ai_settings.current(run) == "off"


def test_mobile_upload_uses_shared_preference_and_disclosure(web, tmp_path, monkeypatch):
    monkeypatch.setitem(run.app.config, "HOSTED", True)
    select(web, "deepseek")
    page = web.get("/admin").get_data(as_text=True)
    assert "OpenGateway" in page and "OpenAI" not in page
    path, data = B.make_case(tmp_path, 6121510, "english", 1)
    calls = fake_api(monkeypatch, data)
    response = web.post("/m/upload", data={"ai_at_open": "deepseek", "file": (io.BytesIO(path.read_bytes()), "mobile.xlsx")})
    assert response.status_code == 302
    assert calls == [config.GATEWAY_MODELS["deepseek"]]
    assert run.STATE["results"]["upload:mobile.xlsx"].llm["adopted"]


def test_redirect_and_malformed_key_never_send_openai_credentials(web, monkeypatch):
    assert gateway.NoRedirect().redirect_request(None, None, 307, None, None, "https://example.com") is None
    monkeypatch.setenv("OPENGATEWAY_API_KEY", "bad key")
    assert not ai_settings.key_present("ergo") and ai_settings.key_present("openai")
    assert web.post(URL, data=form(web, "deepseek")).status_code == 400
