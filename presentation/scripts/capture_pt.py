"""2차 발표 캡처본 — 실제 앱(/m, /e)을 눌러 가며 원본 해상도(390×844, 3배)로 찍는다.

영상 대신 슬라이드에 넣을 화면. 찍을 때 '봐야 할 곳' 상자 위치도 같이 저장한다 (슬라이드에서 색 테두리로 그림).
앱은 임시 폴더 저장으로 같은 프로세스에서 띄운다 (사용자 outputs/ 안 건드림). 데이터는 데모카페 가상 데이터 + 9월 수정본(가상).

사용: .venv/Scripts/python.exe presentation/scripts/capture_pt.py   → presentation/2026-12-03_2차발표/캡처/*.png, boxes.json
"""
import io, json, os, shutil, sys, tempfile, threading

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
OUT = os.path.join(REPO, "presentation", "2026-12-03_2차발표", "캡처")
os.makedirs(OUT, exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src")); sys.path.insert(0, os.path.join(REPO, "app"))
sys.argv = ["run.py"]
import run as R

TMP = tempfile.mkdtemp(prefix="jober_cap_")
R.OUT, R.UPLOADS = TMP, os.path.join(TMP, "uploads")
R.SEND_LOG, R.REVIEW_DIR = os.path.join(TMP, "send_log.jsonl"), os.path.join(TMP, "review")
R.STORE = R.RV.Store(R.REVIEW_DIR)
R.STATE["processed_at"] = None
import mobile as MB

DEMO = os.path.join(REPO, "data", "demo")


def revised_sep():
    s = open(os.path.join(DEMO, "데모카페_급여대장_2026-09_시간외수당_다음달.csv"), encoding="utf-8-sig").read()
    for a, b in [('0,"100,000","2,088,800","94,430","71,460","9,380","17,890","23,930","2,390","219,480","1,869,320"',
                  '0,"150,000","2,138,800","94,430","71,460","9,380","17,890","23,930","2,390","219,480","1,919,320"'),
                 ('"400,000","8,753,052",,,,,,,"885,020","7,868,032"', '"450,000","8,803,052",,,,,,,"885,020","7,918,032"')]:
        assert a in s
        s = s.replace(a, b)
    p = os.path.join(TMP, "데모카페_급여대장_2026-09b_수정본.csv")
    open(p, "w", encoding="utf-8-sig").write(s)
    return p


FILES = [os.path.join(DEMO, f) for f in ("데모카페_급여대장_2026-07_처음보는헤더.csv", "데모카페_급여대장_2026-08_시간외수당.csv",
                                         "데모카페_급여대장_2026-09_시간외수당_다음달.csv")] + [revised_sep(),
         os.path.join(DEMO, "데모카페_급여대장_2026-10_연차수당.csv")]
MB.demo_files = lambda: FILES

from werkzeug.serving import make_server
SRV = make_server("127.0.0.1", 5073, R.app, threaded=True)
threading.Thread(target=SRV.serve_forever, daemon=True).start()
B = "http://127.0.0.1:5073"
C = R.app.test_client()
from playwright.sync_api import sync_playwright

CSS = ".edemo,.edone a.chip.dark,.mmenu-demo{display:none!important}.mapp{height:844px!important;min-height:844px!important}"
BOXES = {}
TEXTS = {}


def press(lab):
    for m in reversed(MB.M().data["messages"]):
        if m["used"]:
            continue
        for ch in m["chips"]:
            if lab in ch["label"]:
                C.post("/m/act", data={"action": ch["action"], "args": json.dumps(ch["args"]), "label": ch["label"], "mid": m["id"]})
                return True
    return False


def quiet():
    st = MB.M(); st.data["flash"] = None; st.save()


class Phone:
    def __init__(self, br):
        self.ctx = br.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=3, locale="ko-KR")
        self.ctx.add_init_script("document.addEventListener('DOMContentLoaded',()=>{const s=document.createElement('style');"
                                 "s.textContent=%r;document.head.appendChild(s)})" % CSS)
        self.p = self.ctx.new_page()

    def go(self, path):
        self.p.goto(B + path); self.p.wait_for_load_state("networkidle"); self.p.wait_for_timeout(300)

    def click(self, loc):
        loc.last.click(); self.p.wait_for_load_state("networkidle"); self.p.wait_for_timeout(300)

    def btn(self, text):
        return self.p.locator("button:not([disabled]), a", has_text=text)

    def shot(self, name, boxes, scroll_to=None):
        """scroll_to 요소를 가운데로 옮기고 찍는다. boxes: {이름: 로케이터 또는 [로케이터…](합친 상자)} → 화면 css px 상자 저장."""
        if scroll_to is not None:
            scroll_to.first.evaluate("e => e.scrollIntoView({block: 'center'})")
        self.p.wait_for_timeout(350)
        out = {}
        for k, locs in boxes.items():
            locs = locs if isinstance(locs, list) else [locs]
            bs = [l.last.bounding_box() for l in locs]
            out[k] = [round(min(b["x"] for b in bs)), round(min(b["y"] for b in bs)),
                      round(max(b["x"] + b["width"] for b in bs)), round(max(b["y"] + b["height"] for b in bs))]
        self.p.screenshot(path=os.path.join(OUT, name + ".png"))
        BOXES[name] = out
        print("shot", name, out)


def scene1_2(br):
    m = Phone(br)
    m.go("/m")
    m.click(m.btn("네, 시작할게요"))
    m.click(m.btn("네이버 메일"))
    m.p.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    m.shot("1_초기설정", {"q": m.p.locator(".mbubble"), "chips": m.p.locator(".mchips")})
    m.click(m.btn("맞아요")); m.click(m.btn("시연용 번호로 채우기")); m.click(m.btn("좋아요"))
    quiet()
    m.go("/m")
    m.shot("2_평소화면", {"hero": m.p.locator("section.mhero"), "bar": m.p.locator("form.minput")})
    # 오른쪽 위 메뉴 → '대화 기록'(채팅으로 보기)
    m.p.locator('summary[aria-label="메뉴"]').click(); m.p.wait_for_timeout(400)
    m.shot("2c_메뉴", {"btn": m.p.locator('summary[aria-label="메뉴"]'),
                      "item": m.p.locator("a.mmenu-item", has_text="대화 기록")})
    m.click(m.p.locator("a.mmenu-item", has_text="대화 기록"))
    m.p.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    m.shot("2d_대화기록", {"head": m.p.locator("header.mhead"), "chat": m.p.locator("main.mchat")})


def offcamera_jul_sep():
    C.post("/m/confirm/2026-07", data={"do": "now"})
    C.post("/m/act", data={"action": "next_mail", "args": "{}"}); press("다음 달부터 자동")
    C.post("/m/confirm/2026-08", data={"do": "now"})
    C.post("/m/act", data={"action": "next_mail", "args": "{}"})
    C.post("/m/confirm/2026-09", data={"do": "now"})
    quiet()


def scene3(br):
    st = MB.M().data
    tok = next(t for t, a in st["alimtalk"].items() if a["period"] == "2026-09" and a["name"] == "윤동우")
    emp, mgr = Phone(br), Phone(br)
    emp.go(f"/e/{tok}?v=dispute")
    emp.p.locator("label.etype", has_text="지급 금액").click()
    emp.p.locator("textarea[name=text]").fill("식대가 덜 들어온 것 같아요")
    emp.shot("3a_직원_이의제기", {"ask": [emp.p.locator("label.etype", has_text="지급 금액"), emp.p.locator("textarea[name=text]")]})
    emp.p.locator("button", has_text="이의제기 보내기").click(); emp.p.wait_for_load_state("networkidle")
    mgr.go("/m")
    mgr.shot("3b_담당자_이의제기카드", {"card": mgr.p.locator("section.mtodo.dispute")})
    mgr.click(mgr.p.locator("a", has_text="세무사에게 메일 쓰기"))
    mgr.click(mgr.p.locator("button", has_text="보냈어요"))
    C.post("/m/act", data={"action": "next_mail", "args": "{}"}); quiet()
    mgr.go("/m")
    mgr.shot("3d_수정본카드", {"hero": mgr.p.locator("section.mhero"), "card": mgr.p.locator("section.mtodo", has_text="수정본")})
    mgr.go("/m/diff/2026-09")
    sec = mgr.p.locator("section.mtodo.alert").first
    mgr.shot("3e_수정본비교", {"dispute": sec, "row": mgr.p.locator(".mrowtbl").first}, scroll_to=None)
    # 슬라이드의 '지우고 바뀌는' 숫자는 앱 화면 글자를 그대로 가져온다 (앱이 원본 셀에서 읽은 값)
    TEXTS["3e"] = {"who": sec.locator(".mtodo-t").inner_text().strip(), "old": sec.locator("s").inner_text().strip(),
                   "new": sec.locator("b").inner_text().strip(),
                   "src": sec.locator(".small").inner_text().strip() if sec.locator(".small").count() else ""}
    print("text", TEXTS["3e"])
    press("확인했어요")
    mgr.go("/m/confirm/2026-09")
    mgr.click(mgr.p.locator("button", has_text="정정본 보내기"))
    quiet()


def scene4(br):
    C.post("/m/act", data={"action": "next_mail", "args": "{}"}); quiet()
    m = Phone(br)
    m.go("/m")
    q = m.p.locator("section.mtodo", has_text="어떤 돈인가요")
    m.shot("4_평소와다른파일", {"q": q.locator(".mtodo-b"), "chips": q.locator(".mchips"), "why": q.locator(".mwhyq")}, scroll_to=q)


TAP_JS = """(el) => { const r = el.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
 const d = document.createElement('div');
 d.style.cssText = `position:fixed;left:${x-24}px;top:${y-24}px;width:48px;height:48px;border-radius:50%;
 background:rgba(79,110,247,.35);border:3px solid #4f6ef7;z-index:99999;pointer-events:none;transition:all .5s ease-out`;
 document.body.appendChild(d); requestAnimationFrame(() => { d.style.transform = 'scale(1.8)'; d.style.opacity = '0'; });
 setTimeout(() => d.remove(), 650); }"""


def record_past(br):
    """평소 화면: 지난 달 카드를 눌러 그 달을 크게 보고 돌아오는 짧은 영상 (적당한 속도)."""
    import imageio_ffmpeg, subprocess
    vd = os.path.join(TMP, "vid_past")
    ctx = br.new_context(viewport={"width": 780, "height": 1688}, device_scale_factor=1, locale="ko-KR",
                         record_video_dir=vd, record_video_size={"width": 780, "height": 1688})
    ctx.add_init_script("document.addEventListener('DOMContentLoaded',()=>{const s=document.createElement('style');"
                        "s.textContent=%r;document.head.appendChild(s)})" % ("html{zoom:2}" + CSS))
    p = ctx.new_page()

    def tap(loc, ms):
        loc = loc.first
        loc.evaluate("e => e.scrollIntoView({block: 'center', behavior: 'smooth'})"); p.wait_for_timeout(700)
        loc.evaluate(TAP_JS); p.wait_for_timeout(450)
        loc.click(); p.wait_for_load_state("networkidle"); p.wait_for_timeout(ms)

    p.goto(B + "/m"); p.wait_for_load_state("networkidle"); p.wait_for_timeout(1500)
    tap(p.locator("a.mpast-b", has_text="9월"), 2600)
    p.evaluate("window.scrollTo({top: 0, behavior: 'smooth'})"); p.wait_for_timeout(1400)
    tap(p.locator("a.mpast-b", has_text="8월"), 2600)
    p.evaluate("window.scrollTo({top: 0, behavior: 'smooth'})"); p.wait_for_timeout(1400)
    tap(p.locator("a.mpast-b", has_text="10월"), 2400)
    p.evaluate("window.scrollTo({top: 0, behavior: 'smooth'})"); p.wait_for_timeout(1500)
    v = p.video.path(); ctx.close()
    out = os.path.join(OUT, "2b_지난달카드.mp4")
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-ss", "1.0", "-i", v, "-an",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20", "-r", "30", "-movflags", "+faststart", out], check=True)
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-ss", "1.5", "-i", out, "-frames:v", "1",
                    os.path.join(OUT, "2b_지난달카드_poster.png")], check=True)
    print("video", out)


try:
    with sync_playwright() as pw:
        br = pw.chromium.launch(channel="msedge", headless=True)
        scene1_2(br)
        offcamera_jul_sep()
        scene3(br)
        scene4(br)
        record_past(br)
        br.close()
    BOXES["_texts"] = TEXTS
    json.dump(BOXES, open(os.path.join(OUT, "boxes.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
finally:
    SRV.shutdown()
    shutil.rmtree(TMP, ignore_errors=True)
