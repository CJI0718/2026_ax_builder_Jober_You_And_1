import pytest
from scripts import bench_legend as L
from jober_payroll.grid import source_grids
from jober_payroll import patterns


@pytest.fixture(autouse=True)
def local(monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")


@pytest.mark.parametrize("kind", L.KINDS)
def test_source_required(tmp_path, kind):
    result = L.evaluate(tmp_path, 6121501, 1, kind)
    assert result["ok"], result
    if kind in L.VALID:
        assert result["exact"] == result["target"] and not result["trigger"]
    else:
        assert not result["confirmed"]


@pytest.mark.parametrize("kind", ["sentence", "prior"])
def test_traceable_mapping_overrides_swapped_ai_items(tmp_path, kind):
    from jober_payroll.llm import layout
    path, data = L.B.make_case(tmp_path, 6121501, kind, 0)
    g = source_grids(str(path))[0]
    vid = "grid:" + g.sheet
    pattern = patterns.identify(g, vid)
    assert pattern
    spec = pattern.spec
    for field in spec["fields"]:
        if field["role"] == "pay":
            field["std"] = "기본급" if field["std"] == "식대" else "식대"
    applied = layout.apply(spec, {vid:g})
    assert len(applied.records) == len(data.rows)
    assert all(not L.B.W.mismatch(r, data) for r in applied.records)
    assert all(any("범례" in text for text in r.notes) for r in applied.records)
