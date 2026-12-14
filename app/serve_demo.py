"""최종 시연 서버 — 빈 상태에서 시작, 시연 메일함 = data/demo2027 (2027년 1~6월, 일부러 틀린 달 포함).

    .venv\\Scripts\\python.exe app\\serve_demo.py      → http://127.0.0.1:5080/m

세무사 전화번호 등 개인 설정은 저장소 .env(git 제외)의 JOBER_DEMO_OFFICE_PHONE 에서 읽는다.
알림톡은 모의 (실제로 보내지 않음). 켤 때마다 상태가 처음으로 돌아간다.
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
os.chdir(ROOT)
sys.path[:0] = [HERE, os.path.join(ROOT, "src")]
os.environ.setdefault("JOBER_DEMO_DIR", os.path.join("data", "demo2027"))
os.environ["JOBER_MAIL_POLL_MIN"] = "0"
sys.argv = ["run.py"]

import run  # noqa: E402
from jober_payroll import review as RV  # noqa: E402

tmp = tempfile.mkdtemp(prefix="jober_demo_")
run.OUT, run.UPLOADS = tmp, os.path.join(tmp, "uploads")
run.SEND_LOG, run.REVIEW_DIR = os.path.join(tmp, "send_log.jsonl"), os.path.join(tmp, "review")
run.STORE = RV.Store(run.REVIEW_DIR)
import mobile  # noqa: E402,F401

from flask import redirect, request  # noqa: E402


@run.app.before_request
def _to_app():
    """시연: 첫 화면은 사장님 앱(/m). 노트북에서도 같은 화면이 넓게 보인다. 예전 PC(대리인) 화면은 /?pick=1."""
    if request.path == "/" and not request.args:
        return redirect("/m")


PORT = int(os.environ.get("PORT", "5080"))
print(f"최종 시연 서버: http://127.0.0.1:{PORT}/m  (상태 폴더 {tmp})", flush=True)
run.app.run(host="127.0.0.1", port=PORT)
