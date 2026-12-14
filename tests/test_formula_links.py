"""엑셀의 저장된 값과 검산이 맞더라도 다른 직원의 칸을 참조한 수식은 확인한다."""
from io import BytesIO
import random

import pytest

from jober_payroll import review
from jober_payroll.formula_links import arithmetic_refs
from jober_payroll.schema import Status
from scripts import bench_formula_links as bench
from test_delivery import company


@pytest.mark.parametrize("formula", [
    '=N("C4")', '="C4"', '=IF(B5=1,C4,D5)', '=SUMIF(A1:A300,"기본",C1:C300)',
    '=VLOOKUP(B6,A1:Z100,3,0)', '=SUM(A1:AZ3000)', '=other', '=[file]other!C4',
    '=INDIRECT("C"&4)', '="', '=SUM(C4:Z9999999)', '=SUM(C4:E9,D1:AZ1000)', '=SUM(C4:::D4)',
])
def test_do_not_treat_lookups_text_or_unbounded_regions_as_direct_refs(formula):
    assert not arithmetic_refs(formula, "급여")


def test_arithmetic_combines_small_regions_and_quoted_names():
    assert arithmetic_refs("=ROUND(SUM('12월 ''급여'!$B5:C$6)+D7,0)", "ABC") == {
        ("12월 '급여", 5, 2), ("12월 '급여", 5, 3), ("12월 '급여", 6, 2), ("12월 '급여", 6, 3), ("abc", 7, 4)}


def test_same_amount_checks_on_rule_and_replayed_layouts(tmp_path):
    all_modes = list(bench.run(tmp_path, 311287, len(bench.SCENARIOS)))
    assert len(all_modes) == 3 * len(bench.SCENARIOS)
    assert all(not result["failures"] for mode, result, detail in all_modes)
    assert sum(result["conflict"] for _, result, _ in all_modes) == 3 * len(bench.CROSS)


def test_only_confirm_after_each_reference_is_checked(company, tmp_path):
    import monthly_inquiry
    run, _, c, _ = company
    data, row, addr, ref, formula = bench.sample(tmp_path, random.Random(311287), 0, "직접")
    path, _ = bench.w.workbook(tmp_path, data, 0, False)
    bench.inject(path, {addr: formula})
    response = c.post("/upload", data={"file": (BytesIO(path.read_bytes()), path.name)})
    assert response.status_code == 302
    rec = next(rec for _, rec in run.STATE["index"].values() if rec.file == path.name and rec.row_source.row == row)
    rid = rec.record_id
    question, = rec.questions
    k = review.classify(question)
    assert k.code == "formula_link" and k.owner == review.OWNER_OFFICE
    detail = monthly_inquiry._detail(rec, k.code, k.label, question)
    assert detail[2] == f"{addr} → {ref}"
    assert all(check.ok for check in rec.checks) and rec.status == Status.REVIEW
    assert c.get(f"/statement/{rid}.pdf").status_code == 403
    view = c.get(f"/review/{rid}").text
    assert "다른 직원 칸 참조" in view and "이 파일의 같은 사유 모두" not in view
    values = dict(revision=run._review_revision(rec), op="ack", code=k.code, question=question, reason="작성처 회신 확인")
    result = c.post(f"/review/{rid}/act", data={**values, "scope": "file"}, follow_redirects=True)
    assert "직원별로 각 칸" in result.text and run.STATE["index"][rid][1].status == Status.REVIEW
    c.post(f"/review/{rid}/act", data=values)
    assert run.STATE["index"][rid][1].status == Status.CONFIRMED
    assert c.get(f"/statement/{rid}.pdf").status_code == 200
