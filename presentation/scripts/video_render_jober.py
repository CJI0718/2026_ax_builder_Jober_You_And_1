"""짧은 PT용 데모 (약 1분) — 자버 톤 버전.

video_render.py(최정일)와 같은 장면·시간·확대 위치. 바뀐 것:
- 화면: shots_jober/ (video_capture_jober.py로 찍은 자버 톤 앱)
- 단계 표시: 검정 알약 + 인사관리(HR) 페리윙클 번호, Pretendard
- 제목 카드: 흰 바탕 + 자버 제품 파스텔 동그라미 + '자버 인사관리 · 급여명세서' 태그
사용: python presentation/scripts/video_render_jober.py [결과.mp4]   (Pretendard 설치 필요)
"""
import os, subprocess, sys
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
SH = os.path.join(HERE, "shots_jober")
try:
    import imageio_ffmpeg
    FF = imageio_ffmpeg.get_ffmpeg_exe()
except ImportError:
    FF = "ffmpeg"
W, H, FPS = 1280, 720, 30
_FD = [os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts"), os.path.join("C:" + os.sep, "Windows", "Fonts")]


def _font(name):
    for d in _FD:
        if os.path.exists(os.path.join(d, name)):
            return os.path.join(d, name)
    raise FileNotFoundError(name + " — Pretendard 글꼴 설치 필요")


SEG, SEGR = _font("Pretendard-SemiBold.otf"), _font("Pretendard-Regular.otf")
F_TAG, F_NUM, F_T1, F_T2 = ImageFont.truetype(SEG, 26), ImageFont.truetype(SEG, 22), ImageFont.truetype(SEG, 56), ImageFont.truetype(SEGR, 26)
BG = (244, 244, 246)
INK, HR = (17, 17, 17), (150, 175, 249)
PASTEL = [(150, 175, 249), (236, 254, 117), (117, 251, 162), (206, 173, 249), (243, 172, 107)]


def page(name):
    im = Image.open(os.path.join(SH, name + ".png")).convert("RGB")
    w, h = im.size
    canvas = Image.new("RGB", (w, max(h, 720) + 400), BG)
    canvas.paste(im, (0, 0))
    return canvas


def ease(t):
    return t * t * (3 - 2 * t)


def view(pg, x, y, w):
    h = w * 9 / 16
    return pg.crop((int(x), int(y), int(x + w), int(y + h))).resize((W, H), Image.LANCZOS)


def tag(frame, num, text):
    d = ImageDraw.Draw(frame, "RGBA")
    tw = d.textlength(text, font=F_TAG)
    x0, y0 = 28, H - 74
    d.rounded_rectangle([x0, y0, x0 + 58 + tw + 26, y0 + 50], radius=25, fill=INK + (235,))
    d.ellipse([x0 + 8, y0 + 7, x0 + 44, y0 + 43], fill=HR)
    nw = d.textlength(num, font=F_NUM)
    d.text((x0 + 26 - nw / 2, y0 + 8), num, font=F_NUM, fill=INK)
    d.text((x0 + 58, y0 + 6), text, font=F_TAG, fill="white")
    return frame


def card(title, sub):
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    for (cx, cy, r), c in zip([(1080, 150, 120), (1190, 70, 48), (930, 590, 70), (1170, 520, 95), (120, 610, 42)], PASTEL):
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=c)
    tw = d.textlength(title, font=F_T1)
    d.text(((W - tw) / 2, 270), title, font=F_T1, fill=INK)
    sw = d.textlength(sub, font=F_T2)
    d.text(((W - sw) / 2, 362), sub, font=F_T2, fill=(91, 97, 112))
    label = "자버 인사관리 · 급여명세서"
    pw = d.textlength(label, font=F_NUM)
    d.rounded_rectangle([(W - pw) / 2 - 18, 430, (W + pw) / 2 + 18, 470], radius=20, fill=HR)
    d.text(((W - pw) / 2, 435), label, font=F_NUM, fill=INK)
    return im


# (shot, 초, 시작 (x,y,w), 끝 (x,y,w), 번호, 표시) — video_render.py와 같음
FULL = (0, 0, 1280)
SCENES = [
    ("CARD", 2.5, "Payroll Ledger  →  Pay Statement", "Team You & 1  ·  Jober Track"),
    ("00_empty", 1.5, FULL, FULL, "1", "Upload"),
    ("01_picker", 2.5, FULL, (0, 0, 900), "1", "Upload  ·  6 ledgers"),
    ("02_home_aug", 3.5, FULL, (0, 0, 1000), "2", "Today"),
    ("03_jul_check", 3.5, FULL, (0, 40, 900), "3", "Unknown headers  →  inferred"),
    ("04_aug_check", 2.5, FULL, (0, 60, 960), "4", "1 hold"),
    ("05_aug_review", 7.0, FULL, (20, 770, 1180), "4", "Candidates  +  reasons"),
    ("06_aug_after", 3.0, FULL, (0, 0, 960), "5", "Pick once  →  rule"),
    ("07_sep_check", 3.0, FULL, (0, 40, 1000), "6", "Next month  ·  auto"),
    ("08_nov_check", 3.5, FULL, (0, 120, 1000), "7", "Stray values  →  hold"),
    ("09_dec_review", 7.0, (0, 740, 1280), (0, 1000, 1280), "8", "Two unknown columns"),
    ("10_dec_after", 2.5, FULL, FULL, "8", "Confirmed"),
    ("30_files_origin", 3.0, FULL, (0, 60, 900), "9", "Who made this ledger?"),
    ("32_settings_office", 3.0, FULL, (0, 200, 1000), "9", "Offices  ·  roles"),
    ("34_inquiry_to", 3.5, FULL, (0, 60, 1000), "9", "Ask the right office"),
    ("11b_statement_review", 5.0, (0, 0, 1280), (380, 420, 900), "10", "Statement  ·  legal 6/6"),
    ("12_send", 4.0, FULL, (0, 0, 1000), "11", "Send  ·  history"),
    ("13_home_done", 2.5, FULL, FULL, "11", "Done"),
    ("14_rules", 3.0, FULL, FULL, "12", "Rules"),
    ("15_log", 3.0, FULL, (0, 0, 1000), "12", "Audit log"),
    ("CARD", 2.5, "Payroll Ledger  →  Pay Statement", "Team You & 1  ·  Jober Track"),
]
XF = 8  # crossfade frames


def frames():
    prev = None
    for sc in SCENES:
        n = int(sc[1] * FPS)
        if sc[0] == "CARD":
            base = card(sc[2], sc[3])
            for k in range(n):
                yield base if prev is None or k >= XF else Image.blend(prev, base, (k + 1) / (XF + 1))
            prev = base
            continue
        name, _, a, b, num, text = sc
        pg = page(name)
        hold = int(0.6 * FPS)
        for k in range(n):
            t = 0 if k < hold else min(1.0, (k - hold) / max(1, n - hold - int(0.7 * FPS)))
            e = ease(t)
            x, y, w = (a[i] + (b[i] - a[i]) * e for i in range(3))
            f = tag(view(pg, x, y, w), num, text)
            if prev is not None and k < XF:
                f = Image.blend(prev, f, (k + 1) / (XF + 1))
            yield f
        prev = f


def main(out):
    cmd = [FF, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
           "-i", "-", "-c:v", "libx264", "-preset", "slow", "-crf", "10", "-pix_fmt", "yuv420p", "-movflags", "+faststart", out]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    cnt = 0
    for f in frames():
        p.stdin.write(f.tobytes()); cnt += 1
    p.stdin.close(); p.wait()
    print("frames", cnt, "sec", cnt / FPS, "→", out)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "2026-11-26_데모영상_71초_자버톤.mp4"))
