"""Synthetic XLSX storage versus CSV display units. Run with openpyxl and XlsxWriter."""
import csv
import io
from decimal import Decimal
from collections import Counter
from openpyxl import load_workbook
from xlsxwriter import Workbook

# Predefined clean/unsafe fixtures, with held rows explicitly distinct from wrong amounts.
AMOUNTS = (12000, 72000, 310000, -43000)
CASES = (
    ("xlsx_display_thousands", "xlsx", "천원", "#,", "display", "valid"),
    ("xlsx_grouping_won", "xlsx", "원", "#,###", None, "valid"),
    ("xlsx_stored_thousands", "xlsx", "천원", "#,###", "stored", "valid"),
    ("csv_exact_display_thousands", "csv", "천원", None, "exact", "valid"),
    ("xlsx_scale_no_basis", "xlsx", "천원", "#,", None, "ambiguous"),
    ("xlsx_scale_no_unit", "xlsx", None, "#,", "display", "ambiguous"),
    ("xlsx_explicit_conflict", "xlsx", "원", "#,", "conflict", "ambiguous"),
    ("xlsx_unsupported_format", "xlsx", "천원", "0.0,,", "display", "ambiguous"),
    ("csv_rounded_export", "csv", "천원", None, "rounded", "lossy"),
)
FACTORS = {"원": 1, "천원": 1000}
ORDINARY = {"General", "#,###", "#,##0", "0"}
DOCUMENTED_DISPLAY_ONLY = {"#,", "0,"}

def xlsx_bytes(stored, unit, style, contract):
    bio = io.BytesIO()
    with Workbook(bio, {"in_memory": True}) as w:
        ws = w.add_worksheet()
        ws.write_row(0, 0, ["unit", unit])
        ws.write_row(1, 0, ["basis", contract])
        ws.write_row(2, 0, ["person", "period", "field", "amount"])
        ws.write_row(3, 0, ["SYN-A", "2099-02", "synthetic_net"])
        ws.write_number(3, 3, stored, w.add_format({"num_format": style}))
    return bio.getvalue()

def csv_text(shown, unit, contract):
    bio = io.StringIO()
    writer = csv.writer(bio)
    writer.writerows((("unit", unit), ("basis", contract),
                      ("person", "period", "field", "amount"),
                      ("SYN-A", "2099-02", "synthetic_net", shown)))
    return bio.getvalue()

def read_xlsx(blob):
    with io.BytesIO(blob) as handle:
        w = load_workbook(handle, data_only=True)
        try:
            s = w.active
            return (s["B1"].value, s["D4"].number_format, s["B2"].value,
                    tuple(s.cell(4, i).value for i in range(1, 5)))
        finally:
            w.close()

def read_csv(blob):
    rows = list(csv.reader(io.StringIO(blob)))
    *identity, amount = rows[3]
    return rows[0][1], None, rows[1][1], (*identity, Decimal(amount))

def resolve(source, unit, style, contract, record, method):
    if unit not in FACTORS:
        return None
    *identity, amount = record
    if method == "label_only":
        return (*identity, amount * FACTORS[unit])
    if contract == "conflict":
        return None
    if source == "csv":
        if contract != "exact":
            return None
        return (*identity, amount * FACTORS[unit])
    if style in ORDINARY and contract in (None, "stored"):
        return (*identity, amount * FACTORS[unit])
    if style in DOCUMENTED_DISPLAY_ONLY and contract == "display" and unit == "천원":
        return (*identity, amount)
    return None

def evaluate():
    results = {m: Counter() for m in ("label_only", "representation")}
    cases = {}
    for name, source, unit, style, contract, scenario in CASES:
        per_case = {m: Counter() for m in results}
        for nominal in AMOUNTS:
            want = nominal + 431 if scenario == "lossy" else nominal
            bits = ("SYN-A", "2099-02", "synthetic_net", want)
            if source == "csv":
                assert want // 1000 == nominal // 1000
                data = read_csv(csv_text(nominal // 1000, unit, contract))
            else:
                stored = nominal // 1000 if name == "xlsx_stored_thousands" else nominal
                data = read_xlsx(xlsx_bytes(stored, unit, style, contract))
                assert data[-1][-1] == stored
            for mode, stats in results.items():
                predicted = resolve(source, *data, method=mode)
                label = ("held" if predicted is None else
                         "correct" if predicted == bits else "wrong")
                for counter in (stats, per_case[mode]):
                    counter[label] += 1
                    counter[scenario + "_" + label] += 1
        cases[name] = per_case
    assert results["label_only"]["valid_wrong"] == 4
    assert results["representation"]["valid_correct"] == 16
    assert results["representation"]["ambiguous_held"] == 16
    assert results["representation"]["lossy_held"] == 4
    return {"total": len(CASES)*len(AMOUNTS), "methods": results, "cases": cases}

if __name__ == "__main__":
    import json
    print(json.dumps(evaluate(), indent=2, ensure_ascii=False))
