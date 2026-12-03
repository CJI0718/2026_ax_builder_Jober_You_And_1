"""2차 발표(2026-12-03)용 모바일 시연 영상 4편 — 자막 없이, 화면만으로 '지금 뭘 하는지' 보이게.

PPT 슬라이드 안에 넣어 발표자가 말로 설명한다. 그래서 영상에는 문장 자막을 넣지 않고:
- 누르는 곳에 손가락 원(물결)
- 지금 볼 곳만 밝게 (나머지 살짝 어둡게)
- 중요한 순간 확대 (메일 초안 금액, 수정본 비교)
- 폰 위 꼬리표 두세 단어 ('담당자 폰' / '직원 폰')
- 각 영상은 그 장면의 결론 화면에서 끝남 (PPT는 끝난 영상의 마지막 장면에서 멈춤)

1 초기 설정 · 2 평소 화면 · 3 이의제기 → 세무사 메일 → 수정본 비교 → 정정본 (직원 폰 + 담당자 폰 나란히) · 4 평소와 다른 파일

- 앱은 같은 프로세스에서 임시 폴더 저장으로 띄운다 (사용자 outputs/ 안 건드림, 포트 5071).
- 데이터: data/demo 데모카페 (과제 배포 가상 데이터 바탕 시연용 변형) + 9월 수정본(윤동우 식대 100,000 → 150,000)은 이 스크립트가 임시로 만든 가상 파일.
- 메일 연결·알림톡·메일 발송은 모두 모의. 글꼴: 맑은 고딕(윈도우 기본).

사용: .venv/Scripts/python.exe presentation/scripts/video_mobile_pt.py   → presentation/2026-12-03_2차발표/영상/*.mp4
"""
import io, json, os, shutil, subprocess, sys, tempfile, threading, time
from itertools import zip_longest

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
OUTDIR = os.path.join(REPO, "presentation", "2026-12-03_2차발표", "영상")
os.makedirs(OUTDIR, exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src")); sys.path.insert(0, os.path.join(REPO, "app"))
sys.argv = ["run.py"]
import run as R

TMP = tempfile.mkdtemp(prefix="jober_pt_")
R.OUT, R.UPLOADS = TMP, os.path.join(TMP, "uploads")
R.SEND_LOG, R.REVIEW_DIR = os.path.join(TMP, "send_log.jsonl"), os.path.join(TMP, "review")
R.STORE = R.RV.Store(R.REVIEW_DIR)
R.STATE["processed_at"] = None
import mobile as MB

DEMO = os.path.join(REPO, "data", "demo")


def revised_sep():
    """9월 수정본(가상): 윤동우 식대 100,000 → 150,000, 지급 계·실지급·합계 행도 맞춰 고침."""
    s = open(os.path.join(DEMO, "데모카페_급여대장_2026-09_시간외수당_다음달.csv"), encoding="utf-8-sig").read()
    for a, b in [('0,"100,000","2,088,800","94,430","71,460","9,380","17,890","23,930","2,390","219,480","1,869,320"',
                  '0,"150,000","2,138,800","94,430","71,460","9,380","17,890","23,930","2,390","219,480","1,919,320"'),
                 ('"400,000","8,753,052",,,,,,,"885,020","7,868,032"', '"450,000","8,803,052",,,,,,,"885,020","7,918,032"')]:
        assert a in s, a
        s = s.replace(a, b)
    p = os.path.join(TMP, "데모카페_급여대장_2026-09b_수정본.csv")
    open(p, "w", encoding="utf-8-sig").write(s)
    return p


FILES = [os.path.join(DEMO, f) for f in ("데모카페_급여대장_2026-07_처음보는헤더.csv", "데모카페_급여대장_2026-08_시간외수당.csv",
                                         "데모카페_급여대장_2026-09_시간외수당_다음달.csv")] + [revised_sep(),
         os.path.join(DEMO, "데모카페_급여대장_2026-10_연차수당.csv")]
MB.demo_files = lambda: FILES

from werkzeug.serving import make_server
SRV = make_server("127.0.0.1", 5071, R.app, threaded=True)
threading.Thread(target=SRV.serve_forever, daemon=True).start()
B = "http://127.0.0.1:5071"
C = R.app.test_client()

from playwright.sync_api import sync_playwright
from PIL import Image, ImageDraw, ImageFont
import imageio_ffmpeg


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


# ───────────────────────── 녹화

# 폰 화면 390×844를 2배로 (Playwright 녹화는 device_scale_factor를 반영하지 않아 zoom으로 대신)
CSS = ("html{zoom:2}.mapp{height:844px!important;min-height:844px!important}"
       ".edemo,.edone a.chip.dark,.mmenu-demo{display:none!important}")
TAP_JS = """(el) => { const r = el.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
 const d = document.createElement('div');
 d.style.cssText = `position:fixed;left:${x-24}px;top:${y-24}px;width:48px;height:48px;border-radius:50%;
 background:rgba(79,110,247,.35);border:3px solid #4f6ef7;z-index:99999;pointer-events:none;transition:all .5s ease-out`;
 document.body.appendChild(d); requestAnimationFrame(() => { d.style.transform = 'scale(1.8)'; d.style.opacity = '0'; });
 setTimeout(() => d.remove(), 650); }"""
SPOT_ON = """(el) => { el.dataset.spot = el.getAttribute('style') || '';
 el.style.position = el.style.position || 'relative'; el.style.zIndex = 60; el.style.transition = 'box-shadow .35s';
 el.style.borderRadius = getComputedStyle(el).borderRadius === '0px' ? '14px' : getComputedStyle(el).borderRadius;
 el.style.boxShadow = '0 0 0 4px #4f6ef7, 0 0 0 2000px rgba(17,17,17,.42)'; }"""
SPOT_OFF = """(el) => { el.style.boxShadow = 'none'; setTimeout(() => el.setAttribute('style', el.dataset.spot || ''), 360); }"""
CENTER_JS = """(el) => { const r = el.getBoundingClientRect(), z = parseFloat(getComputedStyle(document.documentElement).zoom) || 1;
 const W = document.documentElement.clientWidth, H = document.documentElement.clientHeight;
 return [r.left + r.width / 2, r.top + r.height / 2, W, H, z]; }"""


class Rec:
    def __init__(self, br, name, label):
        self.dir = os.path.join(TMP, "vid_" + name)
        self.ctx = br.new_context(viewport={"width": 780, "height": 1688}, device_scale_factor=1, locale="ko-KR",
                                  record_video_dir=self.dir, record_video_size={"width": 780, "height": 1688})
        self.ctx.add_init_script("document.addEventListener('DOMContentLoaded',()=>{const s=document.createElement('style');"
                                 "s.textContent=%r;document.head.appendChild(s)})" % CSS)
        self.page = self.ctx.new_page()
        self.t0 = time.monotonic()
        self.labels = [(0, label)]
        self.zooms = []

    def now(self):
        return time.monotonic() - self.t0

    def label(self, text):
        self.labels.append((self.now(), text))

    def wait(self, ms=1200):
        self.page.wait_for_timeout(ms)

    def go(self, path, ms=1200):
        self.page.goto(B + path); self.page.wait_for_load_state("networkidle"); self.wait(ms)

    def _first(self, loc):
        return loc.first if hasattr(loc, "first") else loc

    def tap(self, loc, ms=1300):
        loc = self._first(loc)
        loc.scroll_into_view_if_needed(); self.wait(300)
        loc.evaluate(TAP_JS)
        self.wait(420)
        loc.click()
        self.page.wait_for_load_state("networkidle")
        self.wait(ms)

    def center(self, loc):
        """요소를 화면 가운데쯤으로 부드럽게 옮긴다."""
        loc = self._first(loc)
        loc.evaluate("e => e.scrollIntoView({block: 'center', behavior: 'smooth'})"); self.wait(700)

    def spot(self, loc, ms=1800, zoom=None):
        """지금 볼 곳만 밝게. zoom=배율이면 그 동안 그 자리를 확대."""
        loc = self._first(loc)
        if not loc.count():
            print("  (건너뜀: 화면에 없음)", loc); return
        self.center(loc)
        loc.evaluate(SPOT_ON)
        if zoom:
            x, y, w, h, z = loc.evaluate(CENTER_JS)
            self.zooms.append((self.now(), ms / 1000, x / w, y / h, zoom))
        self.wait(ms)
        loc.evaluate(SPOT_OFF); self.wait(400)

    def btn(self, text, first=False):
        loc = self.page.locator("button:not([disabled]), a", has_text=text)
        return loc.first if first else loc.last

    def scroll(self, dy, ms=900):
        self.page.mouse.move(390, 840)
        dy *= 2
        for _ in range(12):
            self.page.mouse.wheel(0, dy / 12); self.page.wait_for_timeout(28)
        self.wait(ms)

    def menu(self):
        self.tap(self.page.locator('summary[aria-label="메뉴"]'), 900)

    def close(self):
        v = self.page.video
        self.ctx.close()
        return {"path": v.path(), "labels": self.labels, "zooms": self.zooms}


def scene1(br):
    r = Rec(br, "1", "담당자 폰 · 처음 한 번")
    r.go("/m", 1800)
    r.tap(r.btn("네, 시작할게요"), 1400)
    r.tap(r.btn("네이버 메일"), 2000)
    r.spot(r.page.locator(".mbubble").last, 2000)
    r.tap(r.btn("맞아요"), 1800)
    r.tap(r.btn("시연용 번호로 채우기"), 1800)
    r.spot(r.page.locator(".mbubble").last, 1800)
    r.tap(r.btn("좋아요"), 2000)
    r.scroll(500, 1200)
    r.label("담당자 폰 · 평소 화면")
    r.tap(r.page.locator("a.mback"), 1200)
    r.spot(r.page.locator(".mhero").first, 2200)
    return r.close()


def scene2(br):
    r = Rec(br, "2", "담당자 폰 · 평소 화면")
    r.go("/m", 1500)
    r.spot(r.page.locator(".mhero").first, 2000, zoom=1.35)
    r.spot(r.page.locator("form.minput"), 2000, zoom=1.5)
    r.menu()
    r.spot(r.page.locator(".mmenu-item", has_text="대화 기록"), 1500)
    r.tap(r.page.locator(".mmenu-item", has_text="대화 기록"), 1800)
    r.tap(r.page.locator("a.mback"), 1200)
    r.label("담당자 폰 · 보내기는 사람이")
    r.tap(r.btn("발송 대상 확인"), 1600)
    r.scroll(450, 1000)
    r.spot(r.btn("지금 보내기"), 1500)
    r.tap(r.btn("지금 보내기"), 1800)
    r.spot(r.page.locator(".mhero").first, 2200)
    return r.close()


def scene3(br):
    st = MB.M().data
    tok = next(t for t, a in st["alimtalk"].items() if a["period"] == "2026-09" and a["name"] == "윤동우")
    emp = Rec(br, "3e", "직원 폰")
    mgr = Rec(br, "3m", "담당자 폰")
    emp.go(f"/e/{tok}", 300); mgr.go("/m", 1200)
    # 직원: 명세서에서 식대 → 이상해요 → 유형·한 줄 → 보내기
    emp.spot(emp.page.locator(".eline", has_text="식대"), 1800)
    emp.tap(emp.btn("이상해요"), 1200)
    emp.tap(emp.page.locator("label.etype", has_text="지급 금액"), 700)
    emp.page.locator("textarea[name=text]").click()
    emp.page.locator("textarea[name=text]").type("식대가 덜 들어온 것 같아요", delay=75); emp.wait(600)
    emp.tap(emp.btn("이의제기 보내기"), 1200)
    # 담당자: 할 일에 이의제기 카드 (담당자에게만) → 세무사 메일 초안 → 보냈어요
    mgr.go("/m", 600)
    mgr.spot(mgr.page.locator("section.mtodo.dispute"), 2200)
    mgr.tap(mgr.btn("세무사에게 메일 쓰기"), 1400)
    mgr.spot(mgr.page.locator("#mailform textarea, #mailform .mmail, #mailform").first, 2600, zoom=1.45)
    mgr.tap(mgr.btn("보냈어요"), 1500)
    # 세무사무소에서 9월 수정본 메일 (화면 밖에서 도착) → 수정본 카드 → 비교 → 정정본은 바뀐 직원만
    mgr.label("담당자 폰 · 수정본 도착")
    C.post("/m/act", data={"action": "next_mail", "args": "{}"}); quiet()
    mgr.go("/m", 900)
    mgr.spot(mgr.page.locator("section.mtodo", has_text="수정본").first, 2600, zoom=1.4)
    mgr.tap(mgr.page.locator("a.mlink", has_text="원본 보기").first, 1300)
    mgr.spot(mgr.page.locator("section.mtodo.alert").first, 2400, zoom=1.6)
    mgr.spot(mgr.page.locator(".mrowtbl").first, 2000, zoom=1.4)
    mgr.tap(mgr.page.locator("a.mback"), 1000)
    mgr.label("담당자 폰 · 바뀐 직원만 정정본")
    mgr.tap(mgr.btn("정정본 보낼 사람 확인"), 1500)
    mgr.tap(mgr.btn("정정본 보내기"), 1500)
    # 직원: 정정된 명세서
    emp.label("직원 폰 · 정정본 도착")
    emp.go(f"/e/{tok}", 500)
    emp.spot(emp.page.locator(".eline", has_text="식대"), 2400, zoom=1.5)
    emp.wait(800)
    return emp.close(), mgr.close()


def scene4(br):
    r = Rec(br, "4", "담당자 폰 · 10월 급여대장 도착")
    C.post("/m/act", data={"action": "next_mail", "args": "{}"}); quiet()
    r.go("/m", 1300)
    r.spot(r.page.locator(".mhero").first, 1800)
    q = r.page.locator("section.mtodo", has_text="어떤 돈인가요")
    r.spot(q, 2400, zoom=1.3)
    r.spot(q.locator(".mwhyq"), 2200, zoom=1.6)
    r.spot(q.locator(".mchips"), 1600)
    r.tap(r.btn("매달 주는 고정 수당이에요"), 1800)
    r.label("담당자 폰 · 확인 끝 → 사람이 보내기")
    r.spot(r.page.locator(".mhero").first, 2400, zoom=1.3)
    return r.close()


# ───────────────────────── 합성 (흰 바탕 · 폰 + 꼬리표 · 확대)

H = 1080
PH_H = 940
PH_W = int(PH_H * 390 / 844)
PY = 112
BEZ = 14
BG, INK, HR = (255, 255, 255), (17, 17, 17), (150, 175, 249)
F_L = ImageFont.truetype(os.path.join("C:" + os.sep, "Windows", "Fonts", "malgunbd.ttf"), 34)


def zoomed(fr, t, zooms):
    """확대 구간이면 그 자리를 잘라 키운다 (0.4초에 걸쳐 들어가고 나옴)."""
    fw, fh = fr.size
    for t0, dur, cx, cy, f in zooms:
        if t0 <= t <= t0 + dur:
            k = min(1, (t - t0) / 0.4, (t0 + dur - t) / 0.4)
            k = k * k * (3 - 2 * k)
            ff = 1 + (f - 1) * k
            w, h = fw / ff, fh / ff
            x = min(max(cx * fw - w / 2, 0), fw - w)
            y = min(max(cy * fh - h / 2, 0), fh - h)
            return fr.crop((int(x), int(y), int(x + w), int(y + h))).resize((fw, fh), Image.LANCZOS)
    return fr


def label_at(labels, t):
    cur = labels[0][1]
    for mt, txt in labels:
        if mt <= t + 0.1:
            cur = txt
    return cur


def chip(d, cx, text, color):
    tw = d.textlength(text, font=F_L)
    d.rounded_rectangle([cx - tw / 2 - 28, 26, cx + tw / 2 + 28, 84], radius=29, fill=color)
    d.text((cx - tw / 2, 33), text, font=F_L, fill=INK)


def render(tracks, out, colors):
    W = 140 * 2 + len(tracks) * (PH_W + 2 * BEZ) + (len(tracks) - 1) * 120
    W += W % 2
    readers, size = [], []
    for tr in tracks:
        rd = imageio_ffmpeg.read_frames(tr["path"])
        meta = next(rd)
        readers.append(rd); size.append(meta["size"])
    fps = 25
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    p = subprocess.Popen([ff, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps),
                          "-i", "-", "-c:v", "libx264", "-preset", "slow", "-crf", "17", "-pix_fmt", "yuv420p", "-profile:v", "high",
                          "-level", "4.1", "-movflags", "+faststart", out], stdin=subprocess.PIPE)
    mask = Image.new("L", (PH_W, PH_H), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, PH_W, PH_H], radius=44, fill=255)
    xs = [140 + i * (PH_W + 2 * BEZ + 120) + BEZ for i in range(len(tracks))]
    last, k = [None] * len(tracks), 0
    for raws in zip_longest(*readers):
        t = k / fps; k += 1
        im = Image.new("RGB", (W, H), BG)
        d = ImageDraw.Draw(im)
        for i, (tr, raw) in enumerate(zip(tracks, raws)):
            if raw is not None:
                fr = Image.frombytes("RGB", size[i], raw)
                last[i] = zoomed(fr, t, tr["zooms"]).resize((PH_W, PH_H), Image.LANCZOS)
            x = xs[i]
            d.rounded_rectangle([x - BEZ, PY - BEZ, x + PH_W + BEZ, PY + PH_H + BEZ], radius=58, fill=INK)
            im.paste(last[i], (x, PY), mask)
            chip(d, x + PH_W / 2, label_at(tr["labels"], t), colors[i])
        p.stdin.write(im.tobytes()); fin = im
    for _ in range(int(1.5 * fps)):
        p.stdin.write(fin.tobytes())
    p.stdin.close(); p.wait()
    print("→", out, f"{k / fps + 1.5:.0f}초", f"{W}x{H}")


def offcamera_aug_sep():
    """8월(새 열 → 다음 달부터 자동 규칙)·9월 처리하고 사람이 보냄."""
    C.post("/m/act", data={"action": "next_mail", "args": "{}"})
    press("다음 달부터 자동")
    C.post("/m/confirm/2026-08", data={"do": "now"})
    C.post("/m/act", data={"action": "next_mail", "args": "{}"})
    C.post("/m/confirm/2026-09", data={"do": "now"})
    quiet()


MGR, EMP = HR, (236, 254, 117)


def main():
    out = []
    only = set(sys.argv[1:])
    with sync_playwright() as pw:
        br = pw.chromium.launch(channel="msedge", headless=True)
        a = scene1(br); out.append(([a], "1_초기설정", [MGR]))
        b = scene2(br); out.append(([b], "2_평소화면", [MGR]))
        offcamera_aug_sep()
        e, m = scene3(br); out.append(([e, m], "3_이의제기_수정본", [EMP, MGR]))
        press("확인했어요"); quiet()          # 9월 수정본 카드는 화면 밖에서 닫음 (4번 장면을 깔끔하게)
        c = scene4(br); out.append(([c], "4_평소와다른파일", [MGR]))
        br.close()
    for tracks, name, colors in out:
        if only and name[0] not in only:
            continue
        render(tracks, os.path.join(OUTDIR, f"{name}.mp4"), colors)


try:
    main()
finally:
    SRV.shutdown()
    shutil.rmtree(TMP, ignore_errors=True)
