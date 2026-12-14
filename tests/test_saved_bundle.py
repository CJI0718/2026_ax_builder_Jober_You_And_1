"""저장본별 파일 격리와 회사별 내려받기. 테스트 자료만 임시 위치에 저장한다."""
from dataclasses import replace
import io
import json
from pathlib import Path
import re
import sys
from zipfile import ZipFile

import openpyxl
import pytest

from jober_payroll import export, pipeline
from jober_payroll.schema import Status

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))


@pytest.fixture
def sample(monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")
    # PDF 실물 검사는 test_raw15와 브라우저 리허설에서 별도로 한다.
    monkeypatch.setattr(export, "_font", lambda: None)
    res = pipeline.process_file(str(sorted((ROOT / "data/demo").glob("*.csv"))[0]))
    pipeline.finish([res])
    return replace(res, records=res.records[:1])


def test_each_source_has_distinct_book_json_and_statement(sample, tmp_path):
    docs = [replace(sample, file="장부." + ext) for ext in ("csv", "xls", "xlsx")]
    summary = export.save_results(docs, str(tmp_path))
    for ext, count in [("xlsx", "xlsx"), ("json", "json"), ("html", "html_fallback")]:
        assert len(list(tmp_path.rglob("*." + ext))) == summary[count] == 3
    linked = set()
    for file in tmp_path.rglob("*.json"):
        data = json.loads(file.read_text(encoding="utf-8"))
        linked.add(data["source_file"])
        ref = data["records"][0]["statement_file"]
        assert (file.parent / ref).is_file()
        book = openpyxl.load_workbook(file.with_suffix(".xlsx"))
        assert book["요약"]["O2"].value == ref
        assert book["처리정보"]["B2"].value == data["source_file"]
        book.close()
    assert linked == {x.file for x in docs}


def test_safe_export_names_and_literal_text(sample, tmp_path):
    rec = sample.records[0]
    rec.employee.dept = "=12+1"
    rec.notes.append("비고\x0b상세")
    cases = [replace(sample, records=[replace(rec, workplace=wp)], file="원본"*80+f"{i}.csv")
             for i, wp in enumerate(("데모/본점", "데모:본점", "CON", "지점"*90))]
    s = export.save_results(cases, str(tmp_path))
    assert len({f["path"].casefold() for f in s["folders"]}) == 4
    for path in tmp_path.rglob("*.xlsx"):
        assert path.parent.parent.name.upper() != "CON" and len(path.name) < 100
        book = openpyxl.load_workbook(path)
        assert book["요약"]["F2"].value == "=12+1" and book["요약"]["F2"].data_type == "s"
        assert book["확인필요"].cell(book["확인필요"].max_row, 5).value == "비고 상세"
        book.close()


def test_saved_result_download_is_scoped_and_stable_after_edit(sample, tmp_path, monkeypatch):
    import run
    rec = sample.records[0]
    other = replace(rec, record_id="other", workplace="다른 회사")
    other_month = replace(rec, record_id="later", period="2026-08")
    state = {"results": {"upload:one": replace(sample, records=[rec, other, other_month])},
             "index": {}, "paths": {}, "processed_at": "01:00"}
    monkeypatch.setattr(run, "STATE", state)
    monkeypatch.setattr(run, "STORE", run.RV.Store(str(tmp_path / "review")))
    monkeypatch.setattr(run, "OUT", str(tmp_path))
    c = run.app.test_client()

    def save():
        response = c.post("/save", data={"wp": rec.workplace, "period": rec.period})
        assert response.status_code == 303
        page = c.get(response.location)
        assert "다른 회사" not in page.text and "2026-08" not in page.text
        url = re.search(r'href="([^"]+/download)"', page.text)[1]
        response = c.get(url)
        assert response.mimetype == "application/zip"
        assert "no-store" in response.headers["Cache-Control"]
        return url, response.data

    first, contents = save()
    rec.status = Status.REVIEW
    rec.questions = ["수정 후 재검토"]
    second, revised = save()
    assert first != second and c.get(first).data == contents
    for data, count in [(contents, 1), (revised, 0)]:
        with ZipFile(io.BytesIO(data)) as z:
            names = z.namelist()
            assert all(name.startswith(f"{rec.workplace}/{rec.period}/") for name in names)
            assert len(names) == 2 + count and sum(name.endswith(".html") for name in names) == count
            assert z.testzip() is None
            report = json.loads(z.read(next(name for name in names if name.endswith(".json"))))
            item, = report["records"]
            assert bool(item["statement_file"]) == bool(count)
            assert item["workplace"] == rec.workplace and item["period"] == rec.period
    assert c.post("/save", data={"key": "removed"}).status_code == 404
    assert c.post("/save", data={"wp": "없음", "period": "미상"}).status_code == 404
    assert c.get("/saved/unknown/download").status_code == 404
    assert c.get("/saved/unknown").status_code == 404
    # 외부에서 일부만 남긴 ZIP은 완성한 저장본으로 보여 주지 않는다.
    (tmp_path / "결과" / first.split("/")[-2] / "결과.zip").write_bytes(b"partial")
    assert c.get(first).status_code == 404
    assert c.get(second).data == revised


def test_interrupted_save_does_not_mix_or_replace_previous_results(sample, tmp_path, monkeypatch):
    batch = export.save_batch([sample], str(tmp_path))
    previous = tmp_path / "결과" / batch / "결과.zip"
    data = previous.read_bytes()

    def fail(*args):
        raise OSError("저장 공간 부족")

    monkeypatch.setattr(export, "write_xlsx", fail)
    with pytest.raises(OSError):
        export.save_batch([sample], str(tmp_path))
    assert previous.read_bytes() == data
    assert list(previous.parent.parent.iterdir()) == [previous.parent]
