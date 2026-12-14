"""수식에 저장값이 없는 경우 원본의 빈칸과 실제 0원을 구별한다."""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import openpyxl
import pytest

from jober_payroll import pipeline, review
from jober_payroll.llm import layout, views
from jober_payroll.schema import Status
from jober_payroll.verify import sums_passed, verify_all
from test_delivery import company

import monthly_inquiry
import phone_source


@pytest.mark.parametrize("kind", ["rule", "model", "transpose"])
def test_blank_totals_link_to_original_cells(tmp_path, monkeypatch, kind):
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")
    book = openpyxl.Workbook()
    ws = book.active
    ws.title = "직원 급여"
    ws["A1"] = "회사명: 가상식당 | 귀속 2026-08 | 지급일 2026-09-10"
    labels = ["성명", "사번", "기본급", "지급총액", "소득세", "공제총액", "실지급액"]
    values = ["가상인", "KR-001", 2_000_000, "=C3", 200_000, "=E3", "=D3-F3"]
    if kind == "transpose":
        for r, (lab, value) in enumerate(zip(labels, values), 2):
            ws.cell(r, 1, lab)
            ws.cell(r, 2, {"=C3": "=B4", "=E3": "=B6", "=D3-F3": "=B5-B7"}.get(value, value))
    else:
        ws.append(labels)
        ws.append(values)
    path = str(tmp_path / "가상자료.xlsx")
    book.save(path)
    book.close()
    if kind == "model":
        roles = ["id", "id", "pay", "gross", "ded", "dedtot", "net"]
        fields = [dict(dr=0, c=c, label=lab, role=role, std=lab if role in ("id", "pay", "ded") else None)
                  for c, (lab, role) in enumerate(zip(labels, roles), 1)]
        result = layout.apply(dict(views=["grid:직원 급여"], first_data_row=3, block_height=1,
                                   fields=list(reversed(fields))), views.views(path))
        verify_all(result.records)
    else:
        result = pipeline.process_file(path)
    assert len(result.records) == 1 and not result.errors
    r = result.records[0]
    assert r.status == Status.REVIEW and not sums_passed(r)
    assert r.gross is r.net is r.deduction_total is None
    codes = {review.classify(q).code for q in r.questions}
    assert "no_formula_result" in codes and "no_gross" not in codes
    assert not any("열 없음" in x.detail for x in r.checks)
    expected = {"B5", "B7", "B8"} if kind == "transpose" else {"D3", "F3", "G3"}
    win = review.original_window(path, r, result.tables)
    assert {ref.cell for ref in win["positions"] if ref.cell in expected} == expected
    assert sum(c["state"] == "formula" for row in win["rows"] for c in row["cells"]) == 3
    entries = phone_source.evidence(path, r, result.tables)["entries"]
    assert {e["address"] for e in entries if e["warning"] and e["value"] == "수식 결과 없음"} == expected
    groups = monthly_inquiry.topics([r], lambda *_: False)
    assert [g["label"] for g in groups] == ["수식 결과가 없는 칸"]
    assert set(groups[0]["lines"][0]["loc"].split("·")) == expected


@pytest.mark.parametrize("missing", [0, 1, 5])
def test_phone_summary_is_not_zero_for_unknown_amount(company, missing):
    run, mobile, c, recs = company
    for i, r in enumerate(recs):
        if i < missing:
            r.net = None
            r.status = Status.REVIEW
        else:
            r.net.value = Decimal(0)
    with run.app.test_request_context("/m"):
        h = mobile.hero(mobile.M())
    assert h["amount"] == ("금액 확인 필요" if missing == 5 else "0원")
    assert h["missing"] == missing
    page = c.get("/m")
    assert ("실지급액 부분 합계" in page.text) == (missing == 1)
    assert ("5명 모두 실지급액을 확인할 수 없어요" in page.text) == (missing == 5)
    if missing:
        confirm = c.get("/m/confirm/2026-07")
        assert "금액 확인 필요" in confirm.text and "—원" not in confirm.text
        assert "전체 합계를 표시하지 않았어요" in c.get("/m/month/2026-07").text
    assert not run.read_log()


@pytest.mark.parametrize("fault", ["이번 달 누락", "전월 누락", "중복", "불연속", "완전", "연도 경계"])
def test_compare_only_adjacent_complete_months(company, monkeypatch, fault):
    run, mobile, _, recs = company
    prev, cur = deepcopy(recs), deepcopy(recs)
    for r in cur:
        r.net.value *= 2
    p, p0 = "2026-08", "2026-07"
    if fault == "이번 달 누락":
        cur[0].net = None
    elif fault == "전월 누락":
        prev[0].net = None
    elif fault == "중복":
        cur.append(deepcopy(cur[0]))
    elif fault == "불연속":
        p0 = "2026-05"
    elif fault == "연도 경계":
        p, p0 = "2027-01", "2026-12"
    wp = recs[0].workplace
    monkeypatch.setattr(run, "_companies", lambda: {wp: {"periods": [p0, p]}})
    monkeypatch.setattr(mobile, "company_recs", lambda wp, m: [("key", r) for r in (prev if m == p0 else cur)])
    alerts = mobile.detect_alerts(mobile.M(), wp, p)
    assert any(a["code"] == "net" for a in alerts) == (fault in ("완전", "연도 경계"))


def test_cross_check_without_cached_totals_has_no_zero_claim(company):
    _, mobile, _, recs = company
    path = next((Path(__file__).parents[1] / "data" / "test_ledgers_20261214" / "엔진입력_8종").glob("05_*.xlsx"), None)
    if path is None:
        pytest.skip("팀원 시험 파일 없음")
    report = mobile._cross_check(recs, str(path))
    assert report["same"] is None and "비교하지 않았어요" in report["detail"]
    assert "0원" not in report["detail"]
