"""직원별 원본 미리보기. 합성 자료만 사용하며 비교용 이전 판에도 이웃 직원 행을 담지 않는다."""
from pathlib import Path
import random
import sys

import pytest

from test_delivery import company
from test_team_ledgers import DIR, path
from jober_payroll import pipeline

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from bench_phone_rows import examples, verify


def test_diagonal_and_multiline_office_cases(company, tmp_path):
    run, mobile, c, _ = company
    rng = random.Random(954)
    for i in (0, 1, 2):
        for family, src, data in examples(tmp_path, rng, i):
            s = verify(run, mobile, src, data)
            assert s["target"] == s["read"] == s["own"] == s["marked"] == s["payroll"], (family, s)
            assert not (s["neighbor"] or s["birth"] or s["missing"])


def test_employee_opened_from_month_only_shows_that_person(company):
    run, mobile, c, rows = company
    rec = rows[1]
    address = f"/m/row/{rec.record_id}?back=month&revision={run._review_revision(rec)}"
    assert address.replace("&", "&amp;") in c.get("/m/month/2026-07").text
    text = c.get(address).text
    assert rec.employee.name in text and "실지급액" in text and "/m/month/2026-07" in text
    assert all(r.employee.name not in text for r in rows if r != rec)
    assert rec.employee.birth not in text
    rec.net.value += 1
    assert c.get(address).status_code == 409
    m = mobile.M()
    m.profile["company"] = "다른 회사"
    m.save()
    assert c.get(address).status_code == 404
    assert c.get(f"/m/annual/{rec.record_id}").status_code == 404


def test_unexpected_file_change_and_other_rows_never_render(company):
    run, mobile, c, rows = company
    rec = rows[0]
    key = run.STATE["index"][rec.record_id][0]
    saved = mobile.snapshot(rec.workplace, rec.period, key)
    mine = next(x for x in saved.values() if x["name"] == rec.employee.name)
    assert "entries" in mine["slice"] and "rows" not in mine["slice"]
    assert not any(r.employee.name in str(mine["slice"]) for r in rows[1:])
    Path(run.STATE["paths"][key]).write_bytes(b"unexpected change")
    assert mobile.row_slice(rec, key) is None
    assert "원본 위치를 확인할 수 없어요" in c.get(f"/m/row/{rec.record_id}").text


@pytest.mark.skipif(not Path(DIR).is_dir(), reason="팀원 시험 파일 없음")
@pytest.mark.parametrize("code", ["02", "07", "08"])
def test_employee_source_multiline_and_pdf(code):
    from phone_source import evidence
    src = path(code)
    result = pipeline.process_file(src)
    pipeline.finish([result])
    for rec in result.records:
        sl = evidence(src, rec, result.tables, [rec.net.source])
        assert sl and sl["marked"] == 1
        assert sl["entries"][0]["value"] == rec.employee.name
        assert not any(r.employee.name in str(sl["entries"]) for r in result.records if r.employee.name != rec.employee.name)
        if code == "07":
            assert all("쪽" in e["address"] and "열" in e["address"] for e in sl["entries"])
            assert rec.employee.emp_no not in str(sl["entries"])
        elif rec.employee.name == "김종국":
            assert any(e["address"] == "D55" and "190,000×14일" in e["value"] for e in sl["entries"])
