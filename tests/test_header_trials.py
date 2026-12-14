"""합계로 구분 못 하는 직원·지급·공제 열과 중복 배치 검사."""
from copy import deepcopy
import random

import openpyxl
import pytest

from jober_payroll import header_trials as bench
from jober_payroll import headers, pipeline, review
from jober_payroll.llm import assist, config, layout, views
from jober_payroll.random_ledgers import _script


def test_scrambled_headers_only_recover_when_there_is_evidence(tmp_path):
    trials = list(bench.run(tmp_path, seed=3217, count=6))
    assert len(trials) == 36
    assert len({t["file"] for t in trials}) == len(list(tmp_path.rglob("*.xlsx"))) == 24
    for t in trials:
        assert t["read"] == t["target"] and not t["wrong_confirmed"], t
        if t["scenario"] == "코드만":
            assert t["confirmed"] == 0, t
        else:
            assert t["exact"] == t["target"], t
        if t["mode"] != "rule":
            assert t["source"] in ("react", "decisions") and t["confirmed"] == 0


@pytest.mark.parametrize("label", ["담당\u200b자 이름", "성명(검토자)", "승인자：성명", "Account Holder Name"])
def test_name_of_another_person_is_never_employee(label):
    assert headers.lookup(label) == (headers.INFO, "참고인")


def test_two_employee_columns_are_not_resolved_by_position(tmp_path):
    data = bench.case(random.Random(9), 0)
    path, spec = bench.write_sample(tmp_path, data, 0, "두 성명")
    book = openpyxl.load_workbook(path)
    other = next(cell for cell in book.active[data.first - 1] if cell.value == "검토자 성명")
    other.value = "성명"
    book.save(path)
    book.close()
    result = pipeline.process_file(str(path))
    pipeline.finish([result])
    assert len(result.records) == len(data.rows)
    for rec in result.records:
        assert rec.status.value == "보류"
        assert any(review.classify(q).code == "name_conflict" for q in rec.questions)
    assert not layout.evaluate(spec, views.views(str(path)))["ok"]


def test_model_label_cannot_disguise_other_person_or_reuse_a_money_cell(tmp_path):
    data = bench.case(random.Random(9), 0)
    path, spec = bench.write_sample(tmp_path, data, 0, "두 성명")
    vs = views.views(str(path))
    g, = vs.values()
    manager = next(c for c, label in g.row_values(data.first - 1) if label == "검토자 성명")
    wrong = deepcopy(spec)
    name = next(f for f in wrong["fields"] if f["std"] == "성명")
    name.update(label="성명", c=manager)
    assert "다른 사람" in layout.evaluate(wrong, vs)["spec_errors"]

    wrong = deepcopy(spec)
    amounts = [f for f in wrong["fields"] if f["role"] == "pay"]
    amounts[0]["c"] = amounts[1]["c"]
    assert "두 번" in layout.evaluate(wrong, vs)["spec_errors"]
    amounts[0]["c"] = g.ncols + 1
    assert "범위" in layout.evaluate(wrong, vs)["spec_errors"]
    wrong = deepcopy(spec)
    next(f for f in wrong["fields"] if f["role"] == "pay").update(role="gross", std=None)
    assert "한 칸만" in layout.evaluate(wrong, vs)["spec_errors"]


@pytest.mark.parametrize("mode", ["cascade", "react"])
def test_same_sum_but_swapped_codes_require_review_even_with_trust(tmp_path, mode):
    data = bench.case(random.Random(4), 0)
    path, spec = bench.write_sample(tmp_path, data, 0, "코드만")
    result = pipeline.extract_file(str(path))
    proposed = bench.bad_spec(spec, "지급과 공제")
    info = assist.assist(str(path), result, transport=_script(proposed, "정상"),
                         cfg=config.Config(mode=mode, cache=False, trust=True), log_dir=str(tmp_path / mode))
    pipeline.verify_all(result.records)
    pipeline.finish([result])
    assert info["adopted"] and len(result.records) == len(data.rows)
    for rec in result.records:
        assert rec.status.value == "보류" and all(check.ok for check in rec.checks)
        assert any(review.classify(q).code == "code_legend" for q in rec.questions)
