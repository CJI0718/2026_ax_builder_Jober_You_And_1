"""제목만 보내는 실험은 승인된 합성 열 제목 외의 내용을 전송하지 않는다."""
import json
from types import SimpleNamespace

import pytest
from scripts import bench_live as B, title_probe as T


@pytest.mark.parametrize("kind", ["english", "korean", "parallel", "mixed", *B.FRESH])
@pytest.mark.parametrize("mode", ["titles", "title_choices"])
def test_only_titles_are_exposed_and_results_need_review(tmp_path, monkeypatch, kind, mode):
    monkeypatch.setenv("JOBER_AI_HEADERS","0")
    path, data = B.make_case(tmp_path, 6121510, kind, 1)
    expected = [B.W.FIELDS[k] + (":"+k if B.W.FIELDS[k] in ("pay","ded") else "")
                for k in data.cols if B.W.FIELDS[k] != "id"]
    calls = []
    def call(req, ep, group):
        calls.append(ep)
        payload = json.dumps(req,ensure_ascii=False)
        assert data.sheet not in payload and path.name not in payload and "가상카페" not in payload
        for row in data.rows:
            assert row["성명"] not in payload and str(row["생년월일"]) not in payload
            assert all(str(row[key]) not in payload for key in ("기본급","공제총액","실지급액"))
        if mode == "titles":
            assert set(json.loads(req["input"])) <= T.VOCAB and not req["store"]
            return dict(output=[dict(type="message",content=[dict(type="output_text", text=json.dumps(expected))])])
        assert set(req["state"]["titles"]) <= T.VOCAB
        return dict(answers={k:dict(type="choice",choice=v,probabilities={c:int(c==v) for c in T.OPTIONS})
                             for k,v in zip(req["questions"],expected)})
    trial = SimpleNamespace(ids={"decisions":"d","responses":"r"},call=call)
    r = B.run_case(None, trial, path, data, mode, "sample", probe=T.solve)
    assert len(calls) == 1 and r["exact"] == r["target"]
    assert r["confirmed"] == r["wrong_confirmed"] == 0


@pytest.mark.parametrize("kind", ["partial","coded","english"])
def test_no_request_if_unreviewed_header(tmp_path, monkeypatch, kind):
    monkeypatch.setenv("JOBER_AI_HEADERS","0")
    path, data = B.make_case(tmp_path, 6121510, kind, 1)
    if kind == "english":
        wb = B.load_workbook(path)
        wb.active.cell(data.first-1,data.cols["식대"],"Lunch support 직원 이름")
        wb.save(path)
        wb.close()
    trial = SimpleNamespace(call=lambda *a:pytest.fail("unexpected request"))
    r = B.run_case(None, trial, path, data, "titles", "sample", probe=T.solve)
    assert r["turns"] == r["confirmed"] == 0


@pytest.mark.parametrize("values",[[], ["unknown"]*7, ["gross"]*7, ["net"]*8, ["ok"], ["pay:임의"]])
def test_bad_answer_does_not_create_a_payslip(tmp_path, monkeypatch, values):
    monkeypatch.setenv("JOBER_AI_HEADERS","0")
    path, data = B.make_case(tmp_path, 6121510, "english", 1)
    trial = SimpleNamespace(ids={"responses":"r"},call=lambda *_:dict(
        output=[dict(type="message",content=[dict(type="output_text",text=json.dumps(values))])]))
    r = B.run_case(None, trial, path, data, "titles", "sample", probe=T.solve)
    assert r["turns"] == 1 and r["read"] == r["confirmed"] == 0

def test_title_mode_bills_the_same_meter(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBER_AI_HEADERS","0")
    path, data = B.make_case(tmp_path, 6121611, "fresh_en", 2)
    meter = B.Meter(tmp_path, 10**9, 1)
    def mock(cfg, ep):
        def respond(req):
            assert ep == "responses" and not req["store"]
            assert set(json.loads(req["input"])) <= T.VOCAB
            return dict(model=cfg.model, output=[], usage={"input_tokens":100,"output_tokens":50})
        return respond
    monkeypatch.setattr(B.config, "transport", mock)
    r = B.run_case(tmp_path, meter, path, data, "titles", "sample", probe=T.solve)
    assert r["read"] == r["confirmed"] == 0
    assert B.totals(tmp_path)["nano"] == 700000
    with pytest.raises(RuntimeError):
        B.run_case(tmp_path, meter, path, data, "titles", "sample", probe=T.solve)
    assert B.totals(tmp_path)["requests"] == 1
