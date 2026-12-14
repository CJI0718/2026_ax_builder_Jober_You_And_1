"""가상 급여대장으로 담당자가 금액을 여러 번 수정해도 원본·검산·되돌리기를 보존한다."""
import io

from flask import Flask
import pytest

from jober_payroll.schema import Status
from scripts import pt_lab
from test_mobile_dispute_revision import env


@pytest.fixture
def initial(env, monkeypatch):
    run, _, c = env
    monkeypatch.setattr(run, "PRELOAD_SAMPLES", False)
    monkeypatch.setattr(run, "STATE", dict(processed_at=None, results={}, index={}, paths={}))
    app = Flask(__name__)
    app.register_blueprint(pt_lab.bp)
    data = app.test_client().get("/pt/practice.csv")
    assert data.status_code == 200
    name = "가상연습카페_급여대장_2026-07.csv"
    page = c.post("/upload", data={"file": (io.BytesIO(data.data), name)}, follow_redirects=True)
    assert page.status_code == 200
    records = [r for k, r in run._co_records("가상연습카페", "2026-07")]
    assert len(records) == 5 and sum(r.status == Status.CONFIRMED for r in records) == 4
    rec = next(r for r in records if r.employee.name == "하현빈")
    return run, c, rec.record_id


def edit(initial, value, *, target="net", reason="가상 작성처 회신 확인", revision=None):
    run, c, rid = initial
    rec = run.STATE["index"][rid][1]
    form = dict(op="set_amount", target=target, value=value, reason=reason,
                revision=revision or run._review_revision(rec))
    page = c.post(f"/review/{rid}/act", data=form, follow_redirects=True)
    assert page.status_code == 200
    return run.STATE["index"][rid][1], page.get_data(as_text=True)


def test_check_again_before_pdf_and_undo_each_correction(initial):
    run, c, rid = initial
    rec = run.STATE["index"][rid][1]
    version = run._review_revision(rec)
    pdf = f"/statement/{rid}.pdf"
    assert rec.net.value == 2_996_122 and c.get(pdf).status_code == 403
    rec, text = edit(initial, "2896122", reason="  ")
    assert "사유" in text and not rec.net.edit
    rec, text = edit(initial, "2,939,999")
    assert "43,877원 차이" in text and "수정값 2,939,999" in text
    assert rec.net.edit["orig"] == "2996122" and "previous" not in rec.net.edit
    first = rec.net.edit["action_id"]
    assert rec.status == Status.REVIEW and c.get(pdf).status_code == 403
    rec, text = edit(initial, "2896122", revision=version)
    assert rec.net.value == 2_939_999 and "다른 화면" in text
    rec, text = edit(initial, "2,896,122")
    assert "수정 후 검산 일치" in text and "2,939,999" in text
    assert rec.status == Status.CONFIRMED and c.get(pdf).status_code == 200
    run.load_all()
    rec = run.STATE["index"][rid][1]
    assert rec.net.edit["orig"] == "2996122" and rec.net.edit["previous"] == "2939999"
    assert rec.net.value == 2_896_122 and rec.net.source.label() == "3행 21열"
    run.STORE.undo_action(rec.net.edit["action_id"], "대리인")
    run.load_all()
    rec = run.STATE["index"][rid][1]
    assert rec.net.value == 2_939_999 and rec.net.edit["orig"] == "2996122"
    assert c.get(pdf).status_code == 403
    run.STORE.undo_action(first, "대리인")
    run.load_all()
    rec = run.STATE["index"][rid][1]
    assert rec.net.value == 2_996_122 and not rec.net.edit


def test_item_corrections_keep_first_value_and_do_not_overwrite_total(initial):
    rec, text = edit(initial, "210000", target="지급:식대")
    assert 'data-total="net"' in text and 'data-total="gross"' in text
    rec, text = edit(initial, "220000", target="지급:식대")
    food = next(i.amount for i in rec.pay_items() if i.name_raw == "식대")
    assert food.edit["orig"] == "200000" and food.edit["previous"] == "210000"
    assert "20,000원 차이" in text and rec.gross.value == 3_287_652
    rec, text = edit(initial, "200000", target="지급:식대")
    assert 'data-total="gross"' not in text and rec.status == Status.REVIEW
