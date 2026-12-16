"""가변 길이·빈 줄·다음 쪽 이동·검토가 필요한 오류를 원본 셀까지 대조한다."""
import json

import pytest
from openpyxl import load_workbook

from jober_payroll import pipeline
from jober_payroll.llm import assist, config, gateway, titles, views
from jober_payroll.schema import Status
from scripts import bench_complex as C
from scripts.bench_complex_live import aliases


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")
    monkeypatch.setattr(assist, "CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(assist, "LOG_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(gateway, "api_key", lambda: "offline")
    monkeypatch.setattr(gateway, "exchange", lambda *a, **k: pytest.fail("외부 요청"))
    monkeypatch.setattr(titles, "_PAUSED", {})


@pytest.mark.parametrize("kind", C.KINDS)
@pytest.mark.parametrize("index", [0, 1, 4, 7, 8, 10, 13, 14])
def test_exact_amounts_and_physical_sources(tmp_path, kind, index):
    sample = C.generate(tmp_path, 94014, index, kind)
    res = pipeline.process_file(str(sample.path))
    pipeline.finish([res])
    stats = C.inspect(res, sample)
    assert stats["all_exact"], stats
    assert not stats["unsafe"]
    assert len({r.record_id for r in res.records}) == len(sample.data.rows)
    if kind == "shift":
        assert stats["confirmed"] == stats["target"]
    else:
        assert not stats["confirmed"]
    assert all(len(r.checks) >= 3 and all(c.ok for c in r.checks) for r in res.records)


@pytest.mark.parametrize("kind", C.KINDS)
@pytest.mark.parametrize("fault", C.FAULTS[1:])
def test_never_confirm_an_affected_employee(tmp_path, kind, fault):
    sample = C.generate(tmp_path, 94015, 1, kind, fault)
    res = pipeline.process_file(str(sample.path))
    pipeline.finish([res])
    stats = C.inspect(res, sample)
    assert not stats["unsafe"] and not stats["errors"], stats
    if fault == "orphan":
        assert len(res.records) == len(sample.data.rows)
        assert stats["all_exact"]
        assert all(any("정산 대기" in q for q in rec.questions) for rec in res.records)
        assert not any(a.name_raw == "정산 미반영" for rec in res.records for a in rec.items)
    if fault == "formula" and kind == "pages":
        assert stats["exact"] == len(sample.data.rows)-1
        employee = res.records[sample.affected]
        assert not any(a.name_std == "식대" for a in employee.items)
        ref, = employee.formula_refs["식대"]
        assert (ref.row, ref.col) == sample.refs[sample.affected]["식대"]


def test_three_totals_on_first_row_still_need_the_following_detail_lines(tmp_path):
    sample = C.generate(tmp_path, 179113, 86, "pages")
    assert all(sample.refs[0][k][0] == sample.refs[0]["성명"][0] for k in ("지급총액", "공제총액", "실지급액"))
    assert C.run(sample)["all_exact"]


def test_last_page_plus_settlement_note_does_not_obscure_earlier_pages(tmp_path):
    sample = C.generate(tmp_path, 171101, 2, "pages", "orphan")
    stats = C.run(sample)
    assert stats["all_exact"] and not stats["confirmed"]


def test_multiple_slips_missing_boundary_must_not_be_joined(tmp_path):
    sample = C.generate(tmp_path, 93002, 5, "slips")
    book = load_workbook(sample.path)
    row, col = sample.refs[1]["성명"]
    book.active.cell(row, col-1).value = None
    book.save(sample.path)
    book.close()
    res = pipeline.process_file(str(sample.path))
    assert not res.records
    assert any("구역" in msg for msg in res.skipped)


def choices(mapping, labels):
    names = {v: k for k, v in mapping.items()}
    return [C.W.FIELDS[names[v]] + (":" + names[v] if C.W.FIELDS[names[v]] in ("pay", "ded") else "")
            for v in labels]


def assert_private(sample, body):
    text = json.dumps(body, ensure_ascii=False)
    assert sample.path.name not in text and sample.data.sheet not in text and "가상카페" not in text
    assert sample.data.period not in text and sample.data.pay_date not in text
    for row in sample.data.rows:
        assert row["성명"] not in text and str(row["생년월일"]) not in text
        assert all(str(row[k]) not in text for k in ("기본급", "지급총액", "실지급액"))


@pytest.mark.parametrize("provider", ["ergo", "deepseek", "openai"])
@pytest.mark.parametrize("i", [0, 1, 2, 3, 4, 5, 11])
def test_local_multiline_shape_and_titles_only(tmp_path, monkeypatch, provider, i):
    mapping = aliases(171201, i)
    sample = C.generate(tmp_path, 171201, i, "pages", labels=mapping)
    calls = []

    def validate(body):
        labels = json.loads(body["input"])
        assert len(labels) == len(mapping) and set(labels) == set(mapping.values())
        assert_private(sample, body)
        calls.append(provider)
        return choices(mapping, labels)

    def decide(body):
        picked = validate(body)
        return dict(model=body["model"], answers=[
            dict(name=q["name"], type="choice", choice=answer)
            for q, answer in zip(body["questions"], picked)], usage=dict(input_tokens=350))

    def classify(key, labels):
        assert key == provider
        return validate(titles.request(config.GATEWAY_MODELS[key], labels)), {}

    monkeypatch.setattr(gateway, "classify", classify)
    result = pipeline.process_file(str(sample.path))
    cfg = config.Config(provider=provider, mode="cascade", cache=False)
    info = assist.assist(str(sample.path), result, cfg=cfg, log_dir=str(tmp_path),
                         transport={"decisions": decide, "responses": lambda *_: pytest.fail("원본 재요청")})
    C.W.verify_all(result.records)
    assert calls == [provider] and info["adopted"], (calls, info)
    assert C.inspect(result, sample)["all_exact"]
    assert all(r.status == Status.REVIEW for r in result.records)


@pytest.mark.parametrize("fault", ["hidden", "struck", "orphan", "formula"])
def test_block_gateway_if_evidence_is_incomplete(tmp_path, fault):
    sample = C.generate(tmp_path, 18181, 2, "pages", fault, labels=titles.EN)
    assert not titles.prepare(views.views(str(sample.path)))


@pytest.mark.parametrize("tamper", ["note", "identity", "repeat", "order"])
def test_no_request_for_changed_or_unapproved_headers(tmp_path, tamper):
    sample = C.generate(tmp_path, 18181, 2, "pages", labels=titles.KO)
    book = load_workbook(sample.path)
    ws = book.active
    r, c = sample.refs[0]["기본급"]
    dr = r - sample.refs[0]["성명"][0]
    for row in range(sample.data.first, ws.max_row+1):
        if ws.cell(row, c).value == titles.KO["기본급"]:
            if tamper == "repeat" and row == sample.data.first+dr:
                continue
            ws.cell(row, c).value = {"note": "본봉 지급분 (김라윤)", "identity": "김라윤",
                                     "repeat": "Contract Pay", "order": titles.KO["식대"]}[tamper]
    book.save(sample.path)
    book.close()
    assert not titles.prepare(views.views(str(sample.path)))


def test_partial_does_not_fall_back_to_raw_data(tmp_path):
    sample = C.generate(tmp_path, 171201, 3, "pages", labels=aliases(171201, 3))
    result = pipeline.process_file(str(sample.path))
    assert assist.trigger(result) == "다단 제목"
    original = list(result.records)
    calls = []
    def unknown(body):
        assert_private(sample, body)
        calls.append("decisions")
        return dict(answers=[dict(type="choice", choice="unknown", name=q["name"]) for q in body["questions"]],
                    usage={"input_tokens": 70})
    def again(body):
        assert_private(sample, body)
        assert set(json.loads(body["input"])) == set(aliases(171201, 3).values()) and body["store"] is False
        calls.append("titles")
        return dict(output=[], model=body["model"], status="completed", usage={"input_tokens": 70})
    assist.assist(str(sample.path), result, cfg=config.Config(mode="cascade", cache=False), log_dir=str(tmp_path),
                  transport={"decisions": unknown, "responses": again})
    assert result.records == original and calls == ["decisions", "titles"]


@pytest.mark.parametrize("index", [0, 4])
def test_multiline_tax_roles_cannot_be_swapped_even_if_totals_match(tmp_path, index):
    mapping = aliases(179711, index)
    sample = C.generate(tmp_path, 179711, index, "pages", labels=mapping)
    bundle = titles.multiline(views.views(str(sample.path)))
    picked = choices(mapping, [v for c, v in bundle.money])
    assert titles.specification(bundle, picked)
    a, b = picked.index("ded:소득세"), picked.index("ded:지방소득세")
    picked[a], picked[b] = picked[b], picked[a]
    assert titles.specification(bundle, picked) is None
