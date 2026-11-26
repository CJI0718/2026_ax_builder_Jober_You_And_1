"""팀원 브랜치(feat/offices) 워크트리 앱을 임시 폴더 저장으로 띄움 (사용자 outputs/ 안 건드림)."""
import os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(os.path.dirname(HERE), "wt_offices")
sys.path.insert(0, os.path.join(REPO, "src")); sys.path.insert(0, os.path.join(REPO, "app"))
sys.argv = ["run.py"]
import run as R
OUT = os.path.join(HERE, "server_out")
os.makedirs(OUT, exist_ok=True)
R.OUT = OUT
R.UPLOADS = os.path.join(OUT, "uploads"); R.SEND_LOG = os.path.join(OUT, "send_log.jsonl")
R.REVIEW_DIR = os.path.join(OUT, "review"); R.STORE = R.RV.Store(R.REVIEW_DIR)
R.STATE["processed_at"] = None
print("app from", R.__file__, flush=True)
R.app.run(host="127.0.0.1", port=5057, debug=False)
