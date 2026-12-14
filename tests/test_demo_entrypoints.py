"""팀 실행기는 첫 import부터 전용 폴더만 사용하고 브라우저 연결 없이 검사할 수 있어야 한다."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("mode", ["demo", "real"])
def test_standalone_paths_and_modes(mode, tmp_path):
    root = Path(__file__).resolve().parents[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith("JOBER_")}
    env.update(JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0",
               JOBER_OUTPUT_DIR=str(tmp_path / "existing"), JOBER_REAL_DIR=str(tmp_path / "real"),
               JOBER_DEMO_OFFICE_PHONE="010-0000-9999", JOBER_DEMO_DIR="data/demo2027",
               TMP=str(tmp_path), TEMP=str(tmp_path), TMPDIR=str(tmp_path))
    code = """
import runpy, sys
from pathlib import Path
from unittest.mock import patch
target, tmp = sys.argv[1:]
with patch("flask.Flask.run", side_effect=AssertionError("unexpected server")):
    run = runpy.run_path(f"app/serve_{target}.py")["run"]
out = Path(run.OUT)
assert out.parent.resolve() == Path(tmp).resolve()
assert Path(run.STORE.root) == out / "review" and Path(run.UPLOADS) == out / "uploads"
assert Path(run.SEND_LOG) == out / "send_log.jsonl"
assert (out.name == "real") == (target == "real")
assert run._mobile.real() == (target == "real")
assert len(run._mobile.demo_files()) == (0 if target == "real" else 9)
c = run.app.test_client()
assert c.get("/").location == "/m"
home = c.get("/m")
assert home.status_code == 200
assert ("데모카페로 바로 체험하기" in home.text) == (target == "demo")
assert not run.read_log()
"""
    subprocess.run([sys.executable, "-X", "utf8", "-c", code, mode, str(tmp_path)],
                   cwd=root, env=env, check=True, timeout=45)
    assert not (tmp_path / "existing").exists()
