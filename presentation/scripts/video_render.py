"""짧은 PT용 데모 (약 1분): 실제 앱 캡처 + 확대/이동 + 영어 단계 표시만."""
import os, subprocess, sys
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
SH = os.path.join(HERE, "shots")
FF = r"C:\Users\CJI\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-9.0.2-full_build\bin\ffmpeg.exe"
W, H, FPS = 1280, 720, 30
SEG = r"C:\Windows\Fonts\segoeuib.ttf"
SEGR = r"C:\Windows\Fonts\segoeui.ttf"
F_TAG, F_NUM, F_T1, F_T2 = ImageFont.truetype(SEG, 26), ImageFont.truetype(SEG, 22), ImageFont.truetype(SEG, 56), ImageFont.truetype(SEGR, 26)
BG = (245, 246, 250)
BLUE, NAVY = (0, 82, 204), (18, 32, 72)


def page(name):
    im = Image.open(os.path.join(SH, name + ".png")).convert("RGB")
    w, h = im.size
    px = im.load()
    bottom = h
    for y in range(h - 1, 0, -6):
        row = {px[x, y] for x in range(0, w, 80)}
        if row != {(0, 0, 0)}:
            bottom = y + 1
            break
    canvas = Image.new("RGB", (w, max(bottom, 720) + 400), BG)
    canvas.paste(im.crop((0, 0, w, bottom)), (0, 0))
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
    d.rounded_rectangle([x0, y0, x0 + 58 + tw + 26, y0 + 50], radius=25, fill=(18, 32, 72, 230))
    d.ellipse([x0 + 8, y0 + 7, x0 + 44, y0 + 43], fill=BLUE)
    nw = d.textlength(num, font=F_NUM)
    d.text((x0 + 26 - nw / 2, y0 + 9), num, font=F_NUM, fill="white")
    d.text((x0 + 58, y0 + 7), text, font=F_TAG, fill="white")
    return frame


def card(title, sub):
    im = Image.new("RGB", (W, H), BLUE)
    d = ImageDraw.Draw(im)
    tw = d.textlength(title, font=F_T1)
    d.text(((W - tw) / 2, 290), title, font=F_T1, fill="white")
    sw = d.textlength(sub, font=F_T2)
    d.text(((W - sw) / 2, 380), sub, font=F_T2, fill=(200, 215, 245))
    return im


# (shot, 초, 시작 (x,y,w), 끝 (x,y,w), 번호, 표시)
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
           "-i", "-", "-c:v", "libx264", "-preset", "slow", "-crf", "10", "-pix_fmt", "yuv420p", out]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    cnt = 0
    for f in frames():
        p.stdin.write(f.tobytes()); cnt += 1
    p.stdin.close(); p.wait()
    print("frames", cnt, "sec", cnt / FPS)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "master.mp4"))
