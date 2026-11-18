"""Self-contained synthetic-only header + unit integration demonstration."""
import unittest
from decimal import Decimal
from unit_parser import strict, gate


def locate(rows, table_units=(), integrated=True):
    fields = ("지급총액", "공제총액", "실지급액")
    headers = [(i, row) for i, row in enumerate(rows) if all(x in row for x in fields)]
    if len(headers) != 1 or len(set(table_units)) > 1:
        return []
    i, header = headers[0]
    columns = [header.index(x) for x in fields]
    unit = next(iter(table_units), None)
    result = []
    for row in rows[i + 1:]:
        if len(row) <= max(columns):
            continue
        raw = tuple(row[c] for c in columns)
        value = gate(raw, "strict" if integrated else "old_numeric", table_unit=unit)
        if value is not None:
            result.append(value)
    return result


class SyntheticIntegration(unittest.TestCase):
    def test_native_without_unit_is_review(self):
        rows = [["지급총액", "공제총액", "실지급액"], [100,20,80]]
        self.assertEqual(len(locate(rows, integrated=False)), 1)
        self.assertEqual(locate(rows), [])

    def test_suffix_recovers_candidate(self):
        rows = [["지급총액", "공제총액", "실지급액"], ["100원","20원","80원"]]
        self.assertEqual(locate(rows, integrated=False), [])
        self.assertEqual(locate(rows), [(Decimal(100),Decimal(20),Decimal(80))])

    def test_table_unit_changes_emitted_values_not_only_check(self):
        rows = [["실지급액", "지급총액", "공제총액"], [8,10,2]]
        self.assertEqual(locate(rows, ["천원"]), [(Decimal(10000),Decimal(2000),Decimal(8000))])

    def test_unit_conflict_abstains(self):
        rows = [["지급총액", "공제총액", "실지급액"], [100,20,80]]
        self.assertEqual(locate(rows, ["원","천원"]), [])

    def test_duplicate_header_is_ambiguous(self):
        header = ["지급총액", "공제총액", "실지급액"]
        self.assertEqual(locate([header,[100,20,80],header], ["원"]), [])

    def test_single_amount_error_is_rejected(self):
        self.assertEqual(locate([["지급총액","공제총액","실지급액"],[100,20,81]],["원"]), [])

    def test_consistent_scale_error_remains_possible(self):
        rows = [["지급총액","공제총액","실지급액"],[1000,200,800]]
        self.assertEqual(len(locate(rows,["원"])), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
