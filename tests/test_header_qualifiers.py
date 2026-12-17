"""괄호 속 관할과 공제 전후를 금액 검산과 독립적으로 검증한다."""
import pytest

from scripts import bench_legend as L
from jober_payroll import headers as H


@pytest.mark.parametrize("kind", [*L.QUALIFIED, *L.AMBIGUOUS, *L.MIXED_OK, *L.MIXED_UNSAFE])
def test_tax_and_total_qualifiers(tmp_path, monkeypatch, kind):
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")
    r = L.evaluate(tmp_path, 161211, 1, kind)
    assert r["ok"], r
    if kind in L.AMBIGUOUS or kind in L.MIXED_UNSAFE:
        assert r["confirmed"] == 0
    else:
        assert r["exact"] == r["target"]


@pytest.mark.parametrize("header,std", [
    ("소득세 ( 지방세 )", "지방소득세"), ("소득세(3%)", "소득세"),
    ("소득세(LOCAL)", "지방소득세"), ("소득세 (Local Income Tax)", "지방소득세"),
    ("Income Tax (지방분)", "지방소득세"), ("Income Tax (국세)", "소득세"),
    ("근로소득세（지방）", "지방소득세"), ("급여분 지방 소득세액", "지방소득세"),
    ("Income tax WITHHELD (local)", "지방소득세"), ("Municipal income tax", "지방소득세"),
    ("Income tax (National)", "소득세"), ("income tax (municipal)", "지방소득세"),
    ("근로 원천세(국세)", "소득세"), ("근로 원천세(지방세)", "지방소득세"),
    ("Pay after deductions", "실지급액"), ("Total before deductions", "지급총액"),
    ("Total deductions", "공제총액"), ("공제 후 입금 합계", "실지급액"),
])
def test_qualifier_not_silently_dropped(header, std):
    assert H.lookup(header)[1] == std
    assert H.how(header) in ("사전", "낱말")


@pytest.mark.parametrize("raw", [
    *[v for patch in L.AMBIGUOUS.values() for v in patch.values()],
    *[v for patch in L.MIXED_UNSAFE.values() for v in patch.values()],
    "소득세(지방세 제외)", "Local and national tax", "Income tax (excluding local)",
    "지방소득세(국세 포함)", "Income tax (non-local)", "소득세(지방세 합산)",
    "근로 원천세(국세 및 지방세)", "근로 원천세(지방세 제외)", "기타 원천세(지방세?)",
])
def test_contradictory_headings_need_a_source_check(raw):
    assert H.conflict(raw)
    assert H.lookup(raw) is H.how(raw) is None


@pytest.mark.parametrize("raw", ["소득세(3%)", "Local Income Tax", "소득세(원)", "지방세", "Total deductions",
                                 "성명", "세전 급여", "납부세액", "중식대", "국민연금"])
def test_normal_headings_do_not_trigger_a_conflict(raw):
    assert not H.conflict(raw)

@pytest.mark.parametrize("kind,problem", [
    ("영문괄호", "header_mismatch"), ("상충지방", "header_scope"), ("partial", "header_mismatch"),
    ("불명전후", "header_scope"),
])
def test_relabelled_source_cannot_hide_conflicts(tmp_path, monkeypatch, kind, problem):
    from jober_payroll import review
    from jober_payroll.llm import layout, views
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")
    make = L.B.make_case if kind == "partial" else L.headings
    if kind == "partial":
        path, data = make(tmp_path, 161214, kind, 1)
    else:
        path, data = make(tmp_path, 161214, 1, kind)
    grids = views.views(str(path))
    fields = []
    for name, col in data.cols.items():
        role = L.B.W.FIELDS[name]
        if kind in ("partial", "영문괄호"):
            name = {"소득세":"지방소득세", "지방소득세":"소득세"}.get(name, name)
        fields.append(dict(c=col, dr=0, label=name, role=role, std=None if role in layout.TOTAL_STD else name))
    spec = dict(views=list(grids), first_data_row=data.first, block_height=1, fields=fields)
    records = layout.apply(spec, grids).records
    L.B.verify_all(records)
    assert len(records) == len(data.rows)
    for rec in records:
        assert rec.status == L.B.Status.REVIEW
        assert any(review.classify(q).code == problem and review.classify(q).form == "none" for q in rec.questions)

@pytest.mark.parametrize("label", ["국세 원천징수분", "별도 세 금", "추가 지방 세", "Other withholding", "Extra payroll tax"])
def test_arithmetic_alone_cannot_classify_a_tax(tmp_path, monkeypatch, label):
    from jober_payroll import review
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")
    monkeypatch.setitem(L.AMBIGUOUS, "미분류세목", {"소득세":label})
    path, data = L.headings(tmp_path, 513, 1, "미분류세목")
    res = L.pipeline.process_file(str(path))
    L.pipeline.finish([res])
    assert len(res.records) == len(data.rows)
    for r in res.records:
        assert all(c.ok for c in r.checks)
        assert r.status == L.B.Status.REVIEW
        assert any(review.classify(q).code == "unknown_tax" for q in r.questions)


@pytest.mark.parametrize("kind", L.B.FRESH)
def test_new_phrases_are_correct_or_held(tmp_path, monkeypatch, kind):
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")
    for seed,index in ((6121611,2),(6121612,4),(6121613,8),(6121614,9),(6121615,12),(6121616,14)):
        assert L.evaluate(tmp_path, seed, index, kind)["ok"]

@pytest.mark.parametrize("label, ask", [
    ("정산소득세", False), ("정산 지방세", False), ("지방소득세 연말정산액", False),
    ("중도정산소득세", False), ("정산소득세(지방세 포함)", True), ("정산 세액", True),
    ("정산소득세 미확인", True), ("원천징수 조정", True),
])
def test_separate_settlement_items_preserve_printed_tax_names(label, ask):
    from types import SimpleNamespace
    from jober_payroll.verify import _unknown_tax
    item = SimpleNamespace(name_raw=label, name_std=None, amount=SimpleNamespace(value=100))
    assert _unknown_tax(item) is ask
    assert item.name_raw == label and item.name_std is None
