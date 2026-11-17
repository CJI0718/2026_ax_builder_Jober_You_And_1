"""Invented toy numbers only. Run with Python 3.12; no third-party packages."""
import json
import unittest
from decimal import Decimal as D
from currency_units import gate

# expected=None means unsafe/ambiguous evidence must not be accepted.
CASES = [
    ("clean_suffix", ("10,000원", "2,000원", "8,000원"), None, (D(10000),D(2000),D(8000))),
    ("legitimate_thousands", ("10천원", "2천원", "8천원"), None, (D(10000),D(2000),D(8000))),
    ("table_only_unit", ("10", "2", "8"), "천원", (D(10000),D(2000),D(8000))),
    ("unknown_unit", ("10달러", "2달러", "8달러"), None, None),
    ("missing_unit", ("10", "2", "8"), None, None),
    ("conflicting_unit", ("10원", "2원", "8원"), "천원", None),
    ("mixed_wrong_scale", ("10원", "2원", "8천원"), None, None),
    ("bad_grouping", ("1,00원", "20원", "80원"), None, None),
    ("duplicate_suffix", ("100원원", "20원원", "80원원"), None, None),
    ("dash_is_unknown", ("100원", "-", "100원"), None, None),
]


def run_summary():
    summary = {}
    for mode in ("old_numeric", "loose", "strict"):
        accepted = wrong = correct = 0
        for _, values, unit, expected in CASES:
            result = gate(values, mode, table_unit=unit)
            accepted += result is not None
            wrong += result is not None and (expected is None or result != expected)
            correct += result is not None and expected is not None and result == expected
        summary[mode] = {"cases": len(CASES), "valid_cases": 3, "accepted": accepted,
                         "correct_valid": correct, "wrong_or_unsafe_accepted": wrong}
    return summary


class SyntheticUnitTest(unittest.TestCase):
    def test_strict_cases(self):
        for label, values, unit, expected in CASES:
            with self.subTest(label=label):
                self.assertEqual(gate(values, "strict", table_unit=unit), expected)

    def test_full_candidate_evidence_gate(self):
        values = ("10원", "2원", "8원")
        for count in (0,2,True):
            self.assertIsNone(gate(values, "strict", period_count=count))
        self.assertIsNone(gate(values, "strict", identity_present=False))

    def test_common_mode_limit(self):
        # Consistent scale errors still balance. No external truth is available to gate().
        self.assertIsNotNone(gate(("100천원","20천원","80천원"), "strict"))


if __name__ == "__main__":
    print(json.dumps(run_summary(), indent=2))
    unittest.main()
