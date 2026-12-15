import pytest
from scripts import bench_live as B
from jober_payroll.llm import decide as D


def worksheet(tmp_path):
    path, data = B.make_case(tmp_path, 6121502, "english", 1)
    views = D.V.views(str(path))
    vid, g = next(iter(views.items()))
    return path, data, vid, g


def test_consecutive_birth_and_name_under_headers(tmp_path):
    path, data, vid, g = worksheet(tmp_path)
    assert D.row_structure({vid:g}) == (vid, data.first)
    called = []
    def fake(body):
        called.append(body["questions"])
        return {"answers":[]}
    D.run_decisions(str(path), transport=fake, cfg=B.config.Config())
    assert len(called) == 1
    assert not any(q["name"].startswith(("r__", "h__")) for q in called[0])


@pytest.mark.parametrize("fault", ["birth", "name", "header", "amount", "hidden", "multiple", "gap"])
def test_no_shortcut_for_ambiguous_layouts(tmp_path, fault):
    _, data, vid, g = worksheet(tmp_path)
    views = {vid:g}
    r = data.first+2
    if fault == "multiple":
        views["another"] = g
    elif fault == "hidden":
        g.hidden_rows.add(r)
    elif fault == "gap":
        g.cells = {(row,c):v for (row,c),v in g.cells.items() if row != r}
    else:
        col = data.cols[{"birth":"생년월일","name":"성명","header":"성명","amount":"기본급"}[fault]]
        del g.cells[data.first-1 if fault == "header" else r, col]
    assert not D.row_structure(views)


def test_korean_view_names_are_unambiguous_and_round_trip(tmp_path):
    _, data, _, g = worksheet(tmp_path)
    views = {"grid:영업":g, "grid:지원":g}
    qs = D.structure_body(B.config.Config(), views)["questions"]
    assert len({q["name"] for q in qs}) == len(qs) == 5
    ans = {q["name"]:dict(type="choice",choice=v) for q, v in
           zip(qs, ("3","4","1",str(data.first),"grid:지원"))}
    assert (1., "grid:지원", 1, data.first) in D.candidates(ans, views)
    assert not any(c[1] == "grid:영업" for c in D.candidates(ans, views))
