import json
import random

import pytest

from jober_payroll import agent_trials as trials
from jober_payroll.extract import extract_file
from jober_payroll.llm import agent, assist, config, decide, layout, views
from jober_payroll.random_ledgers import _script
from jober_payroll.workbook_trials import case, workbook


@pytest.fixture
def sample(tmp_path, monkeypatch):
    monkeypatch.setattr(assist, "CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(assist, "LOG_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(assist, "_DAY", {"date": "", "n": 0})
    monkeypatch.setattr(assist, "_TRIED", {})
    data = case(random.Random(222), 0)
    path, spec = workbook(tmp_path, data, 0, coded=True)
    return str(path), spec, data


def test_faults_keep_prior_validated_rows_for_review(tmp_path):
    rows = list(trials.run(tmp_path, seed=7814, repeats=1))
    assert len(rows) == 2 * (len(trials.FAULTS) + len(trials.CONTROLS))
    for r in rows:
        assert not r["error"] and r["target"] == r["read"] == r["exact"] and not r["confirmed"], r


def test_explicit_withdrawal_even_after_decisions_partial(sample):
    path, spec, _ = sample
    tr = _script(spec, "실지급 누락")
    script = trials.stream(spec, "명시적철회")
    tr["responses"] = lambda _: next(script)
    res = extract_file(path)
    s = assist.assist(path, res, transport=tr, cfg=config.Config(mode="cascade"))
    assert s["steps"][0]["n"] > 0 and s["steps"][0]["sums_ok"] == 0
    assert not res.records and s["solved_by"] == "react"


def test_temporary_failure_keeps_hold_even_after_reload_with_trust(sample, tmp_path):
    path, spec, data = sample
    script = trials.stream(spec, "연결끊김")
    for source in ("모델", "앞선 시도"):
        res = extract_file(path)
        s = assist.assist(path, res, transport=lambda _: next(script), cfg=config.Config(mode="react", trust=True))
        assert s["source"] == source and s["recovered"]
        assert len(res.records) == len(data.rows) and all(assist.TRUST_Q in r.questions for r in res.records)
    assert not (tmp_path / "cache").exists()
    assert len(list((tmp_path / "runs").glob("*.json"))) == 2
    assert len((tmp_path / "runs/runs.jsonl").read_text(encoding="utf-8").splitlines()) == 2


@pytest.mark.parametrize("raw", [b"{", b"\xff", b"[]", b'{"views":[[]]}', b'{"views":["grid:a"],"fields":true}'])
def test_bad_cache_is_replaced_only_after_new_validation(sample, tmp_path, raw):
    path, spec, data = sample
    target = tmp_path / "cache" / (assist.fingerprint(path) + ".json")
    target.parent.mkdir()
    target.write_bytes(raw)
    for source in ("모델", "캐시"):
        res = extract_file(path)
        s = assist.assist(path, res, transport=_script(spec, ""), cfg=config.Config(mode="react"))
        assert s["source"] == source and s["sums_ok"] == len(data.rows)
    assert json.loads(target.read_text(encoding="utf-8")) == spec
    assert list(target.parent.iterdir()) == [target]


def test_save_failure_does_not_lose_original_or_erase_a_valid_cache(sample, tmp_path, monkeypatch):
    path, spec, data = sample
    target = tmp_path / "intact.json"
    target.write_bytes(b"original")
    monkeypatch.setattr(assist.os, "replace", lambda *_: (_ for _ in ()).throw(OSError("쓰기 실패")))
    with pytest.raises(OSError):
        assist._write_json(target, spec)
    assert target.read_bytes() == b"original"
    res = extract_file(path)
    s = assist.assist(path, res, transport=_script(spec, ""), cfg=config.Config(mode="react"))
    assert len(res.records) == s["added"] == len(data.rows)
    assert "log" not in s and not list(tmp_path.rglob("tmp*"))
    assert any("캐시를 저장하지 못했" in t for t in res.skipped)
    assert any("기록을 모두 저장하지 못했" in t for t in res.skipped)


def test_cache_follows_codes_below_long_intro(sample, tmp_path):
    path, _, data = sample
    data.first = 14
    path, _ = workbook(tmp_path, data, 1, coded=True)
    before = assist.fingerprint(str(path))
    path, _ = workbook(tmp_path, data, 2, coded=True)
    assert assist.fingerprint(str(path)) != before


def test_model_must_use_a_text_label_or_correct_it(sample):
    path, spec, _ = sample
    broken = dict(spec, fields=[dict(spec["fields"][0], label=["x"]), *spec["fields"][1:]])
    assert "label" in layout.evaluate(broken, views.views(path))["spec_errors"]
    script = trials.stream(spec, "형식오류")
    run = agent.run_agent(path, transport=lambda _: next(script), cfg=config.Config())
    assert run.turns == 3 and run.stop == "제출" and run.final_spec == spec


def test_model_cannot_call_undeclared_methods(sample):
    path, spec, _ = sample
    script = trials.stream(spec, "도구없는종료")
    first = next(script)
    first["output"][0].update(name="__init__", arguments="{}")
    responses = iter([first, next(script)])
    run = agent.run_agent(path, transport=lambda _: next(responses), cfg=config.Config())
    assert "없는 도구" in run.trace[0]["out"] and not run.tries


@pytest.mark.parametrize("bad", [-1, 1.1, True, "0.9", float("nan"), None])
def test_out_of_range_decision_is_not_used(bad):
    q = {"name": "a", "choices": [{"value": "gross"}]}
    a = {"name": "a", "type": "choice", "choice": "gross", "probabilities": [{"value": "gross", "probability": bad}]}
    with pytest.raises(ValueError):
        decide._answers({"answers": [a]}, [q])


def test_guess_is_not_reused_after_changing_model_or_year(sample):
    path, spec, _ = sample
    res = extract_file(path)
    assist.assist(path, res, transport=lambda _: {"answers": []}, cfg=config.Config(mode="decisions"))
    assert not res.records
    for mode, year in [("decisions", 2027), ("react", 2026)]:
        res = extract_file(path)
        s = assist.assist(path, res, year=year, transport=_script(spec, "실지급 누락"), cfg=config.Config(mode=mode))
        assert s["source"] == "모델" and res.records
