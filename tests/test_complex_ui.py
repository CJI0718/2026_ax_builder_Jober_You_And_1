"""직원별 원본 범위와 월별 문의. 한 명의 확인을 다른 사람에게 적용하지 않는다."""
import io

import pytest

from jober_payroll import review
from jober_payroll.schema import Status
from scripts.bench_complex import generate
from test_delivery import company


def upload(company, sample):
    run, mobile, c, _ = company
    response = c.post("/upload", data={"file": (io.BytesIO(sample.path.read_bytes()), sample.path.name)})
    assert response.status_code == 302
    m = mobile.M()
    m.profile.update(company="가상카페", office="시연사무소", office_addr="office@example.test")
    with run.app.test_request_context("/m"):
        mobile.review_period(m, "가상카페", sample.data.period)
    m.save()
    return [r for _, r in run.STATE["index"].values() if r.file == sample.path.name]


@pytest.mark.parametrize("kind", ["slips", "pages"])
def test_mobile_and_desk_show_the_same_payroll_ranges(company, tmp_path, kind):
    run, mobile, c, _ = company
    sample = generate(tmp_path, 171101, 13, kind)
    records = upload(company, sample)
    assert len(records) == len(sample.data.rows)
    desk = c.get("/c/가상카페/2026-12/check").get_data(as_text=True)
    assert desk.count('class="span-ref"') == len(records)
    mobile_home = c.get("/m").get_data(as_text=True)
    assert "사무소에 확인할 1가지" in mobile_home
    letter = c.get("/m/office/2026-12").get_data(as_text=True)
    for record in records:
        span = review.source_span(record)
        assert span and span in desk and span in letter and span in mobile_home
        rid = record.record_id
        phone = c.get("/m/row/"+rid).get_data(as_text=True)
        assert span in phone and record.employee.name in phone
        assert all(r.employee.name not in phone for r in records if r != record)
        assert record.employee.birth not in letter
    assert desk.index(review.source_span(records[0])) < desk.index(review.source_span(records[1]))


def test_only_selected_employee_can_be_acknowledged(company, tmp_path):
    run, mobile, c, _ = company
    sample = generate(tmp_path, 171101, 13, "slips")
    records = upload(company, sample)
    rec = records[1]
    key, _ = run.STATE["index"][rec.record_id]
    result = run.STATE["results"][key]
    window = review.original_window(run.STATE["paths"][key], rec, result.tables)
    cells = [cell["v"] for row in window["rows"] for cell in row["cells"]]
    assert rec.employee.name in cells and "기본급" in cells and "소득세" in cells
    assert all(other.employee.name not in cells for other in records if other != rec)
    question = next(q for q in rec.questions if review.classify(q).code == "slip_scope")
    buf = dict(op="ack", code="slip_scope", question=question, reason="원본 범위 확인",
               revision=run._review_revision(rec))
    url = "/review/"+rec.record_id+"/act"
    response = c.post(url, data=dict(buf, scope="file"))
    assert response.status_code == 302 and "k=err" in response.location
    assert all(run.STATE["index"][r.record_id][1].status == Status.REVIEW for r in records)
    assert c.post(url, data=buf).status_code == 302
    assert run.STATE["index"][rec.record_id][1].status == Status.CONFIRMED
    assert all(run.STATE["index"][r.record_id][1].status == Status.REVIEW for r in records if r != rec)
    newer = c.get("/m/office/2026-12").get_data(as_text=True)
    assert rec.employee.name not in newer and records[0].employee.name in newer


def test_paragraphs_require_individual_review(company, tmp_path):
    from types import SimpleNamespace
    from scripts import bench_paragraphs as P
    run, mobile, c, _ = company
    ex, lines = P.sample(17011, 0, "tabs", "normal")
    path = tmp_path / "문단급여.docx"
    P.create(path, lines)
    records = upload(company, SimpleNamespace(data=ex.data, path=path))
    assert len(records) == len(ex.data.rows)
    rec = records[1]
    assert review.source_span(rec) == "문단 4행"
    question = next(q for q in rec.questions if review.classify(q).code == "paragraph")
    buf = dict(op="ack", code="paragraph", question=question, reason="문단별 순서 확인",
               revision=run._review_revision(rec))
    review.apply_post(records, SimpleNamespace(actions=[
        dict(op="ack", target={"file": rec.file}, args=buf, by="테스트", at="", id=1, reason=buf["reason"])
    ]))
    assert all(r.status == Status.REVIEW for r in records)
    url = "/review/"+rec.record_id+"/act"
    response = c.post(url, data=dict(buf, scope="file"))
    assert "k=err" in response.location
    assert all(run.STATE["index"][r.record_id][1].status == Status.REVIEW for r in records)
    assert c.post(url, data=buf).status_code == 302
    assert run.STATE["index"][rec.record_id][1].status == Status.CONFIRMED
    assert all(run.STATE["index"][r.record_id][1].status == Status.REVIEW for r in records if r != rec)


def test_one_employer_cannot_confirm_layout_for_another(company, tmp_path):
    from types import SimpleNamespace
    from scripts import bench_documents as D
    run, _, client, _ = company
    ex = D.compose(901207, 0, "twoline", "employer")
    path = tmp_path / "사업장두곳.docx"
    D.word(path, ex)
    records = upload(company, SimpleNamespace(data=ex.data, path=path))
    assert {r.workplace for r in records} == {"가상카페", "가상제과"}
    rid = records[-1].record_id
    url = "/review/"+rid+"/act"
    for code in ("doc_title", "block_layout"):
        rec = run.STATE["index"][rid][1]
        assert rec.status == Status.REVIEW
        question = next(q for q in rec.questions if review.classify(q).code == code)
        data = dict(op="ack", code=code, question=question, reason="개인별 원본 대조",
                    revision=run._review_revision(rec))
        page = client.get("/review/"+rid)
        assert page.status_code == 200 and 'name="scope"' not in page.get_data(as_text=True)
        refused = client.post(url, data=dict(data, scope="file"))
        assert refused.status_code == 302 and "k=err" in refused.location
        assert all(run.STATE["index"][r.record_id][1].status == Status.REVIEW for r in records)
        assert client.post(url, data=data).status_code == 302
    assert run.STATE["index"][rid][1].status == Status.CONFIRMED
    assert all(run.STATE["index"][r.record_id][1].status == Status.REVIEW for r in records[:-1])


def test_unread_scan_asks_for_clear_original(company, monkeypatch):
    from jober_payroll.grid import Grid, Cell
    from jober_payroll.schema import SourceRef
    run, *_ = company
    frame = Grid("시험.png", "p1", kind="ocr")
    monkeypatch.setattr(review, "_grids", lambda _: [frame])
    assert "선명한 원본" in run._ocr_issue("시험.png")
    frame.cells[1, 1] = Cell("OCR 불가: 테스트", SourceRef(frame.file, page=1, row=1, col=1))
    assert "이 서버" in run._ocr_issue("시험.png")
