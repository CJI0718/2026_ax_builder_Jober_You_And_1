"""발표 PC의 글꼴·회사 로고에 따른 인쇄 경로."""
from io import BytesIO
from pathlib import Path
import sys
from urllib.parse import quote

from PIL import Image
import pymupdf
import pytest

from jober_payroll import export, pipeline
from jober_payroll.schema import Status
from jober_payroll.verify import won

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))


@pytest.fixture()
def example(monkeypatch, tmp_path):
    import run
    monkeypatch.setattr(export, "_FONT_DIRS", [])
    monkeypatch.setenv("JOBER_LLM", "0")
    res = pipeline.process_file(str(sorted((ROOT / "data/demo").glob("*.csv"))[0]))
    pipeline.finish([res])
    rec = res.records[0]
    assert rec.status == Status.CONFIRMED
    state = {"results": {"upload:one": res}, "index": {rec.record_id: ("upload:one", rec)},
             "paths": {}, "processed_at": "01:00"}
    monkeypatch.setattr(run, "STATE", state)
    monkeypatch.setattr(run, "STORE", run.RV.Store(str(tmp_path / "review")))
    monkeypatch.setattr(run, "OUT", str(tmp_path))
    return rec, run.app.test_client()


def test_without_installed_font_real_pdf_and_good_logo_preserved(example):
    rec, c = example
    path = "/settings/" + quote(rec.workplace)
    logo = BytesIO()
    Image.new("RGB", (2600, 24), "#358721").save(logo, format="JPEG")
    logo.seek(0)
    assert c.post(path, data={"logo": (logo, "가로.jpg"), "footer": "고맙습니다"}).status_code == 302
    # 깨진 로고로 덮어쓰지 않는다.
    bad = c.post(path, data={"logo": (BytesIO(b"wrong format"), "bad.png")})
    assert bad.status_code == 400 and "기존 설정은 유지" in bad.text
    pdf = c.get(f"/statement/{rec.record_id}.pdf")
    assert pdf.mimetype == "application/pdf"
    with pymupdf.open(stream=pdf.data, filetype="pdf") as doc:
        assert len(doc) == 1 and doc[0].get_images()
        text = "".join(doc[0].get_text().split())
        for expected in ("임금명세서", rec.employee.name, won(rec.gross.value), won(rec.deduction_total.value),
                         won(rec.net.value), "고맙습니다"):
            assert expected in text
        assert all(block[2] <= doc[0].rect.width for block in doc[0].get_text("blocks"))


def test_no_font_browser_print_guide_and_standalone_zip_item(example, tmp_path, monkeypatch):
    rec, c = example
    monkeypatch.setattr(export, "_font", lambda: None)
    url = f"/statement/{rec.record_id}.pdf"
    page = c.get(url, follow_redirects=True)
    assert page.status_code == 200 and page.mimetype == "text/html"
    assert "인쇄 창 열기" in page.text and rec.employee.name in page.text
    logo = tmp_path / "로고.png"
    Image.new("RGB", (90, 20), "#abcd12").save(logo)
    assert not export.write_statement_pdf(rec, str(tmp_path / "test.pdf"), {"footer": "<여름>"}, logo)
    page = (tmp_path / "test.html").read_text(encoding="utf-8")
    assert "@media print" in page and "data:image/png;base64," in page
    assert "로고.png" not in page and "&lt;여름&gt;" in page
    assert rec.employee.name in page and won(rec.net.value) in page
    rec.status = Status.REVIEW
    assert c.get(url).status_code == 403


def test_stop_unplaceable_pdf_row_and_keep_full_text(example, tmp_path, monkeypatch):
    rec, _ = example
    attempts = []

    class StuckStory:
        def __init__(self, **kwargs):
            pass

        def place(self, rect):
            attempts.append(rect)
            return True, rect

        def draw(self, dev):
            pass

    monkeypatch.setattr(pymupdf, "Story", StuckStory)
    dest = tmp_path / "many.pdf"
    assert not export.write_statement_pdf(rec, dest)
    assert len(attempts) == 10 and not dest.exists()
    assert won(rec.net.value) in dest.with_suffix(".html").read_text(encoding="utf-8")
