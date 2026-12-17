"""추상 머리글·직원 블록의 내용과 검산 실패 시 재시도 범위를 확인한다."""
from dataclasses import replace
import json

import pytest

from jober_payroll.llm import config, layout, masked, titles, views
from scripts import bench_complex as C
from scripts.bench_complex_live import aliases
from test_complex_layouts import assert_private, choices


def response(bundle, mapping, cfg, wrong=""):
    labels = [label for _, label in bundle.money]
    picked = choices(mapping, labels)
    fields = {chr(65+i): dict(header=label, role=role) for i, (label, role) in enumerate(zip(labels, picked))}
    if wrong == "position":
        fields["A"]["header"] = "XX 신고자 010-0000-0000"
    if wrong == "role":
        fields["A"]["role"] = "unknown"
    if wrong == "extra":
        fields["A"]["amount"] = 55000
    if wrong == "totals":
        for pair in fields.values():
            pair["role"] = {"net": "gross", "gross": "net"}.get(pair["role"], pair["role"])
    return dict(model=cfg.model, status="completed", usage=dict(input_tokens=250, output_tokens=80),
                output=[dict(type="function_call", call_id="one", name="check_layout", arguments=json.dumps(fields))])


@pytest.mark.parametrize("wrong", ["position", "role", "extra", "totals"])
def test_only_masked_values_and_fixed_feedback_are_sent(tmp_path, wrong):
    cfg = config.Config(mode="react", cache=False)
    mapping = aliases(516, 3)
    sample = C.generate(tmp_path, 516, 3, "pages", labels=mapping)
    grids = views.views(str(sample.path))
    bundle = titles.multiline(grids)
    calls = []

    def submit(req):
        assert req["store"] is False and len(req["tools"]) == 1
        assert_private(sample, req)
        assert "XX 신고자" not in json.dumps(req, ensure_ascii=False)
        data = json.loads(req["input"])
        assert set(data) == ({"header", "employee", "check"} if calls else {"header", "employee"})
        assert {v for row in data["employee"] for v in row} <= set("ABCDEFG") | {None, "NAME", "DATE"}
        calls.append(req)
        return response(bundle, mapping, cfg, wrong if len(calls) == 1 else "")

    run = masked.run(str(sample.path), 2026, submit, cfg)
    assert len(calls) == run.turns == run.tool_calls == 2
    assert C.inspect(layout.apply(run.final_spec, grids), sample)["all_exact"]


def test_shape_and_tool_names_do_not_depend_on_identity_count_or_file(tmp_path):
    mapping = aliases(516, 4)
    sample = C.generate(tmp_path, 516, 4, "pages", labels=mapping)
    bundle = titles.multiline(views.views(str(sample.path)))
    shifted = bundle._replace(first=113, starts=[113, 119], view="grid:직원원문")
    cfg = config.Config()
    assert masked.request(shifted, cfg) == masked.request(bundle, cfg)
    with pytest.raises(ValueError):
        masked.request(bundle._replace(money=[(c, "임의 주석") for c, v in bundle.money]), cfg)
    run = masked.run(str(sample.path), 2026, lambda _: response(bundle, mapping, cfg, "totals"),
                     replace(cfg, max_turns=1))
    assert run.turns == 1 and not run.final_spec


def test_ambiguous_shapes_do_not_call_a_model(tmp_path):
    sample = C.generate(tmp_path, 516, 2, "pages", "struck", labels=titles.KO)
    run = masked.run(str(sample.path), 2026, lambda _: pytest.fail("원본 재요청"), config.Config())
    assert run.turns == 0 and not run.final_spec


@pytest.mark.parametrize("index", [0, 3, 11])
def test_direct_react_cannot_fall_back_to_raw_tools_or_skip_review(tmp_path, monkeypatch, index):
    from jober_payroll.llm import assist
    from jober_payroll.schema import Status
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")
    mapping = aliases(171201, index)
    sample = C.generate(tmp_path, 171201, index, "pages", labels=mapping)
    bundle = titles.multiline(views.views(str(sample.path)))
    cfg = config.Config(mode="react", cache=False, trust=True)
    result = C.pipeline.process_file(str(sample.path), ai_provider="off")
    def submit(body):
        assert_private(sample, body)
        assert [tool["name"] for tool in body["tools"]] == ["check_layout"]
        return response(bundle, mapping, cfg)
    info = assist.assist(str(sample.path), result, transport=submit, cfg=cfg, log_dir=str(tmp_path))
    assert info["adopted"] and info["solved_by"] == "masked" and info["turns"] == 1
    C.W.verify_all(result.records)
    assert C.inspect(result, sample)["all_exact"]
    assert all(r.status == Status.REVIEW for r in result.records)
