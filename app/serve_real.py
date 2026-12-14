"""실사용 모드 서버 — 실제 메일함·실제 파일로 처음부터 끝까지. 알림톡은 '보낼 화면'까지만 (실제 전송 없음).

    .venv\\Scripts\\python.exe app\\serve_real.py      → http://localhost:5000/m

시연 서버(serve_demo.py)와 다른 점
- 시연 메일함·시연용 번호·'세무사 메일 도착' 같은 시연 조작을 숨긴다 (mobile.real()).
- 받는 방법: 내 메일 연결(Gmail은 'Google로 계속하기', 네이버 등은 IMAP) 또는 파일 직접 올리기·끌어다 놓기.
  회사 전용 주소는 메일 수신 서버가 있어야 해서 이 모드에서는 숨긴다.
- 상태는 outputs/real_app/ 에 남는다 (git 제외). 껐다 켜도 이어진다. 지우려면 메뉴 → 처음부터.
- 메일은 앱이 켜져 있는 동안 30분마다 + 앱을 열 때 확인 (JOBER_MAIL_POLL_MIN 으로 조정). 읽기만 한다.
- Google 로그인은 구글 콘솔에 등록한 돌아올 주소(기본 http://localhost:5000/m/mail/google/callback)와
  포트가 같아야 해서 기본 포트가 5000이다. 브라우저 주소도 127.0.0.1 이 아니라 localhost 로 연다.
- AI 보조(표 배치 해석)는 JOBER_LLM=1 과 OPENAI_API_KEY 가 .env 에 있을 때만 켜진다. 없으면 규칙 엔진만.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
os.chdir(ROOT)
sys.path[:0] = [HERE, os.path.join(ROOT, "src")]
os.environ["JOBER_REAL"] = "1"
os.environ["JOBER_DEMO_DIR"] = os.path.join("outputs", "real_app", "_no_demo")   # 시연 메일함 없음
sys.argv = ["run.py"]

import run  # noqa: E402
from jober_payroll import review as RV  # noqa: E402

state = os.environ.get("JOBER_REAL_DIR") or os.path.join(ROOT, "outputs", "real_app")
os.makedirs(state, exist_ok=True)
run.OUT, run.UPLOADS = state, os.path.join(state, "uploads")
run.SEND_LOG, run.REVIEW_DIR = os.path.join(state, "send_log.jsonl"), os.path.join(state, "review")
run.STORE = RV.Store(run.REVIEW_DIR)
import mobile  # noqa: E402,F401

from flask import redirect, request  # noqa: E402


@run.app.before_request
def _to_app():
    if request.path == "/" and not request.args:
        return redirect("/m")


if __name__ == "__main__":
    from jober_payroll.llm.config import _env
    PORT = int(os.environ.get("PORT", "5000"))
    ai = "켜짐" if _env("JOBER_LLM", "") == "1" and _env("OPENAI_API_KEY", "") else "꺼짐 (규칙 엔진만)"
    print(f"실사용 모드: http://localhost:{PORT}/m  (상태 폴더 {state} · AI 보조 {ai} · 알림톡 실제 전송 없음)", flush=True)
    run.app.run(host="127.0.0.1", port=PORT)
