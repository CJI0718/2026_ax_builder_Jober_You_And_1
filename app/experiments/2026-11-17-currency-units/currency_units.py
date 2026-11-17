"""Dependency-free synthetic currency-unit ablation. No real input I/O."""
import re
from decimal import Decimal, InvalidOperation

SCALE = {"원": Decimal(1), "천원": Decimal(1000)}
PATTERN = re.compile(r"^([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(천원|원)?$")


def loose(value):
    """Deliberately unsafe comparator: removes unit text and assumes base units."""
    if value is None:
        return None
    text = str(value).strip()
    if text == "-":
        return Decimal(0)
    text = re.sub(r"[^0-9.+-]", "", text)
    try:
        result = Decimal(text)
    except InvalidOperation:
        return None
    return result if result.is_finite() else None


def strict(value, table_unit=None):
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    if len(text) > 128:
        return None
    match = PATTERN.fullmatch(text)
    if not match:
        return None
    digits, suffix = match.groups()
    if table_unit is not None and table_unit not in SCALE:
        return None
    if suffix and table_unit and suffix != table_unit:
        return None  # A declared shared unit contradicts a cell unit.
    unit = suffix or table_unit
    if unit not in SCALE:
        return None
    value = Decimal(digits.replace(",", ""))
    return value * SCALE[unit]


def gate(values, mode, *, table_unit=None, identity_present=True, period_count=1):
    """Candidate-level gate, not business approval. No oracle used here."""
    if mode == "strict" and (not identity_present or type(period_count) is not int or period_count != 1):
        return None
    if mode == "old_numeric":
        try:
            parsed = tuple(Decimal(str(v).replace(",", "")) for v in values)
        except InvalidOperation:
            return None
        if not all(v.is_finite() for v in parsed):
            return None
    else:
        parsed = tuple(strict(v, table_unit) if mode == "strict" else loose(v) for v in values)
    if any(v is None for v in parsed):
        return None
    return parsed if parsed[0] - parsed[1] == parsed[2] else None
