"""가상 파일로 업무 시작 → 검토, 다중 거래처와 세션 이동 확인."""
import io
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
DEMO = sorted((ROOT / "data" / "demo").glob("*.csv"))


@pytest.fixture
def desk(tmp_path, monkeypatch):
    import run
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setattr(run, "OUT", str(tmp_path))
    monkeypatch.setattr(run, "UPLOADS", str(tmp_path / "uploads"))
    monkeypatch.setattr(run, "SEND_LOG", str(tmp_path / "log.jsonl"))
    monkeypatch.setattr(run, "REVIEW_DIR", str(tmp_path / "review"))
    monkeypatch.setattr(run, "STORE", run.RV.Store(run.REVIEW_DIR))
    monkeypatch.setattr(run, "PRELOAD_SAMPLES", False)
    monkeypatch.setattr(run, "STATE", {"results": {}, "index": {}, "processed_at": None, "paths": {}})
    return run, run.app.test_client()


def upload(c, *paths, **options):
    return c.post("/upload", data={"file": [(io.BytesIO(p.read_bytes()), p.name) for p in paths],
                                   **options}, follow_redirects=True)


def test_demo_and_scoped_review_do_not_get_stuck_on_previous_month(desk):
    run, c = desk
    assert "8월 · 수당 확인" in c.get("/").text
    assert c.post("/demo", data={"month": "08"}, follow_redirects=True).status_code == 200
    for _ in range(2):
        home = c.post("/demo", data={"month": "07"}, follow_redirects=True)
        assert "5명에게 명세서를 보낼 수 있어요" in home.text
    assert len(run.STATE["results"]) == 2
    assert "거래처 급여 현황" in c.get("/admin").text
    assert c.get("/next-review?scope=all").location.startswith("/review/")
    assert "시간외수당" in c.get("/next-review?scope=all", follow_redirects=True).text
    assert c.post("/demo", data={"month": ".."}).status_code == 400


def test_agency_groups_workplaces_not_files_and_keeps_exceptions(desk):
    run, c = desk
    page = upload(c, DEMO[0], DEMO[1], DEMO[-1], next="admin")
    assert page.status_code == 200
    assert page.text.count('class="client-row"') == 3
    assert page.text.count('data-status="check"') == 1
    assert page.text.count('data-status="office"') == 1
    assert page.text.count('data-status="ready"') == 1
    assert "사업장 1곳" in page.text
    home = c.get("/c/데모카페/2026-12/").text
    assert home.count('class="topic-row"') < 5
    assert "해당 직원 보기" in home and "5명의 급여" in home
    check = c.get("/c/데모카페/2026-12/check?topic=0")
    assert check.status_code == 200 and "확인 사유" in check.text
    assert c.get("/c/데모카페/2026-12/check?topic=old").status_code == 200
    assert "거래처 급여 현황" in c.get("/admin").text


def test_demo_keeps_user_upload_of_same_name(desk):
    run, c = desk
    path = Path(run.UPLOADS) / DEMO[0].name
    path.parent.mkdir()
    path.write_bytes(b"original")
    result = c.post("/demo", data={"month": "07"}, follow_redirects=True)
    assert "같은 이름의 다른 파일" in result.text and path.read_bytes() == b"original"
