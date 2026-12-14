"""직원·항목별 대조. 식별자가 없는 출력본은 당사자 확인과 별개로 취급한다."""
from copy import deepcopy
import random

import pytest

from jober_payroll import comparison as C, pipeline, review
from jober_payroll.schema import Status
from jober_payroll.workbook_trials import case, workbook


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")
    path, _ = workbook(tmp_path, case(random.Random(7519), 1), 1, False)
    main = pipeline.process_file(str(path))
    assert main.records[0].employee.name == main.records[-1].employee.name
    copy = deepcopy(main)
    copy.file = "출력.pdf"
    copy.kind = "pdf"
    for r in copy.records:
        r.file = copy.file
    copy.records.reverse()
    return main, copy


def test_equal_name_but_different_birth_is_not_an_amount_conflict(ledger):
    main, copy = ledger
    assert C.compare(main.records, copy.records).same
    assert review.same_ledger({"csv": main, "pdf": copy})["pdf"]["unverified"] == 0
    pipeline.finish([main, copy])
    assert all(r.status == Status.CONFIRMED for r in main.records + copy.records)
    assert all(sum("교차 대조" in n for n in r.notes) == 1 for r in main.records + copy.records)
    assert not review.same_ledger({"csv": main, "another": main, "pdf": copy})


def test_reordered_names_missing_identifiers_and_ambiguous_rows(ledger):
    main, copy = ledger
    copy.records[0].employee.birth = None
    assert not C.compare(main.records, copy.records).same
    assert not review.same_ledger({"xlsx": main, "pdf": copy})
    first, second = main.records[1], copy.records[-2]
    second.employee.birth = None
    assert not C.compare([first], [second]).same
    assert C.compare(main.records[1:3], copy.records[-3:-1]).unverified == 1
    assert not C.compare([first, first], [first, first]).same


def test_duplicate_items_and_different_gross_do_not_match(ledger):
    main, copy = ledger
    a, b = main.records[0], copy.records[-1]
    b.items.append(deepcopy(b.items[0]))
    assert not C.compare(main.records, copy.records).same
    b.items.pop()
    b.gross.value += 1
    assert C.difference(a, b) == "지급총액"
    b.gross.value -= 1
    b.net.value = None
    assert C.difference(a, b) == "실지급액"
    assert not review.same_ledger({"sheet": main, "pdf": copy})


def test_each_of_three_ledgers_checked_and_one_side_identifier_conflict(ledger):
    main, copy = ledger
    third = deepcopy(copy)
    third.file = "수정.xlsx"
    for r in third.records:
        r.file = third.file
    third.records[0].net.value += 10
    main.records[1].employee.emp_no = "A01"
    third.records[-2].employee.emp_no = "B02"
    pipeline.cross_check([copy, main, third])
    for r in (main.records[-1], copy.records[0], third.records[0]):
        assert any(review.classify(q).code == "cross" for q in r.questions)
    assert all("수정.xlsx" in q for q in main.records[-1].questions)
    assert any(review.classify(q).code == "cross_identity" for q in main.records[1].questions)
    assert not main.records[0].questions


def test_missing_date_and_payment_difference_are_not_equal(ledger):
    main, copy = ledger
    copy.records[0].pay_date = None
    assert C.compare(main.records, copy.records).issue.endswith("지급일")
    pipeline.cross_check([main, copy])
    assert any(review.classify(q).code == "cross" for q in main.records[-1].questions)
    assert not review.same_ledger({"input": main, "pdf": copy})


def test_one_fewer_worker_or_another_company_is_not_a_copy(ledger):
    main, copy = ledger
    assert not C.compare(main.records, copy.records[:-1]).same
    copy.records[0].workplace = "다른 사업장"
    assert not review.same_ledger({"main": main, "pdf": copy})
    copy.records[0].workplace = main.records[0].workplace
    copy.errors.append("다음 페이지 인식 실패")
    assert not review.same_ledger({"main": main, "pdf": copy})
