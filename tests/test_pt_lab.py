"""가상 엑셀만 처리하는 PT 앱의 판독 방식 비교."""
import io

from flask import Flask
import openpyxl
import pytest

from scripts import pt_lab


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")


@pytest.mark.parametrize("case, address", [("C1", "F8"), ("C2", "O3"), ("C3", "B17"), ("C4", "I6")])
@pytest.mark.parametrize("issue", [False, True])
def test_recalculate_each_method_from_same_workbook(tmp_path, case, address, issue):
    path = pt_lab.workbook(tmp_path, case, issue)
    results, count = pt_lab.compare(path, case)
    assert count == 5 and list(results) == ["rule", "cascade", "react"]
    for method, data in results.items():
        s = data["score"]
        assert s["검산통과"] == s["금액일치"] == 5 - int(issue)
        assert s["항목명일치"] == 5 and s["틀린확정"] == 0
        assert [passed for _, passed in data["people"]] == [not issue, True, True, True, True]
        first = data["people"][0][0]
        assert first.net.source.cell == address
        assert first.net.value == 2_896_122 + 100_000 * issue
        if issue or method != "rule":
            assert s["확정"] == 0


def test_missing_replay_does_not_affect_rule(tmp_path, monkeypatch):
    monkeypatch.setattr(pt_lab, "RUNS", tmp_path)
    results, count = pt_lab.compare(pt_lab.workbook(tmp_path, "C1", True), "C1")
    assert results["rule"]["score"]["검산통과"] == count - 1
    assert results["cascade"] is results["react"] is None


@pytest.mark.parametrize("key", ["JOBER_LLM", "JOBER_AI_HEADERS"])
def test_never_call_online_mode(monkeypatch, key):
    monkeypatch.setenv(key, "1")
    with pytest.raises(RuntimeError, match="외부 연결"):
        pt_lab.compare(None, "C1")


def test_download_only_generated_book():
    app = Flask(__name__)
    app.register_blueprint(pt_lab.bp)
    c = app.test_client()
    assert c.post("/pt/compare").status_code == 405
    for case, cell, delta in [("C3", "B17", 100_000), ("../../C5", "F8", 0)]:
        res = c.get("/pt/compare", query_string=dict(case=case, download=1, issue=int(bool(delta))))
        assert res.status_code == 200 and "attachment" in res.headers["Content-Disposition"]
        wb = openpyxl.load_workbook(io.BytesIO(res.data))
        assert wb.active[cell].value == 2_896_122 + delta
        wb.close()
