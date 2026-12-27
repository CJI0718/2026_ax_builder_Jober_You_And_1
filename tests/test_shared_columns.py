"""공통 열의 수정 요청은 직원별 정보 없이 같은 원본 위치를 한 번만 표시한다."""
import io

import pytest

from test_delivery import company
from scripts import bench_legend as L
from jober_payroll import review
from jober_payroll.schema import Status
from openpyxl.utils import get_column_letter


@pytest.mark.parametrize("case", ["상충지방", "불명전후", "국세미정"])
def test_shared_column_requests_are_scoped_and_do_not_release(company, tmp_path, monkeypatch, case):
    run, mobile, client, _ = company
    monkeypatch.setitem(L.AMBIGUOUS, "국세미정", {"소득세":"국세 원천징수분"})
    path, data = L.headings(tmp_path, 1667, 1, case)
    name = next(iter(L.AMBIGUOUS[case]))
    where = get_column_letter(data.cols[name]) + "열"
    code = "unknown_tax" if case == "국세미정" else "header_scope"
    result = client.post("/upload", data={"file": (io.BytesIO(path.read_bytes()), path.name)})
    assert result.status_code == 302
    key, res = next((k,v) for k,v in run.STATE["results"].items() if v.file == path.name)
    rows = res.records
    assert len(rows) == len(data.rows)
    assert all(r.status == Status.REVIEW for r in rows)
    assert all([review.classify(q).code for q in r.questions] == [code] for r in rows)
    wp, period = rows[0].workplace, rows[0].period
    office = review.office_inquiry(res)
    assert office["n"] == 1
    assert len(office["items"][0]["rids"]) == len(rows)
    marker = "세금 항목 확인" if code == "unknown_tax" else "열 제목 확인"
    for url in (f"/file/{key}",f"/c/{wp}/{period}/files"):
        response = client.get(url)
        assert response.status_code == 200 and marker in response.get_data(as_text=True)
    page = client.get(f"/inquiry/{key}").get_data(as_text=True)
    assert page.count("원본 대조") == 1 and where in page
    if code == "header_scope":
        assert "새 버전으로 교체" in page
    state = mobile.M()
    state.profile.update(company=wp, office="시연사무소", office_addr="demo@example.test")
    with run.app.test_request_context("/m"):
        mobile.review_period(state, wp, period)
        card = mobile._monthly(state, period)
    state.save()
    assert len(card["groups"]) == len(card["groups"][0]["lines"]) == 1
    assert card["groups"][0]["lines"][0]["loc"] == where
    assert where in client.get(f"/m/office/{period}").get_data(as_text=True)
    for text in (office["text"], card["mail"]["body"]):
        assert text.count(where) == 1 and f"{len(rows)}명" in text
        assert review.HEADER_ASK[code] in text
        assert all(r.employee.name not in text and r.employee.birth not in text for r in rows)
    assert not run.read_log() and not run.STORE.data["inquiries"]
    assert all(r.status == Status.REVIEW for r in rows)


def test_shared_columns_on_two_sheets_do_not_merge(company, tmp_path):
    import copy
    from dataclasses import replace
    from monthly_inquiry import topics
    path, _ = L.headings(tmp_path, 1667, 1, "합산영문")
    res = L.pipeline.process_file(str(path))
    L.pipeline.finish([res])
    rows = copy.deepcopy(res.records)
    for r in rows:
        r.record_id += "_2"
        r.row_source = replace(r.row_source, sheet="두 번째 지점")
    res.records.extend(rows)
    pc = review.office_inquiry(res)
    assert pc["n"] == 2
    assert sorted(len(group["rids"]) for group in pc["items"]) == [len(rows), len(rows)]
    mobile = topics(res.records, lambda *_: False)
    assert len(mobile) == 1 and len(mobile[0]["lines"]) == 2
    assert {line["origin"][1] for line in mobile[0]["lines"]} == {"직원 급여", "두 번째 지점"}
    assert all(r.employee.name not in pc["text"] for r in res.records)


def test_personal_issue_uses_source_row_instead_of_birth_date(company):
    from types import SimpleNamespace
    _, _, _, records = company
    rec = records[0]
    rec.status = Status.REVIEW
    rec.questions = ["원본 각주가 임시값이라고 밝힘"]
    inquiry = review.office_inquiry(SimpleNamespace(file=rec.file, records=[rec]))
    assert rec.employee.name in inquiry["text"]
    assert rec.row_source.short() in inquiry["text"]
    assert rec.employee.birth and rec.employee.birth not in inquiry["text"]
