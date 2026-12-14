"""한 행의 직원 식별 근거와 작성처 확인, 발송 경로."""
import csv
from io import BytesIO, StringIO

import pytest

from jober_payroll import delivery, headers, review
from jober_payroll.schema import Status
from scripts import bench_identity_columns as bench
from test_desktop import DEMO, desk


def test_wrong_employee_columns_recovered_or_blocked_in_all_paths(tmp_path):
    tests = list(bench.run(tmp_path, 721038, 24))
    assert len(tests) == 72
    assert all(not c["failure"] and not c["unsafe"] and not c["duplicate"] for *_, c in tests)
    assert sum(c["conflicts"] for *_, c in tests) == 24


@pytest.mark.parametrize("label", [
    "생년월일(부양가족)", "자녀 1 생년월일", "생년월일 [배우자]", "피부양자 생년월일",
    "사번(구)", "사원번호(이전)", "종전 사번", "담당자 사번", "Old EmpNo", "DOB(Dependent)"])
def test_reference_columns_are_not_current_employee_keys(label):
    assert headers.lookup(label)[0] == headers.INFO


def upload(c, label="DOB", *, remove_self=False, second=None):
    with DEMO[0].open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    rows[1].append(label)
    for i, row in enumerate(rows[2:]):
        value = second if second is not None else "2004-11-12"
        row.append(value if not i else row[1])
    if remove_self:
        for row in rows[1:]:
            del row[1]
    stream = StringIO()
    csv.writer(stream).writerows(rows)
    resp = c.post("/upload", data={"file": (BytesIO(stream.getvalue().encode("utf-8-sig")), "가상.csv")},
                  follow_redirects=True)
    assert resp.status_code == 200


def test_two_sources_retained_and_employee_information_kept_out_of_inquiry(desk):
    from monthly_inquiry import topics
    from phone_source import evidence
    run, c = desk
    upload(c)
    (key, result), = run.STATE["results"].items()
    first, *others = result.records
    assert first.status == Status.REVIEW and first.employee.birth is None
    assert len(others) == 4 and all(r.status == Status.CONFIRMED for r in others)
    refs = first.identity_conflicts["생년월일"]
    assert {ref.col for ref in refs} == {2, 22}
    assert all(ref.row == 3 for ref in refs)
    assert not any("성명으로 식별" in n for n in first.notes)
    question = next(q for q in first.questions if "직원 식별 정보가" in q)
    assert review.classify(question).form == "none"
    page = c.get("/review/" + first.record_id)
    assert "같은 직원의 식별 정보" in page.text
    assert all(f'생년월일 {ref.short()}</a>' in page.text for ref in refs)
    for data in (topics([first], lambda *args: False),
                 evidence(run.STATE["paths"][key], first, result.tables)):
        assert all(ref.short() in str(data) for ref in refs)
        assert "2004-11-12" not in str(data)
    assert c.get("/statement/" + first.record_id + ".pdf").status_code == 403
    edited = c.post("/review/" + first.record_id + "/act", data=dict(op="set_birth", value="2000-01-01"),
                    follow_redirects=True)
    assert "원본의 생년월일이 서로 달라요" in edited.text
    assert not run.STATE["index"][first.record_id][1].employee.birth
    assert not run.read_log()


@pytest.mark.parametrize("other", ["80.10.03", "19801003", "1980-10-03", "1980년 10월 3일", "", "-"])
def test_same_date_or_blank_preserves_known_birth(desk, other):
    run, c = desk
    upload(c, second=other)
    rec = next(iter(run.STATE["index"].values()))[1]
    assert rec.employee.birth == "1980-10-03" and rec.status == Status.CONFIRMED


def test_do_not_infer_a_person_from_only_dependents(desk):
    run, c = desk
    upload(c, "생년월일(부양가족)", remove_self=True)
    r = next(iter(run.STATE["index"].values()))[1]
    assert not r.employee.birth and r.status == Status.REVIEW
    assert "2004-11-12" not in str(r.notes)
    assert any("참고용 열만" in q for q in r.questions)


@pytest.mark.parametrize("head", ["이름,사번(구),연락처", "이름,생년월일(자녀),휴대전화",
                                  "이름,사번,휴대폰(보호자)", "이름,사번,연락처(비상)", "성명(예금주),사번,연락처"])
def test_reference_fields_do_not_substitute_for_an_employee_roster_column(tmp_path, head):
    path = tmp_path / "번호.csv"
    path.write_text(head + "\n가상인,20010101,010-0000-1234", encoding="utf-8-sig")
    with pytest.raises(ValueError, match="첫 시트"):
        delivery.read_roster(str(path))


def test_roster_uses_current_id_and_phone_only(tmp_path):
    path = tmp_path / "번호.csv"
    path.write_text("사번(구),사번,이름,휴대폰(보호자),연락처\n"
                    "E033,E044,가상인,010-0000-1001,010-0000-1002", encoding="utf-8-sig")
    assert delivery.read_roster(str(path)) == [dict(name="가상인", emp_no="E044", birth="", phone="010-0000-1002")]
