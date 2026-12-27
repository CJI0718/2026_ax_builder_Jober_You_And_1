"""추론 전송은 전부 대체한다. 이 테스트는 키나 인터넷이 필요 없다."""
import json
import pytest
from scripts import bench_gateway as G, bench_live as B, report_live
from jober_payroll.llm.agent import Run
from jober_payroll.llm.usage import Usage

MODEL = "gpt-6.2-sol"
BODY = {"model": MODEL, "max_output_tokens": 100}
RAW = {"input_tokens": 1000, "input_tokens_details": {"cached_tokens": 500, "cache_write_tokens": 300},
       "output_tokens": 20, "output_tokens_details": {"reasoning_tokens": 12}}
PRICE = {"prompt": "0.0000001", "completion": "0.0000003"}


def test_usage_subsets_and_real_count(tmp_path):
    u = Usage.parse(RAW, "responses")
    assert u.ordinary == 200
    assert u.nanodollars("responses", MODEL) == 1400000
    assert Usage.parse({"input_tokens": 1000}, "decisions").nanodollars("decisions", "gpt-6-luna") == 100000
    run = Run("dummy", MODEL)
    run.count_usage({"usage": RAW})
    assert run.summary()["cached_in"] == 500 and run.summary()["cache_write_in"] == 300
    with pytest.raises(ValueError):
        run.count_usage({"usage": {**RAW, "input_tokens": 799}})
    assert run.summary()["tokens_in"] == 1000
    meter = B.Meter(tmp_path, 1_000_000_000, 1)
    response = {"model": MODEL, "usage": RAW, "output": "private-value"}
    measured = meter.bind(lambda _: response, "responses", "group")
    assert measured({**BODY, "input": "private-name"}) == response
    with pytest.raises(RuntimeError):
        measured(BODY)
    assert B.totals(tmp_path) == dict(requests=1, nano=1400000, unresolved=0, errors=0)
    assert "private" not in (tmp_path/"requests.jsonl").read_text(encoding="utf8")
    models, groups = report_live.audit(tmp_path)
    assert models[MODEL]["nano"] == groups["group"]["nano"] == 1400000


@pytest.mark.parametrize("bad", [None, {}, {"input_tokens": 1}, {**RAW,"input_tokens": True},
                                 {**RAW,"output_tokens": -1}, {**RAW, "input_tokens_details": []},
                                 {**RAW,"output_tokens": 10}, {**RAW,"input_tokens": 750}])
def test_incomplete_usage(bad):
    with pytest.raises(ValueError):
        Usage.parse(bad, "responses")


@pytest.mark.parametrize("bad", [{"model": "unknown", "usage": RAW}, {"model": MODEL},
                                 {"model": MODEL, "usage": RAW, "service_tier": "priority"}])
def test_unknown_cost_blocks_later_requests(tmp_path, bad):
    measure = B.Meter(tmp_path, 10**9, 3).bind(lambda _: bad, "responses", "group")
    with pytest.raises(ValueError):
        measure(BODY)
    later = B.Meter(tmp_path, 10**9, 3).bind(lambda _: pytest.fail("unexpected call"), "responses", "other")
    with pytest.raises(RuntimeError):
        later(BODY)
    assert B.totals(tmp_path)["errors"] == 1


def test_stop_limit_lock_and_crash(tmp_path):
    def measure(cap=10**9):
        return B.Meter(tmp_path, cap, 6).bind(lambda _: pytest.fail("unexpected call"), "responses", "group")
    with B.exclusive(tmp_path):
        with pytest.raises(SystemExit), B.exclusive(tmp_path):
            pytest.fail("duplicate")
    with pytest.raises(RuntimeError):
        measure(5)(BODY)
    flag = tmp_path/"STOP"
    flag.touch()
    with pytest.raises(RuntimeError):
        measure()(BODY)
    flag.unlink()
    with pytest.raises(ValueError):
        measure()({"model":MODEL})
    B.append_line(tmp_path/"requests.jsonl", event="start", request="test", group="aborted",
                  endpoint="responses", model=MODEL)
    with pytest.raises(RuntimeError):
        measure()(BODY)
    assert B.totals(tmp_path)["unresolved"] == 1
    assert report_live.audit(tmp_path)[0][MODEL]["unknown"] == 1


def model():
    return dict(id=G.RESPONSES["eco"], status="active", providers=[dict(id="sionic-ai", region="global")],
                modalities={"input":["text"]}, endpoints=["responses"], pricing=dict(**PRICE, list=PRICE))


@pytest.mark.parametrize("patch", [{"status":"deprecated"}, {"providers":[]}, {"endpoints":["chat_completions"]},
                                   {"providers":[{"id":"sionic-ai","region":"us"}]},
                                   {"providers":[{"id":"sionic-ai","region":"global"},{"id":"deepseek","region":"global"}]},
                                   {"pricing":{**PRICE,"list":{"prompt":"0","completion":"0.003"}}}])
def test_reject_routing_changes(patch):
    with pytest.raises(ValueError):
        G.candidate([{**model(), **patch}], G.RESPONSES["eco"], "responses")
    with pytest.raises(ValueError):
        G.candidate([model(),model()], G.RESPONSES["eco"], "responses")
    with pytest.raises(ValueError):
        G.candidate([model()], "deepseek/deepseek-flash", "responses")


def test_gateway_local_history_and_meter(tmp_path, monkeypatch):
    captured = []
    def fake(endpoint, key=None, body=None):
        if endpoint == "models":
            assert not key
            return {"data":[model()]}
        assert key == "sample-only" and endpoint == "responses"
        captured.append(body)
        return {"usage":{**RAW,"cost":0.000011}, "model":model()["id"],
                "debug":{"routing":[dict(provider="sionic-ai",region="global",status="succeeded")]},
                "output":[dict(type="function_call",name="list_views",arguments="{}",call_id="cid")]}
    monkeypatch.setattr(G,"exchange",fake)
    trial = G.Trial("sample-only", 10**8, 2, "decider","eco",tmp_path)
    transport = trial.backend(B.config.Config(),"group")["responses"]
    transport({**BODY, "tools":[], "instructions":"local", "input":[{"role":"user","content":"dummy"}]})
    transport({**BODY, "tools":[], "previous_response_id":"past","input":[{"type":"function_call_output","call_id":"cid","output":"ok"}]})
    assert len(captured[0]["input"]) == 1 and len(captured[1]["input"]) == 3
    for body in captured:
        assert not body["store"] and "previous_response_id" not in body
        assert body["extra"] == {"debug":["routing"]} and body["model"] == model()["id"]
    assert B.totals(tmp_path)["nano"] == 22000
    assert not any(s in (tmp_path/"requests.jsonl").read_text(encoding="utf8") for s in ("sample-only","dummy"))
    with pytest.raises(ValueError):
        G.route({"debug":{"routing":[dict(provider="deepseek", region="global",status="succeeded")]}})


def test_gateway_decisions_adapter_and_chunking(tmp_path, monkeypatch):
    calls = []
    def fake(body, ep, group):
        assert ep == "decisions" and body["state"] == "header"
        calls.append(len(body["questions"]))
        return {"answers": {k:dict(type="choice",choice="1",probabilities={"1":0.7,"2":0.3})
                            for k in body["questions"]}, "usage":{"input_tokens":20}}
    trial = G.Trial("dummy", 0, 0, "decider","eco",tmp_path)
    monkeypatch.setattr(trial, "call", fake)
    d = trial.backend(B.config.Config(),"group")["decisions"]
    qs = [dict(name=str(i), type="choice", instructions="layout", choices=[{"value":"1"},{"value":"2"}])
          for i in range(65)]
    body = dict(model=G.DECISIONS["decider"], input="header", questions=qs)
    res = d(body)
    assert calls == [16]*4+[1] and res["usage"]["input_tokens"] == 100
    assert len(res["answers"]) == 65 and res["answers"][2]["name"] == "2"
    with pytest.raises(ValueError):
        d({**body,"questions":qs+[qs[-1]]})
    one = G.choices({**body,"questions":qs[:1]})
    wrong = fake(one, "decisions", "group")
    wrong["answers"]["0"]["choice"] = "2"
    with pytest.raises(ValueError):
        G.answers(wrong, one)


def test_alternate_transport_never_uses_openai(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBER_AI_HEADERS","0")
    monkeypatch.setattr(B.config, "transport", lambda *a: pytest.fail("unexpected fallback"))
    path, data = B.make_case(tmp_path, 101, "coded", 1)
    with pytest.raises(RuntimeError):
        B.run_case(tmp_path, None, path, data, "cascade", "group", backend=lambda *_: {})

def test_matched_keeps_failed_and_skipped_cases_distinct(tmp_path):
    args = (tmp_path, ["batch"], "react", "OpenAI", {(22,3,"english"), (22,3,"coded")})
    base = dict(seed=22, index=3, label="batch", mode="react", confirmed=0, wrong_confirmed=0,
                exact=0, read=0, target=7)
    log = tmp_path/"results.jsonl"
    B.append_line(log, group="g1", kind="english", **base)
    assert report_live.matched(*args) is None
    B.append_line(log, group="g2", kind="coded", **base)
    trace = dict(group="g1", model=MODEL, endpoint="responses", request="r1")
    B.append_line(tmp_path/"requests.jsonl", **trace, event="start", reserve=12)
    pending = report_live.matched(*args)
    assert pending["unknown"] == 1 and pending["reserve"] == 12
    B.append_line(tmp_path/"requests.jsonl", **trace, event="error", error="ProviderBusy")
    result = report_live.matched(*args)
    assert result["files"] == 2 and result["target"] == 14
    assert result["skip"] == result["requests"] == result["errors"] == 1
    assert result["unknown"] == result["nano"] == result["exact"] == 0
    assert result["reserve"] == 12
    B.append_line(log, group="g3", kind="english", **base)
    with pytest.raises(ValueError, match="중복"):
        report_live.matched(*args)

def test_mode_summary_uses_starting_mode_once():
    rows = [{"group":"a","mode":"cascade"}, {"group":"b","mode":"react"}, {"group":"c","mode":"rule"}]
    expense = {"a":{"requests":3,"nano":30}, "b":{"requests":1,"nano":7},
               "d":{"requests":1,"unknown":1,"reserve":10}}
    by_mode = report_live.mode_summary(rows, expense)
    assert by_mode["cascade"]["requests"] == 3
    assert by_mode["react"]["nano"] == 7 and by_mode["rule"]["requests"] == 0
    assert by_mode["결과 대기"]["reserve"] == 10
    assert sum(c["requests"] for c in by_mode.values()) == 5
    with pytest.raises(ValueError, match="중복"):
        report_live.mode_summary(rows+[rows[0]], expense)


def test_fresh_reporting_does_not_require_live_runs(tmp_path):
    root = tmp_path/"reports"
    report_live.report(root)
    text = (root/"cost.md").read_text(encoding="utf8")
    assert "합계 0회" in text and "503" not in text
    assert not (root/"live").exists() and not (root/"gateway").exists()
