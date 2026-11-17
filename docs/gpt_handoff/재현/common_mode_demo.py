"""Synthetic-only safety test; no input files or network. Python 3.10+."""
from collections import Counter
from dataclasses import dataclass, replace
import json

@dataclass(frozen=True)
class Record:
    row: int
    worker: str
    period: str
    gross: int
    deduct: int
    net: int

truth = (
    Record(1, "SYNTH-A", "2099-01", 400, 70, 330),
    Record(2, "SYNTH-B", "2099-01", 700, 100, 600),
    Record(3, "SYNTH-C", "2099-01", 900, 80, 820),
)
a,b,c = truth
Cases = {
    "clean": (truth, truth),
    "numeric_ocr": ((replace(a, net=a.net+1), b, c), truth),
    "compensated_gross_net": ((replace(a, gross=a.gross+1, net=a.net+1), b, c), truth),
    "same_month_misread_both_parsers": (tuple(replace(v, period="2099-02") for v in truth), None),
    "same_10x_units_both_parsers": (tuple(replace(v, gross=v.gross*10, deduct=v.deduct*10, net=v.net*10) for v in truth), None),
    "worker_swap": ((replace(a, worker=b.worker), replace(b, worker=a.worker), c), truth),
    "drop_and_duplicate_equal_count": ((b,b,c), truth),
}
expected = {x.row:x for x in truth}

def compatible(r):
    return r.gross-r.deduct==r.net

def compare(guess, witness):
    by_row={x.row:x for x in witness}
    return [x for x in guess if compatible(x) and by_row.get(x.row)==x]

def counts(rows):
    return Counter(x.row for x in rows)

def summary(rows):
    seen=Counter()
    good=0
    for x in rows:
        seen[x.row]+=1
        good+=int(seen[x.row]==1 and expected.get(x.row)==x)
    return {"accepted":len(rows), "incorrect_or_duplicate_accepted":len(rows)-good,
            "correct_reference_records":good, "reference_denominator":len(truth)}

report={}
for name,(guess,witness) in Cases.items():
    witness=guess if witness is None else witness
    arithmetic=[x for x in guess if compatible(x)]
    agreement=compare(guess,witness)
    # A frozen synthetic reference here models independently established evidence.
    # It does not prove deployment has such evidence.
    strict=compare(guess,truth) if counts(guess)==counts(truth) else []
    report[name]={k:summary(v) for k,v in zip(
        ("arithmetic","same_source_agreement","frozen_reference_with_coverage"),
        (arithmetic,agreement,strict)
    )}

assert report["same_month_misread_both_parsers"]["same_source_agreement"]["incorrect_or_duplicate_accepted"]==3
assert report["same_10x_units_both_parsers"]["same_source_agreement"]["incorrect_or_duplicate_accepted"]==3
assert report["drop_and_duplicate_equal_count"]["frozen_reference_with_coverage"]["accepted"]==0
assert report["clean"]["frozen_reference_with_coverage"]["correct_reference_records"]==3
print(json.dumps(report,indent=2))
