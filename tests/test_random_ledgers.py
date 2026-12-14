"""합성 정답과 원본 출처로 검사한다. 외부 모델을 부르지 않는다."""
import random

import pytest

from jober_payroll import random_ledgers as bench
from jober_payroll.llm import assist, layout, views
from jober_payroll.normalize import parse_amount


def test_random_source_coordinates_and_fallback(tmp_path):
    rows = list(bench.run(tmp_path, 12345, 8))
    assert len(rows) == 24
    for row in rows:
        assert row["read"] == row["exact"] == row["target"] and not row["wrong_confirmed"], row
        if row["mode"] == "cascade":
            assert row["source"] == ("decisions" if row["fault"] == "정상" else "react"), row


@pytest.fixture
def sample(tmp_path):
    path, _, _, spec, _ = bench.make_case(tmp_path, random.Random(7), 0, coded=True)
    return spec, views.views(str(path))


def test_missing_first_worker_cannot_pass(sample):
    spec, vs = sample
    ev = layout.evaluate({**spec, "first_data_row": 4}, vs)
    assert ev["unread_money_rows"] and ev["sums_ok"] == ev["n"] > 0
    assert not assist._good(ev)
    assert all(any("빠진 직원" in q for q in rec["questions"]) for rec in ev["records"])


def test_net_is_required_even_with_two_balanced_totals(sample):
    spec, vs = sample
    fields = [f for f in spec["fields"] if f["role"] != "net"]
    ev = layout.evaluate({**spec, "fields": fields}, vs)
    assert ev["n"] and not ev["sums_ok"] and not assist._good(ev)


@pytest.mark.parametrize("bad", [
    {"views": [["grid"]]}, {"views": 5}, {"fields": 7}, {"fields": [{"role": [], "std": {}}]},
    {"first_data_row": 10**9}, {"block_height": True}, {"start_rows": [10**9]}, {"context": 8},
])
def test_malformed_model_output_returns_feedback(sample, bad):
    spec, vs = sample
    assert layout.evaluate({**spec, **bad}, vs)["spec_errors"]


def test_shifted_or_swapped_code_columns_never_reuse_layout(tmp_path):
    def fp(i, header):
        path = tmp_path / f"{i}.csv"
        path.write_text(header + "\n김가온,2000,3000", encoding="utf-8-sig")
        return assist.fingerprint(str(path))
    assert len({fp(i, h) for i, h in enumerate(["이름,P01,P02", "이름,P02,P01", "이름,,P01,P02"])}) == 3


@pytest.mark.parametrize("raw", ["USD 200", "KRW 2,03", "KRW 3만", "KRW 100 USD", float("inf"), float("nan")])
def test_invalid_money_is_not_coerced(raw):
    assert parse_amount(raw).value is None
