"""모바일 첫 설정에서 회사명만 빠진 가상 대장을 담당자가 직접 확인한다."""
from io import BytesIO
from pathlib import Path

import pytest
import openpyxl

from jober_payroll.schema import Status
from test_mobile_dispute_revision import env


@pytest.fixture
def first(env, monkeypatch):
    run, mobile, c = env
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setattr(run, "PRELOAD_SAMPLES", False)
    monkeypatch.setattr(run, "STATE", dict(processed_at=None, results={}, index={}, paths={}))
    c.get("/m")
    return env


def upload(c, content=None, name="급여대장.xlsx", sheets=1, title=None):
    if not content:
        book = openpyxl.Workbook()
        for i in range(sheets):
            sheet = book.active if not i else book.create_sheet()
            sheet.append([title or "2026년 11월 급여대장 (지급일 2026-12-05)"])
            sheet.append(["성명", "생년월일", "기본급", "소득세", "지급총액", "공제총액", "실지급액"])
            for n in ("김시연", "이예제"):
                sheet.append([n, "1994-03-24", 2200000, 10000, 2200000, 10000, 2190000])
        buf = BytesIO()
        book.save(buf)
        book.close()
        content = buf.getvalue()
    return c.post("/m/upload", data={"file": (BytesIO(content), name)}, follow_redirects=True)


def form(mobile, wp="가상카페"):
    prompt = mobile.M().data["company_prompt"]
    return ("/m/company/" + prompt["token"],
            dict(revision=prompt["revision"], confirm="yes", source="작성처 회신", company=wp))


def test_operator_names_single_company_and_proceeds(first):
    run, mobile, c = first
    page = upload(c)
    assert "사업장명 확인하고 계속하기" in page.text
    link, fields = form(mobile, "가을/봄 #1 (주)")
    assert link in page.text and "김시연" in c.get(link).text
    assert not mobile.M().profile.get("company")
    assert not run.STORE.actions
    assert c.post(link, data=fields).status_code == 302
    state = mobile.M()
    assert state.stage == "contacts" and state.profile["company"] == fields["company"]
    assert len(state.data["mails"]) == 1
    run.load_all()
    records = run._co_records(fields["company"], "2026-11")
    assert len(records) == 2
    assert all("작성처 회신" in r.workplace_source for _, r in records)
    assert len(run.STORE.actions) == 1 and not run.read_log()
    assert c.get(link).status_code == 302
    assert c.post(link, data=fields).status_code == 409
    assert len(run.STORE.actions) == 1
    c.post("/m/reset")
    assert not run.STORE.actions


@pytest.mark.parametrize("invalid", [
    {"company": ""}, {"company": "중소기업"}, {"company": "(사업장명 없음)"}, {"company": "  /  "},
    {"source": ""}, {"source": "추측"}, {"confirm": "no"}, {"company": "구분\n테스트"},
])
def test_requires_reason_and_confirmation(first, invalid):
    run, mobile, c = first
    upload(c)
    link, fields = form(mobile)
    assert c.post(link, data={**fields, **invalid}).status_code == 400
    assert not run.STORE.actions and not mobile.M().profile.get("company")
    assert not run.read_log()


def test_existing_pc_month_not_merged(first):
    run, mobile, c = first
    upload(c)
    link, fields = form(mobile, "데모카페")
    src = Path(mobile.demo_files()[0]).read_text(encoding="utf-8-sig")
    (Path(run.UPLOADS) / "PC.csv").write_text(src.replace("2026-07", "2026-11"), encoding="utf-8-sig")
    assert c.post(link, data=fields).status_code == 409
    assert not run.STORE.actions and not run.read_log()


def test_stale_company_and_new_file(first):
    run, mobile, c = first
    upload(c)
    link, fields = form(mobile)
    assert c.post(link, data=dict(fields, revision="old")).status_code == 409
    upload(c, name="최종.xlsx")
    assert c.post(link, data=fields).status_code == 409
    link, fields = form(mobile)
    (Path(run.UPLOADS) / "최종.xlsx").write_bytes(b"broken")
    assert c.post(link, data=fields).status_code == 409
    assert not run.STORE.actions and not run.read_log()


def test_multiple_tables_or_known_company_never_overwritten(first):
    run, mobile, c = first
    upload(c, sheets=2)
    assert not mobile.M().data.get("company_prompt")
    upload(c, title="가상카페 급여대장 (귀속 2026-11, 지급일 2026-12-05)")
    assert not mobile.M().data.get("company_prompt") and mobile.M().profile["company"] == "가상카페"
    assert not run.STORE.actions and not run.read_log()


def test_realistic_team_06_finishes_setup_without_clearing_other_questions(first):
    run, mobile, c = first
    source = Path(__file__).resolve().parents[1] / "data/test_ledgers_20261214/엔진입력_8종"
    if not source.is_dir():
        pytest.skip("팀 자료 없음")
    original = next(source.glob("06_*.xlsx"))
    upload(c, original.read_bytes(), original.name)
    link, fields = form(mobile)
    assert c.post(link, data=fields, follow_redirects=True).status_code == 200
    assert mobile.M().stage == "contacts"
    assert (Path(run.UPLOADS) / original.name).read_bytes() == original.read_bytes()
    records = run._co_records("가상카페", "2026-11")
    assert len(records) == 4
    assert all(r.status == Status.REVIEW for _, r in records)
    assert all(not any("사업장명 근거" in q for q in r.questions) for _, r in records)
    assert not run.read_log()
