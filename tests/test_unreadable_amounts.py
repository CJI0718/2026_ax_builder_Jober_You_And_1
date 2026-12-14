"""금액 표기가 불명확하면 원본 칸을 남기고 담당자가 확인한 금액으로만 다시 검산한다."""
import csv
import io

import pytest
import openpyxl

from jober_payroll import review
from jober_payroll.pipeline import process_file
from jober_payroll.normalize import parse_amount
from jober_payroll.schema import Status
from jober_payroll.verify import sums_passed
from scripts import bench_money_cells as bench
from test_desktop import DEMO, desk


@pytest.mark.parametrize("bad", ["△-0", "△(50)", "△+5", "(-1)", "20 00 00", "200,000(추가 2만 원)",
                                 "50,000(미 확정)", "0(미지급)", "10(2월분)", 1e30, "9" * 5000])
def test_reject_overlapping_signs_unfinished_amounts_or_misplaced_spaces(bad):
    assert parse_amount(bad).value is None


@pytest.mark.parametrize("good", ["200 000", "200\u202f000", "200, 000", "200,000원(비과세)", "₩ 200,000", "+ 200000"])
def test_preserve_known_spellings(good):
    assert parse_amount(good).value == 200000


def test_each_spelling_against_three_paths(tmp_path):
    rows = list(bench.run(tmp_path, 45518, len(bench.BAD) + len(bench.OK)))
    assert len(rows) == 3 * (len(bench.BAD) + len(bench.OK))
    assert not any(stats["failures"] or stats["wrong_release"] for _, _, stats in rows)


@pytest.mark.parametrize("cell,key", [("B6", "지급:본봉"), ("B12", "gross")])
def test_card_amount_and_total_keep_their_own_worksheet(tmp_path, cell, key):
    src = next((DEMO[0].parents[1] / "raw").glob("*들꽃여울*.xlsx"))
    path = tmp_path / src.name
    book = openpyxl.load_workbook(src)
    book["함준민"][cell] = "△-0"
    book.save(path)
    book.close()
    rec = next(r for r in process_file(str(path)).records if r.employee.name == "함준민")
    assert rec.status == Status.REVIEW
    gap, = rec.amount_gaps
    assert gap.target == key and gap.source.sheet == "함준민" and gap.source.cell == cell


def broken(desk, changes):
    run, c = desk
    rows = list(csv.reader(io.StringIO(DEMO[0].read_text(encoding="utf-8-sig"))))
    for col, value in changes.items():
        rows[2][col-1] = value
    data = io.StringIO()
    csv.writer(data).writerows(rows[:-1])
    assert c.post("/upload", data={"file": (io.BytesIO(data.getvalue().encode("utf-8-sig")), DEMO[0].name)}).status_code == 302
    key, rec = next((k, r) for k, r in run.STATE["index"].values() if r.employee.name == "하현빈")
    assert rec.status == Status.REVIEW and not sums_passed(rec)
    return key, rec


def enter(desk, rec, key, n, reason="가상 작성처 확인"):
    run, c = desk
    data = {"op": "set_amount", "target": key, "value": str(n), "revision": run._review_revision(rec), "reason": reason}
    page = c.post(f"/review/{rec.record_id}/act", data=data, follow_redirects=True)
    assert page.status_code == 200
    return run.STATE["index"][rec.record_id][1], page.text


@pytest.mark.parametrize("col,raw,target,value", [
    (10, "△-2,000", "지급:주휴 수당", 0),
    (12, "200,000 (추가 5만원)", "지급:식대", 200000),
    (13, "32 87 652", "gross", 3287652),
    (14, "산출 중", "공제:국민연금보험료", 146630),
    (20, "작성처 대조중", "deduction_total", 391530),
    (21, "#REF!", "net", 2896122),
])
def test_reviewer_enters_amount_at_source_then_can_undo(desk, col, raw, target, value):
    import phone_source
    run, c = desk
    key, rec = broken(desk, {col: raw})
    rid = rec.record_id
    gap, = rec.amount_gaps
    assert gap.target == target and gap.source.col == col and gap.source.row == 3
    assert any(check.ok is None for check in rec.checks)
    page = c.get("/review/" + rid)
    assert "숫자로 확인할 칸" in page.text and f"원본 3행 {col}열 보기" in page.text
    if target != "net":
        assert "법정 기재사항 6/6" not in page.text
    assert c.get(f"/statement/{rid}.pdf").status_code == 403
    phone = phone_source.evidence(run.STATE["paths"][key], rec, run.STATE["results"][key].tables)
    assert raw not in str(phone) and any(x["address"] == f"3행 {col}열" for x in phone["entries"])
    r, _ = enter(desk, rec, target, value, reason=" ")
    assert r.amount_gaps
    r, text = enter(desk, r, target, value)
    assert not r.amount_gaps and r.status == Status.CONFIRMED and sums_passed(r)
    assert "원본 숫자 미판독" in text
    resolved = getattr(r, target) if ":" not in target else review._find_item(r, target).amount
    assert resolved.value == value and resolved.source == gap.source and resolved.edit["unread"]
    assert c.get(f"/statement/{rid}.pdf").status_code == 200
    run.STORE.undo_action(resolved.edit["action_id"], "검토자")
    run.load_all()
    r = run.STATE["index"][rid][1]
    assert r.status == Status.REVIEW and r.amount_gaps[0].source == gap.source
    assert c.get(f"/statement/{rid}.pdf").status_code == 403


def test_unresolved_second_cell_cannot_be_closed_by_first_amount(desk):
    key, rec = broken(desk, {12: "확인중", 20: "39153 0"})
    assert len(rec.amount_gaps) == 2
    rec, _ = enter(desk, rec, "지급:식대", 199999)
    assert rec.status == Status.REVIEW and len(rec.amount_gaps) == 1 and not review.linked_candidates(rec)
    rec, _ = enter(desk, rec, "deduction_total", 391530)
    assert rec.status == Status.REVIEW and not rec.amount_gaps
    rec, text = enter(desk, rec, "지급:식대", 200000)
    assert "직전 199,999" in text and rec.status == Status.CONFIRMED
