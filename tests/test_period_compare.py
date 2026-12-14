"""세 달 연속 지급한 항목의 변화는 참고용이며 직원·파일 충돌을 넘어 연결하지 않는다."""
from copy import deepcopy
from decimal import Decimal
import sys
from pathlib import Path

import pytest

from test_delivery import company
from jober_payroll.schema import Status

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import period_compare as PC  # noqa: E402


def meal(r):
    return next(i for i in r.pay_items() if i.name_std == "식대")


@pytest.fixture
def three_months(company):
    _, _, _, records = company
    result = []
    for p in ("2027-01", "2026-12", "2026-11"):
        row = deepcopy(next(r for r in records if r.employee.name == "윤동우"))
        row.record_id = p
        row.period = p
        row.employee.emp_no = "901"
        result.append([row])
    current = result[0][0]
    delta = meal(current).amount.value
    current.gross.value -= delta
    current.net.value -= delta
    meal(current).amount.value = Decimal(0)
    return result


def compare(rows):
    return PC.compare("데모카페", "2027-01", *rows)


def test_year_boundary_and_repeated_item_without_mutation(three_months):
    old = deepcopy(three_months)
    found = compare(three_months)
    assert found["previous"] == "2026-12" and found["older"] == "2026-11"
    assert found["paired"] == found["compared"] == 1
    assert found["paired_delta"] == -100000
    assert [n["delta"] for n in found["rows"]] == [-100000, 0, -100000]
    assert [x["item"] for x in found["changes"]] == ["식대"]
    assert three_months == old


@pytest.mark.parametrize("case", ["no-id", "id-clash", "multiple", "invalid-date", "other-name",
                                  "missing-month", "wrong-company", "amount-differs", "negative", "unread",
                                  "extra-form", "no-older", "draft", "excluded", "hidden-value", "new-hire"])
def test_ambiguous_or_unsteady_lookback_is_not_labelled(three_months, case):
    now, prior, older = three_months
    c = older[0]
    if case == "no-id":
        c.employee.emp_no = c.employee.birth = None
    elif case == "id-clash":
        c.employee.emp_no = "902"
    elif case == "multiple":
        older.append(deepcopy(c))
    elif case == "invalid-date":
        c.employee.birth = "1991-02-29"
    elif case == "other-name":
        c.employee.name = "김시연"
    elif case == "missing-month":
        c.period = "2026-10"
    elif case == "wrong-company":
        c.workplace = "가상식당"
    elif case == "amount-differs":
        meal(c).amount.value -= 1
    elif case == "negative":
        meal(now[0]).amount.value = Decimal(-1)
    elif case == "unread":
        meal(now[0]).amount.value = None
    elif case == "extra-form":
        item = deepcopy(meal(now[0]))
        item.amount.value = Decimal(100000)
        now[0].items.append(item)
    elif case == "no-older":
        older.clear()
    elif case == "draft":
        prior[0].status = Status.REVIEW
    elif case == "excluded":
        now[0].status = Status.EXCLUDED
    elif case == "hidden-value":
        prior[0].net.value = None
    elif case == "new-hire":
        now[0].employee.birth = "1999-01-01"
        now[0].employee.emp_no = "903"
    result = compare(three_months)
    assert not result or not result["changes"]


def test_count_only_identified_pairs_even_when_company_total_increases(three_months):
    now, _, _ = three_months
    other = deepcopy(now[0])
    other.employee.birth = "1998-10-15"
    other.employee.emp_no = "902"
    other.record_id = "new"
    now.append(other)
    result = compare(three_months)
    assert result["people"] == 2 and result["paired"] == result["compared"] == 1
    assert result["paired_delta"] == -100000 and result["rows"][-1]["delta"] > 0
    assert [item["current"] for item in result["changes"]] == ["2027-01"]
