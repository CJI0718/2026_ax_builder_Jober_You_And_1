"""모바일 급여 비서(/m) 시연 영상 5편 — 폰 화면을 실제로 눌러 가며 녹화하고, 오른쪽에 설명을 붙인다.

1 초기 설정 · 2 보내기 · 3 직원 이의제기 · 4 평소와 다른 급여대장 · 5 수정본(정정 메일)이 와서 숫자가 바뀜

- 앱은 같은 프로세스에서 임시 폴더 저장으로 띄운다 (사용자 outputs/ 안 건드림, 포트 5059).
- PC의 Edge를 Playwright로 써서 390×844 폰 화면을 2배(CSS zoom, 780×1688)로 녹화 → 1920×1080 영상으로 합성 (Pretendard 필요).
  (Playwright 녹화는 device_scale_factor 2를 반영하지 않아 화면 1/4만 찍히므로 zoom으로 대신함)
- 데이터: data/demo 데모카페 (과제 배포 가상 데이터 바탕 시연용 변형). 메일 연결·알림톡·메일 발송은 모두 모의.

사용: .venv/Scripts/python.exe presentation/scripts/video_mobile.py   → presentation/모바일_시연영상/*.mp4
"""
import glob, io, json, os, shutil, subprocess, sys, tempfile, threading, time

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
OUTDIR = os.path.join(REPO, "presentation", "모바일_시연영상")
os.makedirs(OUTDIR, exist_ok=True)
sys.path.insert(0, os.path.join(REPO, "src")); sys.path.insert(0, os.path.join(REPO, "app"))
sys.argv = ["run.py"]
import run as R

TMP = tempfile.mkdtemp(prefix="jober_video_")
R.OUT, R.UPLOADS = TMP, os.path.join(TMP, "uploads")
R.SEND_LOG, R.REVIEW_DIR = os.path.join(TMP, "send_log.jsonl"), os.path.join(TMP, "review")
R.STORE = R.RV.Store(R.REVIEW_DIR)
R.STATE["processed_at"] = None
import mobile as MB

from werkzeug.serving import make_server
SRV = make_server("127.0.0.1", 5059, R.app, threaded=True)
threading.Thread(target=SRV.serve_forever, daemon=True).start()
B = "http://127.0.0.1:5059"
C = R.app.test_client()

from playwright.sync_api import sync_playwright
from PIL import Image, ImageDraw, ImageFont
import imageio_ffmpeg

# ───────────────────────── 화면 밖에서 진행 (장면 사이)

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


def offcamera_aug_to_oct():
    """8월(새 열 → 규칙)·9월·10월(연차수당 → 고정 연차수당, 새 항목 확인) 처리하고 보냄."""
    for p in ("2026-08", "2026-09", "2026-10"):
        C.post("/m/act", data={"action": "next_mail", "args": "{}"})
        press("다음 달부터 자동")
        if p == "2026-10":
            for _, r in MB.company_recs("데모카페", p):
                if any((i.name_raw or "") == "연차수당" for i in r.items):
                    MB._internal(f"/review/{r.record_id}/act", {"op": "set_item_std", "item": "지급:연차수당", "std": "연차수당",
                                                               "reason": "매월 정액 고정 연차수당 (시연)"})
            R.load_all()
            for x in MB.M().data["alerts"].get(p, {}).get("items", []):
                C.post("/m/act", data={"action": "alert_ok", "args": json.dumps({"period": p, "code": x["code"]})})
            st = MB.M(); MB.review_period(st, "데모카페", p, fresh_mail=False); st.save()
        C.post(f"/m/confirm/{p}")
    quiet()


# ───────────────────────── 녹화

ZOOM_CSS = "html{zoom:2}.mapp{height:844px!important;min-height:844px!important}"
TAP_JS = """(el) => { const r = el.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
 const d = document.createElement('div');
 d.style.cssText = `position:fixed;left:${x-22}px;top:${y-22}px;width:44px;height:44px;border-radius:50%;
 background:rgba(150,175,249,.55);border:2px solid #4f6ef7;z-index:99999;pointer-events:none;transition:all .45s ease-out`;
 document.body.appendChild(d); requestAnimationFrame(() => { d.style.transform = 'scale(1.6)'; d.style.opacity = '0'; });
 setTimeout(() => d.remove(), 600); }"""


class Rec:
    def __init__(self, br, name):
        self.dir = os.path.join(TMP, "vid_" + name)
        self.ctx = br.new_context(viewport={"width": 780, "height": 1688}, device_scale_factor=1, locale="ko-KR",
                                  record_video_dir=self.dir, record_video_size={"width": 780, "height": 1688})
        self.ctx.add_init_script("document.addEventListener('DOMContentLoaded',()=>{const s=document.createElement('style');"
                                 "s.textContent=%r;document.head.appendChild(s)})" % ZOOM_CSS)
        self.page = self.ctx.new_page()
        self.t0 = time.monotonic()
        self.marks = []

    def cap(self, text):
        self.marks.append((time.monotonic() - self.t0, text))

    def wait(self, ms=1200):
        self.page.wait_for_timeout(ms)

    def go(self, path, ms=1200):
        self.page.goto(B + path); self.page.wait_for_load_state("networkidle"); self.wait(ms)

    def tap(self, loc, ms=1300):
        loc = loc.first if hasattr(loc, "first") else loc
        loc.scroll_into_view_if_needed(); self.wait(250)
        loc.evaluate(TAP_JS)
        self.wait(380)
        loc.click()
        self.page.wait_for_load_state("networkidle")
        self.wait(ms)

    def btn(self, text, first=False):
        loc = self.page.locator("button:not([disabled]), a", has_text=text)
        return loc.first if first else loc.last

    def scroll(self, dy, ms=1100):
        self.page.mouse.move(390, 840)
        dy *= 2
        steps = 12
        for _ in range(steps):
            self.page.mouse.wheel(0, dy / steps); self.page.wait_for_timeout(28)
        self.wait(ms)

    def menu(self):
        self.tap(self.page.locator('summary[aria-label="메뉴"]'), 900)

    def close(self):
        v = self.page.video
        self.ctx.close()
        return v.path(), self.marks


def scene1(br):
    r = Rec(br, "1")
    r.cap("처음 열면 비서가 대화로 초기 설정을 시작해요"); r.go("/m", 2200)
    r.tap(r.btn("네, 시작할게요"), 1800)
    r.cap("급여대장이 오는 메일을 연결해요 (시연: 모의 연결)"); r.tap(r.btn("네이버 메일"), 2600)
    r.cap("지난 메일에서 급여대장을 보내는 세무사무소를 찾아 '급여 계산 담당'으로 둘지 물어요"); r.wait(1500)
    r.tap(r.btn("맞아요"), 2200)
    r.cap("급여대장에서 찾은 직원 5명 — 알림톡 받을 번호를 넣어요 (시연용 번호)"); r.wait(800)
    r.tap(r.btn("시연용 번호로 채우기"), 2400)
    r.cap("보내는 규칙: 이상하면 보내지 않고 먼저 물어보기 · 이의제기는 담당자에게만"); r.wait(1200)
    r.tap(r.btn("좋아요"), 2600)
    r.cap("설정 끝 — 받은 7월분 급여대장을 바로 읽었어요"); r.scroll(500, 2000)
    r.cap("평소 화면은 채팅 대신 카드: 이번 달 금액·인원·할 일"); r.tap(r.page.locator("a.mback"), 3000)
    return r.close()


def scene2(br):
    r = Rec(br, "2")
    r.cap("확인할 게 없는 달: '새로 확인할 내용이 없어요'"); r.go("/m", 2200)
    r.cap("[발송 대상 확인] — 마지막 발송은 사람이 눌러요"); r.tap(r.btn("발송 대상 확인"), 2000)
    r.cap("직원별 실지급액 · 알림톡 번호 · 보낼 파일을 한 화면에서"); r.scroll(450, 1800)
    r.tap(r.btn("이대로 보내기"), 2200)
    r.cap("카카오 알림톡 5명 발송 완료 (모의) — 직원별로 '어느 판을 보냈는지' 기록"); r.wait(1500)
    r.cap("직원이 받은 알림톡"); r.tap(r.btn("받은 알림톡 보기"), 2200)
    r.tap(r.btn("명세서 보기"), 1500)
    r.cap("직원 화면: 임금명세서 (금액은 급여대장 원본 칸에서 읽은 값)"); r.scroll(450, 1500); r.scroll(450, 1800)
    return r.close()


def scene3(br):
    st = MB.M().data
    tok = next(t for t, a in st["alimtalk"].items() if a["period"] == "2026-07" and a["name"] == "박나우")
    r = Rec(br, "3")
    r.cap("직원(박나우)이 알림톡으로 받은 7월 명세서"); r.go(f"/e/{tok}", 1800)
    r.scroll(600, 900)
    r.cap("이상하면 [이상해요 · 이의제기]"); r.tap(r.btn("이상해요"), 1500)
    r.tap(r.page.locator("label.etype", has_text="세금"), 900)
    r.cap("유형을 고르고 짧게 적어요 — 회사 급여 담당자에게만 가요")
    r.page.locator("textarea[name=text]").click()
    r.page.locator("textarea[name=text]").type("소득세가 지난달보다 많이 나간 것 같아요", delay=70); r.wait(900)
    r.tap(r.btn("이의제기 보내기"), 2200)
    r.cap("담당자 앱으로 돌아가 보면 (시연)"); r.tap(r.btn("담당자 앱에서 이의제기 보기"), 2200)
    r.cap("할 일에 이의제기 카드 — 세무사에게 물을지는 담당자가 정해요"); r.scroll(350, 1800)
    r.cap("[세무사에게 메일 쓰기] — 비서가 초안을 써 줘요"); r.tap(r.btn("세무사에게 메일 쓰기"), 1800)
    r.cap("직원이 말한 항목과 금액·원본 칸 위치를 넣은 초안 (금액은 원본에서 그대로)"); r.scroll(300, 1500); r.scroll(350, 1800)
    r.cap("메일은 담당자가 메일 앱에서 직접 보내고, '보냈어요'로 기록만 남겨요"); r.tap(r.btn("보냈어요"), 2000)
    r.cap("카드는 '작성처 답변 대기'로 옮겨 가요"); r.scroll(700, 2600)
    return r.close()


def scene4(br):
    r = Rec(br, "4")
    r.cap("10월까지 보낸 상태 — 세무사무소에서 11월 급여대장 메일이 와요"); r.go("/m", 1500)
    r.menu(); r.tap(r.btn("세무사 메일 도착"), 2200)
    r.cap("지난달과 비교해 평소와 다른 점을 먼저 알려 줘요 — 확인 전에는 보내지 않아요"); r.wait(1500)
    r.scroll(450, 1200)
    r.cap("'테스트' 행: 이름은 있는데 사번·생년월일이 모두 비어 있음 → 명세서에 넣을 행인지 질문 하나로"); r.wait(1800)
    r.cap("[원본 한 줄 보기] — 엑셀 전체 대신 그 행과 위아래 한 줄"); r.tap(r.btn("원본 한 줄 보기", first=True), 2200)
    r.scroll(450, 1800)
    r.tap(r.page.locator("a.mback"), 1200)
    r.scroll(450, 700)
    r.cap("[급여대장 작성처에 물어보기] — 받는 곳은 급여 계산 담당, 문구는 비서가"); r.tap(r.btn("급여대장 작성처에 물어보기"), 2600)
    r.scroll(300, 1500)
    r.cap("담당자가 직접 보낸 뒤 '보냈어요'"); r.tap(r.btn("보냈어요"), 1800)
    r.cap("'테스트' 건은 작성처 답변 대기로 — 나머지 확인은 계속"); r.scroll(900, 2600)
    return r.close()


def scene5(br):
    r = Rec(br, "5")
    r.cap("세무사무소에서 11월 수정본 메일이 와요"); r.go("/m", 1300)
    r.menu(); r.tap(r.btn("세무사 메일 도착"), 2200)
    r.cap("이전 판과 비교: 문의했던 '테스트' 행은 빠졌고, 문의와 별개로 식대가 바뀐 직원이 있어요"); r.scroll(380, 2600)
    r.cap("[바뀐 식대와 원본 보기]"); r.tap(r.btn("바뀐 식대와 원본 보기"), 1800)
    r.cap("윤동우 식대 100,000원 → 150,000원 — 수정본 원본 칸 위치와 함께"); r.scroll(250, 2000)
    r.cap("바뀐 칸은 표에서 테두리로 — 직원은 이름+생년월일로 맞춰 비교 (행 순서 무시)"); r.scroll(300, 2200)
    r.cap("빠진 '테스트' 행은 이전 판 원본 줄로 보여 줘요"); r.scroll(450, 2000)
    r.tap(r.page.locator("a.mback"), 1000)
    r.scroll(380, 600)
    r.cap("확인하면 카드를 닫아요 — 이미 보낸 달이었다면 바뀐 직원만 정정본을 보내요"); r.tap(r.btn("확인했어요"), 2600)
    return r.close()


# ───────────────────────── 합성

W, H = 1920, 1080
_FD = [os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts"), os.path.join("C:" + os.sep, "Windows", "Fonts")]


def _font(name):
    for d in _FD:
        if os.path.exists(os.path.join(d, name)):
            return os.path.join(d, name)
    raise FileNotFoundError(name + " — Pretendard 글꼴 설치 필요")


BOLD, SEMI, REG = _font("Pretendard-Bold.otf"), _font("Pretendard-SemiBold.otf"), _font("Pretendard-Regular.otf")
F_T, F_C, F_S, F_N = ImageFont.truetype(BOLD, 60), ImageFont.truetype(SEMI, 44), ImageFont.truetype(REG, 26), ImageFont.truetype(SEMI, 32)
F_BIG, F_SUB = ImageFont.truetype(BOLD, 80), ImageFont.truetype(REG, 38)
BG, INK, HR, MUTE = (244, 244, 246), (17, 17, 17), (150, 175, 249), (91, 97, 112)
PASTEL = [(150, 175, 249), (236, 254, 117), (117, 251, 162), (206, 173, 249), (243, 172, 107)]
PH_H = 1000
PH_W = int(PH_H * 390 / 844)
PX, PY = 170, (H - PH_H) // 2


def wrap(d, text, font, width):
    out, line = [], ""
    for w in text.split(" "):
        t = (line + " " + w).strip()
        if d.textlength(t, font=font) <= width:
            line = t
        else:
            out.append(line); line = w
    out.append(line)
    return out


def base(num, title):
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([PX - 16, PY - 16, PX + PH_W + 16, PY + PH_H + 16], radius=60, fill=INK)
    x = PX + PH_W + 130
    d.ellipse([x, 180, x + 68, 248], fill=HR)
    nw = d.textlength(num, font=F_N); d.text((x + 34 - nw / 2, 194), num, font=F_N, fill=INK)
    d.text((x + 92, 176), title, font=F_T, fill=INK)
    d.text((x, H - 90), "자버 인사관리 · 급여 비서 시제품 · 가상 데이터(데모카페) · 메일·알림톡은 모의", font=F_S, fill=MUTE)
    return im


def card(num, title, sub):
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    for (cx, cy, r), c in zip([(1620, 225, 180), (1785, 105, 72), (1395, 885, 105), (1755, 780, 142), (180, 915, 63)], PASTEL):
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=c)
    t = f"{num}. {title}"
    tw = d.textlength(t, font=F_BIG); d.text(((W - tw) / 2, 400), t, font=F_BIG, fill=INK)
    sw = d.textlength(sub, font=F_SUB); d.text(((W - sw) / 2, 540), sub, font=F_SUB, fill=MUTE)
    lab = "자버 인사관리 · 모바일 급여 비서"
    pw = d.textlength(lab, font=F_N)
    d.rounded_rectangle([(W - pw) / 2 - 26, 640, (W + pw) / 2 + 26, 700], radius=30, fill=HR)
    d.text(((W - pw) / 2, 648), lab, font=F_N, fill=INK)
    return im


def render(video, marks, num, title, sub, out):
    rd = imageio_ffmpeg.read_frames(video)
    meta = next(rd)
    fw, fh = meta["size"]; fps = meta.get("fps") or 25
    fps = round(fps) if fps < 61 else 25
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    p = subprocess.Popen([ff, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps),
                          "-i", "-", "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-pix_fmt", "yuv420p",
                          "-movflags", "+faststart", out], stdin=subprocess.PIPE)
    intro = card(num, title, sub)
    for _ in range(int(2.2 * fps)):
        p.stdin.write(intro.tobytes())
    bg = base(num, title)
    mask = Image.new("L", (PH_W, PH_H), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, PH_W, PH_H], radius=48, fill=255)
    cache, last, k, prev = {}, None, 0, intro
    for raw in rd:
        t = k / fps; k += 1
        cap = ""
        for mt, txt in marks:
            if mt <= t + 0.2:
                cap = txt
        fr = Image.frombytes("RGB", (fw, fh), raw).resize((PH_W, PH_H), Image.LANCZOS)
        if cap not in cache:
            im = bg.copy(); d = ImageDraw.Draw(im)
            x = PX + PH_W + 130
            y = 320
            for ln in wrap(d, cap, F_C, W - x - 110):
                d.text((x, y), ln, font=F_C, fill=INK); y += 66
            cache[cap] = im
        im = cache[cap].copy()
        im.paste(fr, (PX, PY), mask)
        if k <= 8:
            im = Image.blend(prev, im, k / 9)
        p.stdin.write(im.tobytes()); last = im
    for _ in range(int(1.0 * fps)):
        p.stdin.write(last.tobytes())
    p.stdin.close(); p.wait()
    print("→", out, f"{k / fps + 3.2:.0f}초")


SCENES = [
    ("1", "초기 설정", "메일 연결 → 세무사무소 → 직원 연락처 → 보내는 규칙", scene1, "1_초기설정"),
    ("2", "보내기", "발송 대상 확인 → 사람이 마지막 발송 → 직원이 받은 명세서", scene2, "2_보내기"),
    ("3", "직원 이의제기", "직원 → 담당자에게만 → 세무사 메일 초안 → 답변 대기", scene3, "3_직원이의제기"),
    ("4", "평소와 다른 급여대장", "지난달과 비교 → 원본 한 줄 → 작성처에 물어보기", scene4, "4_평소와다른급여대장"),
    ("5", "수정본이 와서 숫자가 바뀜", "문의한 건의 결과 + 묻지 않은 변경을 원본과 함께", scene5, "5_수정본_숫자변경"),
]


def main():
    vids = []
    with sync_playwright() as pw:
        br = pw.chromium.launch(channel="msedge", headless=True)
        for num, title, sub, fn, fname in SCENES:
            if num == "4":
                offcamera_aug_to_oct()
            path, marks = fn(br)
            vids.append((path, marks, num, title, sub, fname))
            print("recorded", num, f"{marks[-1][0]:.0f}s" if marks else "")
        br.close()
    for path, marks, num, title, sub, fname in vids:
        render(path, marks, num, title, sub, os.path.join(OUTDIR, f"2026-12-03_모바일시연_{fname}.mp4"))


try:
    main()
finally:
    SRV.shutdown()
    shutil.rmtree(TMP, ignore_errors=True)
