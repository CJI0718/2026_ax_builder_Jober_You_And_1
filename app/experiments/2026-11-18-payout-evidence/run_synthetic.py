"""Entirely invented payout evidence; aggregate output only. Python stdlib."""
from dataclasses import dataclass, replace
from collections import Counter
from pathlib import Path
import json


@dataclass(frozen=True)
class Ledger:
    person: str
    account: str
    ref: str | None
    scope: str
    currency: str
    gross: int
    deduction: int
    net: int


@dataclass(frozen=True)
class Bank:
    ref: str | None
    account: str
    scope: str
    currency: str
    debit: int


# Independently predeclared fictional books, bank postings and identity registry.
# These constants are toy values, never sourced from real documents.
TRUTH = (
    Ledger("toy_a", "sandbox_a", "demo_a", "period_demo", "KRW", 150, 30, 120),
    Ledger("toy_b", "sandbox_b", "demo_b", "period_demo", "KRW", 240, 40, 200),
)
BANK_TRUTH = (
    Bank("demo_a", "sandbox_a", "period_demo", "KRW", 120),
    Bank("demo_b", "sandbox_b", "period_demo", "KRW", 200),
)
REGISTRY = {"toy_a": "sandbox_a", "toy_b": "sandbox_b"}


def row_truth(row):
    expected = next((r for r in TRUTH if r.person == row.person), None)
    net_correct = bool(expected and row.account == expected.account and row.scope == expected.scope
                       and row.currency == expected.currency and row.net == expected.net)
    full_correct = bool(net_correct and row.gross == expected.gross and row.deduction == expected.deduction)
    return net_correct, full_correct


def evidence_match(ledger, bank, use_registry=True):
    """Only confirms uniquely linked net payouts, never gross/deduction correctness."""
    lrefs = Counter(r.ref for r in ledger if r.ref)
    brefs = Counter(r.ref for r in bank if r.ref)
    people = Counter(r.person for r in ledger)
    bank_map = {r.ref: r for r in bank if r.ref and brefs[r.ref] == 1}
    approved = []
    used = set()
    for i, r in enumerate(ledger):
        b = bank_map.get(r.ref)
        if (not r.ref or lrefs[r.ref] != 1 or brefs[r.ref] != 1 or people[r.person] != 1
                or b is None or r.ref in used or (use_registry and REGISTRY.get(r.person) != r.account)):
            continue
        if (r.account, r.scope, r.currency, r.net) != (b.account, b.scope, b.currency, b.debit):
            continue
        if r.gross - r.deduction != r.net:
            continue
        used.add(r.ref)
        approved.append(i)
    return approved, bool(ledger) and bool(bank) and len(used) == len(bank) and len(approved) == len(ledger)


def case_definitions():
    # Freeze case construction before evaluating. Mutations never alter truth/registry.
    a, b = TRUTH
    x, y = BANK_TRUTH
    return {
        "clean_reversed_bank_order": ([a,b], [y,x]),
        "equal_total_net_swap": ([replace(a,net=b.net,gross=b.net+a.deduction), replace(b,net=a.net,gross=a.net+b.deduction)], [x,y]),
        "missing_refs": ([replace(a,ref=None),replace(b,ref=None)], [x,y]),
        "duplicates_both_sides": ([a,a,b], [x,x,y]),
        "aggregate_only_right_total": ([a,b], [Bank(None,"batch_only","period_demo","KRW",320)]),
        "extra_debit": ([a,b], [x,y,Bank("demo_extra","sandbox_extra","period_demo","KRW",15)]),
        "ledger_common_scale": ([replace(r,gross=r.gross*10,deduction=r.deduction*10,net=r.net*10) for r in TRUTH], [x,y]),
        "same_net_wrong_gross_deductions": ([replace(a,gross=a.gross+10,deduction=a.deduction+10),b], [x,y]),
        "identity_swap_keep_refs_accounts": ([replace(a,person=b.person),replace(b,person=a.person)], [x,y]),
        "wrong_scope": ([replace(a,scope="other_demo_period"),replace(b,scope="other_demo_period")], [x,y]),
        "wrong_currency": ([replace(a,currency="USD"),replace(b,currency="USD")], [x,y]),
        # Deliberately corrupted bank evidence, NOT valid independent ground truth.
        "common_mode_both_sources_scale": ([replace(r,gross=r.gross*10,deduction=r.deduction*10,net=r.net*10) for r in TRUTH], [replace(r,debit=r.debit*10) for r in BANK_TRUTH]),
    }


def scoped_totals_agree(ledger, bank):
    left, right = Counter(), Counter()
    for r in ledger:
        left[r.scope, r.currency] += r.net
    for r in bank:
        right[r.scope, r.currency] += r.debit
    return bool(ledger) and bool(bank) and set(left) == set(right) and left == right


def evaluate():
    results = {}
    for label, (ledger, bank) in case_definitions().items():
        agrees = bool(ledger) and bool(bank) and sum(r.net for r in ledger) == sum(r.debit for r in bank)
        scoped_agrees = scoped_totals_agree(ledger, bank)
        approved, net_batch = evidence_match(ledger, bank)
        ref_only, _ = evidence_match(ledger, bank, use_registry=False)
        net_true = sum(row_truth(ledger[i])[0] for i in approved)
        full_true = sum(row_truth(ledger[i])[1] for i in approved)
        # The total-only method has NO row attribution. Its dangerous implied approval
        # is measured separately, never presented as row evidence coverage.
        implied = list(range(len(ledger))) if agrees else []
        implied_net_true = sum(row_truth(ledger[i])[0] for i in implied)
        implied_full_true = sum(row_truth(ledger[i])[1] for i in implied)
        results[label] = {
            "ledger_rows": len(ledger), "bank_rows": len(bank),
            "ref_only_diagnostic_without_registry": {"accepted": len(ref_only), "wrong_net_rows": sum(not row_truth(ledger[i])[0] for i in ref_only)},
            "duplicate_person_occurrences_beyond_first": sum(n-1 for n in Counter(r.person for r in ledger).values()),
            "scoped_currency_total_baseline": {
                "all_scope_currency_groups_agree": scoped_agrees,
                "row_evidence_coverage": 0,
                "hypothetical_wrong_net_rows": sum(not row_truth(r)[0] for r in ledger) if scoped_agrees else 0,
            },
            "total_baseline": {
                "batch_total_agrees": agrees, "row_evidence_coverage": 0,
                "hypothetical_rows_if_total_used_as_approval": len(implied),
                "hypothetical_correct_net_rows": implied_net_true,
                "hypothetical_wrong_net_rows": len(implied)-implied_net_true,
                "hypothetical_wrong_full_ledger_rows": len(implied)-implied_full_true,
            },
            "evidence_aware": {
                "net_rows_accepted": len(approved), "net_rows_correct": net_true,
                "net_rows_wrong": len(approved)-net_true,
                "review_rows": len(ledger)-len(approved),
                "net_row_coverage": len(approved)/len(ledger),
                "net_batch_completeness_check": net_batch,
                "full_ledger_rows_if_misused_wrong": len(approved)-full_true,
                "complete_ledger_certified": False,
            },
        }
    return {"exclusively_synthetic": True, "cases": results,
            "summary": {
                "scenario_count": len(results),
                "ledger_row_occurrences": sum(v["ledger_rows"] for v in results.values()),
                "scoped_currency_agreement_scenarios": sum(v["scoped_currency_total_baseline"]["all_scope_currency_groups_agree"] for v in results.values()),
                "total_agreement_scenarios": sum(v["total_baseline"]["batch_total_agrees"] for v in results.values()),
                "total_agreement_with_no_row_evidence": sum(v["total_baseline"]["batch_total_agrees"] for v in results.values()),
                "evidence_net_accepted": sum(v["evidence_aware"]["net_rows_accepted"] for v in results.values()),
                "evidence_net_correct": sum(v["evidence_aware"]["net_rows_correct"] for v in results.values()),
                "evidence_net_wrong": sum(v["evidence_aware"]["net_rows_wrong"] for v in results.values()),
                "evidence_review_rows": sum(v["evidence_aware"]["review_rows"] for v in results.values()),
                "complete_ledgers_certified": 0,
                "excluding_deliberately_corrupted_common_mode": {"row_occurrences": sum(v["ledger_rows"] for k,v in results.items() if k != "common_mode_both_sources_scale"), "accepted": sum(v["evidence_aware"]["net_rows_accepted"] for k,v in results.items() if k != "common_mode_both_sources_scale"), "wrong": sum(v["evidence_aware"]["net_rows_wrong"] for k,v in results.items() if k != "common_mode_both_sources_scale")},
            },
            "limits": ["Invented scenarios, no real files or real bank calls.",
                       "Repeated toy records are not independent samples.",
                       "Registry and posted-bank evidence are assumed trusted except explicitly corrupted common-mode control.",
                       "Unique references alone do not establish person/account mapping.",
                       "Net payout match cannot certify gross, deductions, taxes, legal status, or complete ledger accuracy."]}


if __name__ == "__main__":
    result = evaluate()
    cases = result["cases"]
    assert cases["clean_reversed_bank_order"]["evidence_aware"]["net_rows_correct"] == 2
    assert cases["duplicates_both_sides"]["evidence_aware"]["net_rows_accepted"] == 1
    assert cases["identity_swap_keep_refs_accounts"]["evidence_aware"]["net_rows_accepted"] == 0
    assert cases["identity_swap_keep_refs_accounts"]["ref_only_diagnostic_without_registry"]["wrong_net_rows"] == 2
    assert cases["same_net_wrong_gross_deductions"]["evidence_aware"]["full_ledger_rows_if_misused_wrong"] == 1
    assert cases["extra_debit"]["evidence_aware"]["net_batch_completeness_check"] is False
    assert result["summary"]["complete_ledgers_certified"] == 0
    assert evidence_match([], []) == ([], False)
    assert scoped_totals_agree([], []) is False
    assert cases["equal_total_net_swap"]["scoped_currency_total_baseline"]["all_scope_currency_groups_agree"] is True
    assert cases["wrong_scope"]["scoped_currency_total_baseline"]["all_scope_currency_groups_agree"] is False
    assert cases["wrong_currency"]["scoped_currency_total_baseline"]["all_scope_currency_groups_agree"] is False
    for v in cases.values():
        e = v["evidence_aware"]
        assert e["net_rows_correct"] + e["net_rows_wrong"] == e["net_rows_accepted"]
        assert e["net_rows_accepted"] + e["review_rows"] == v["ledger_rows"]
    Path(__file__).with_name("aggregate_results.json").write_text(json.dumps(result, indent=2)+"\n")
    print(json.dumps(result["summary"], indent=2))
