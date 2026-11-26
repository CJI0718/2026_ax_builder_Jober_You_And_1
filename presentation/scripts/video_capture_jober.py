"""PT 데모 영상 캡처 — 자버 톤 앱 버전 (video_capture.py · video_capture_office.py와 같은 장면).

- 지금 저장소의 앱을 같은 프로세스에서 임시 폴더 저장으로 띄운다 (outputs/ 안 건드림, 포트 5058).
- PC에 있는 Edge를 Playwright로 써서 장면마다 1280 × 높이 화면을 찍는다 → shots_jober/
- 다음: video_render_jober.py

사용: python presentation/scripts/video_capture_jober.py
"""
import glob, io, os, re, shutil, sys, tempfile, threading, urllib.parse

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
SHOTS = os.path.join(HERE, "shots_jober")
os.makedirs(SHOTS, exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src")); sys.path.insert(0, os.path.join(REPO, "app"))
sys.argv = ["run.py"]                      # 시험 급여대장 미리 불러오기 없이 빈 상태로
import run as R

TMP = tempfile.mkdtemp()
R.OUT, R.UPLOADS = TMP, os.path.join(TMP, "uploads")
R.SEND_LOG, R.REVIEW_DIR = os.path.join(TMP, "send_log.jsonl"), os.path.join(TMP, "review")
R.STORE = R.RV.Store(R.REVIEW_DIR)
R.STATE["processed_at"] = None

from werkzeug.serving import make_server
SRV = make_server("127.0.0.1", 5058, R.app, threaded=True)
threading.Thread(target=SRV.serve_forever, daemon=True).start()
B = "http://127.0.0.1:5058"
C = R.app.test_client()                    # 업로드·조치는 같은 프로세스 앱에 바로
WP = urllib.parse.quote("데모카페")

from playwright.sync_api import sync_playwright


def upload(paths):
    data = {"file": [(open(p, "rb"), os.path.basename(p)) for p in paths]}
    C.post("/upload", data=data, content_type="multipart/form-data")


def rids(period):
    h = C.get(f"/c/{WP}/{period}/check").get_data(as_text=True)
    out = {}
    for tr in h.split("<tr")[1:]:
        m = re.search(r"/review/([0-9a-f]+)", tr); n = re.search(r"<b>([^<]+)</b>", tr)
        if m and n:
            out[n.group(1)] = m.group(1)
    return out


def act(r, data):
    resp = C.post(f"/review/{r}/act", data=data)
    loc = resp.headers.get("Location", "")
    return loc.replace("http://localhost", "") if loc else f"/review/{r}"


def main():
    with sync_playwright() as p:
        br = p.chromium.launch(channel="msedge", headless=True)
        ctx = br.new_context(viewport={"width": 1280, "height": 900}, device_scale_factor=1, locale="ko-KR")
        page = ctx.new_page()

        def shot(path, name, h=1000):
            page.set_viewport_size({"width": 1280, "height": h})
            page.goto(B + path)
            page.wait_for_load_state("networkidle")
            page.evaluate("document.fonts.ready")
            page.wait_for_timeout(250)
            page.screenshot(path=os.path.join(SHOTS, name + ".png"))
            print("shot", name)

        demo = sorted(glob.glob(os.path.join(REPO, "data", "demo", "*.csv")))
        shot("/", "00_empty", 760)
        upload(demo)
        shot("/?pick=1", "01_picker", 760)
        shot(f"/c/{WP}/2026-08/", "02_home_aug", 1300)
        shot(f"/c/{WP}/2026-07/check", "03_jul_check", 900)
        shot(f"/c/{WP}/2026-08/check", "04_aug_check", 900)
        r8 = rids("2026-08")["하현빈"]
        shot(f"/review/{r8}", "05_aug_review", 2600)
        loc = act(r8, {"op": "set_item_std", "item": "지급:시간외수당", "std": "연장근로수당", "rule": "on", "reason": "근로계약서"})
        shot(loc, "06_aug_after", 900)
        shot(f"/c/{WP}/2026-09/check", "07_sep_check", 900)
        shot(f"/c/{WP}/2026-11/check", "08_nov_check", 1000)
        r12 = rids("2026-12")["하현빈"]
        shot(f"/review/{r12}", "09_dec_review", 3400)
        act(r12, {"op": "set_item_std", "item": "지급:월정급", "std": "기본급", "rule": "on", "reason": "근로계약서"})
        act(r12, {"op": "set_item_std", "item": "지급:중식대", "std": "식대", "rule": "on", "reason": "근로계약서"})
        shot(f"/c/{WP}/2026-12/check", "10_dec_after", 900)
        shot(f"/statement/{r8}", "11_statement", 1500)
        shot(f"/statement/{r8}?view=review", "11b_statement_review", 2400)
        aug = rids("2026-08")
        C.post("/send", data={"rid": list(aug.values()), "channel": "카카오 알림톡"})
        shot(f"/c/{WP}/2026-08/send", "12_send", 1500)
        shot(f"/c/{WP}/2026-08/", "13_home_done", 1300)
        shot("/rules", "14_rules", 1100)
        shot("/log", "15_log", 1100)
        # 사무소 역할·작성처 감지·요청문 받는 곳 — 말랑솔분식 (시험 급여대장 15개 추가)
        upload(sorted(glob.glob(os.path.join(REPO, "data", "raw", "*"))))
        c = "/c/" + urllib.parse.quote("말랑솔분식") + "/2026-11/"
        shot(c + "files", "30_files_origin", 1100)
        C.post(c + "offices", data={"op": "add", "name": "세무법인 새온결", "kind": "세무사",
                                     "roles": ["급여 계산", "원천세 신고", "4대보험 신고", "기장·세무"], "contact": "",
                                     "source": "급여대장 작성처"})
        shot(c + "settings", "32_settings_office", 2600)
        st = C.get(c + "settings").get_data(as_text=True)
        inq = re.findall(r'href="(/inquiry/[^"]+)"', st)
        shot(c + "check", "33_prime", 400)
        shot(inq[0] if inq else c, "34_inquiry_to", 1700)
        ctx.close(); br.close()
    print("done", SHOTS)


try:
    main()
finally:
    SRV.shutdown()
    shutil.rmtree(TMP, ignore_errors=True)
