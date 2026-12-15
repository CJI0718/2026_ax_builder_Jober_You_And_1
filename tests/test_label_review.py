"""검산만 맞는 미분류 항목 보완. 모델 전송과 응답은 모두 로컬 대역이다."""
from copy import deepcopy
import pytest

from scripts import bench_live as B
from jober_payroll.llm import agent, assist, config, decide, layout, views


@pytest.fixture
def pair(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBER_AI_HEADERS","0")
    monkeypatch.setattr(assist, "CACHE_DIR", str(tmp_path/"cache"))
    monkeypatch.setattr(assist, "_TRIED", {})
    monkeypatch.setattr(assist, "_DAY", {"date":"", "n":0})
    p, data = B.make_case(tmp_path,6121510,"english",1)
    layout_a = dict(views=["grid:"+data.sheet], first_data_row=data.first, block_height=1,
                    fields=[dict(label=B.EN.get(k,k),dr=0,c=c,role=B.W.FIELDS[k],
                                 std=k if B.W.FIELDS[k] in ("id","pay","ded") else None)
                            for k,c in data.cols.items()])
    layout_b = deepcopy(layout_a)
    next(f for f in layout_a["fields"] if f["std"] == "기본급")["std"] = None
    return p, data, layout_a, layout_b


@pytest.mark.parametrize("change", ["shift", "wrong_role", "collision", "named", "birth", "split", "view", "extra"])
def test_never_use_different_locations_or_conflicting_classifications(pair, change):
    _, _, a, b = pair
    f = next(f for f in b["fields"] if f.get("std") == "기본급")
    if change == "shift":
        b["first_data_row"] += 1
    elif change == "wrong_role":
        f["role"] = "ded"
    elif change == "collision":
        f["std"] = "식대"
    elif change == "named":
        next(f for f in b["fields"] if f["std"]=="식대")["std"] = "직책수당"
    elif change == "birth":
        next(f for f in b["fields"] if f["std"]=="생년월일")["c"] += 20
    elif change == "split":
        f["part"] = 0
    elif change == "view":
        b["views"] = ["grid:다른 시트"]
    elif change == "extra":
        b["fields"].append({**f, "c":19})
    assert assist._complete_labels(a,b) is None


def test_preserve_first_layout_and_source_labels(pair):
    _, _, a, b = pair
    b["fields"].reverse()
    b["context"] = ["다른 맥락"]
    for field in b["fields"]:
        field["label"] = "바뀐 제목"
    merged = assist._complete_labels(a,b)
    assert merged and "context" not in merged
    assert [f["label"] for f in merged["fields"]] == [f["label"] for f in a["fields"]]
    assert not next(f for f in a["fields"] if f["label"]=="Contract Pay")["std"]
    assert next(f for f in merged["fields"] if f["label"]=="Contract Pay")["std"] == "기본급"


@pytest.mark.parametrize("change", ["off","trust","unlabeled","normal","conflict","failed","early","cache"])
def test_optional_second_pass_requires_source_agreement_and_staff_review(pair, tmp_path, monkeypatch, change):
    path, data, a, b = pair
    path = str(path)
    grids = views.views(path)
    if change == "unlabeled":
        next(f for f in a["fields"] if f["label"]=="Contract Pay")["label"]="Q72"
    calls = []
    def fake(spec, name):
        run = agent.Run("test",name,turns=1)
        run.trace = [{"tool":"구조 확인"}]
        run.final_spec = spec
        run.final_eval = layout.evaluate(spec, grids, 2026)
        run.stop = "제출"
        calls.append(name)
        return run
    def second(*args,**kwargs):
        run = fake(b, "react")
        if change == "failed":
            run.final_spec = run.final_eval = None
        if change == "early":
            run.recovered = True
        if change == "conflict":
            next(f for f in b["fields"] if f["std"]=="식대")["std"]="직책수당"
        return run
    monkeypatch.setattr(decide, "run_decisions", lambda *args,**kwargs:fake(a,"decisions"))
    monkeypatch.setattr(agent, "run_agent", second)
    def solve(cfg):
        result = B.W.extract_file(path)
        info = assist.assist(path, result, cfg=cfg, log_dir=str(tmp_path/"runs"))
        B.verify_all(result.records)
        return result,info
    if change == "cache":
        solve(config.Config())
        calls.clear()
    cfg = config.Config(review_labels=change!="off", trust=change=="trust")
    res, info = solve(cfg)
    assert len(res.records)==len(data.rows)
    assert len(calls) == (1 if change in ("off","trust","unlabeled") else 2)
    if change != "trust":
        assert not any(r.status==B.Status.CONFIRMED for r in res.records)
    if change in ("normal","cache"):
        assert info["solved_by"] == "react"
        assert all(not B.W.mismatch(r,data) for r in res.records)
        again, summary = solve(cfg)
        assert len(calls)==2 and summary["source"]=="캐시"
        assert all(not B.W.mismatch(r,data) for r in again.records)
    else:
        assert info["solved_by"]=="decisions"
