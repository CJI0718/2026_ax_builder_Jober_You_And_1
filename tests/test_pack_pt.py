"""발표 묶음에 로컬 업로드, 인증 정보와 전체 AI 실행 기록을 넣지 않는다."""
import pytest

from scripts import pack_pt


@pytest.mark.parametrize("path", [
    "outputs/send_log.jsonl", "outputs/uploads/private.xlsx", "data/llm_cases/다른.pdf",
    "data/test_ledgers_20261214/정답지/답.xlsx", "data/raw/.임시.xlsx", "loop/llm/runs/some.json",
    "app/.env", ".env", "app/cache/file.csv", "src/jober_payroll/__pycache__/file.pyc",
    "app/serve_real.py", "app/serve_demo.py",
])
def test_files_not_in_demo(path):
    assert not pack_pt.include(path)


@pytest.mark.parametrize("path", [
    "app/file_scope.py", "app/templates/mobile_month.html", "src/jober_payroll/templates/statement_pdf.html",
    "src/jober_payroll/ocr_win.ps1", "app/static/fonts/Pretendard-LICENSE.txt", "data/demo/예제.csv",
    "PT.cmd", "scripts/pt_lab.py", "app/static/desk.css", pack_pt.GUIDE, pack_pt.TEAM + "08_예제.xlsx",
    "PT-2027.cmd", "scripts/check_season.py", "docs/27_최종시연_대본.md", "data/demo2027/예제.csv",
])
def test_required_assets(path):
    assert pack_pt.include(path)


def test_quick_start_references_packaged_files():
    text = pack_pt.start_here("abc123")
    assert pack_pt.BACKUP in text and pack_pt.GUIDE in text
    assert r".venv\Scripts\python.exe" in text and r".\PT.cmd --check" in text
    assert pack_pt.SEASON in text and r".\PT-2027.cmd --check" in text
    assert "/tree/abc123" in text
