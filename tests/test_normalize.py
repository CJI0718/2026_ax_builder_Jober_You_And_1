from decimal import Decimal

import pytest

from jober_payroll.normalize import parse_amount, parse_hours


@pytest.mark.parametrize("raw,expected", [
    (2740000, Decimal("2740000")),
    ("2,760,000원", Decimal("2760000")),      # 말랑솔분식 xlsx
    ("2,380,000", Decimal("2380000")),        # 라임결네일 나하고 출력
    ("(52,300)", Decimal("-52300")),
    (-52300, Decimal("-52300")),              # 여울담 소득세 음수
    ("₩1,000", Decimal("1000")),
])
def test_numbers(raw, expected):
    p = parse_amount(raw)
    assert p.kind == "number"
    assert p.value == expected


def test_dash_is_not_zero_by_default():
    p = parse_amount("-")
    assert p.value is None and p.kind == "dash"
    assert parse_amount("-", dash_is_zero=True).value == 0


def test_blank_is_not_zero():
    assert parse_amount(None).value is None
    assert parse_amount("  ").kind == "blank"


def test_thousand_won_unit():
    # 핏담짐: 단위 천원, 소수 포함
    assert parse_amount(170.52, unit_multiplier=1000).value == Decimal("170520.00")


def test_text_rejected():
    assert parse_amount("식대 20만 포함").value is None
    assert parse_amount("1,23,4").value is None


def test_hours():
    assert parse_hours("209:00").value == Decimal(209)
    assert parse_hours("10:30").value == Decimal("10.5")
    assert parse_hours("１０：３０").value == Decimal("10.5")
    for time in ("4:60", "4:99", "8:4", "23:60:00"):
        assert parse_hours(time).value is None
    assert parse_hours("22일").value == Decimal(22)
    assert parse_hours("8시간").value == Decimal(8)
