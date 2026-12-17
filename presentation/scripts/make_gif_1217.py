"""최종 발표(2026-12-17) 움짤: 실제 앱 화면만 천천히 넘긴다. 설명은 슬라이드에 고정해 둔다.
화면은 check_season.py --shots 를 3배 해상도로 찍은 것. 사용: python presentation/scripts/make_gif_1217.py <화면 폴더>"""
import glob, json, os, sys
import numpy as np
from PIL import Image, ImageDraw

SHOTS = sys.argv[1]
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT = os.path.join(ROOT, "presentation", "2026-12-17_최종발표", "움짤")
html = open(glob.glob(os.path.join(ROOT, "outputs", "final", "*2027*.html"))[0], encoding="utf-8").read()
HIT = {s["name"]: s["hit"] for s in json.JSONDecoder().raw_decode(html[html.index("const steps=") + 12:])[0]}
HIT["contacts"] = [33 / 390, 215 / 844, 97 / 390, 43 / 844]
HIT["way"], HIT["ask"] = [138 / 390, 434 / 844, 141 / 390, 44 / 844], [332 / 390, 786 / 844, 46 / 390, 46 / 844]
PW, PH, B = 600, 1298, 16            # 화면 크기와 테두리
HOLD = 2600                          # 화면 하나를 보여 주는 시간(ms)


def phone(name):
    shot = Image.open(glob.glob(os.path.join(SHOTS, f"*-{name}.png"))[0]).convert("RGB").resize((PW, PH), Image.LANCZOS)
    im = Image.new("RGB", (PW + 2 * B, PH + 2 * B), "white")
    ImageDraw.Draw(im).rounded_rectangle((0, 0, im.width - 1, im.height - 1), 84, fill="#111111")
    m = Image.new("L", shot.size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, PW - 1, PH - 1), 70, fill=255)
    im.paste(shot, (B, B), m)
    return im


def mark(im, name, r=0):
    """누르는 단추에 파란 테두리, r을 주면 손가락 자국."""
    if not HIT.get(name):
        return im
    x, y, w, h = HIT[name]
    x0, y0, x1, y1 = B + x * PW, B + y * PH, B + (x + w) * PW, B + (y + h) * PH
    lay = Image.new("RGBA", im.size, (0, 0, 0, 0)); d = ImageDraw.Draw(lay)
    d.rounded_rectangle((x0 - 8, y0 - 8, x1 + 8, y1 + 8), 36, outline=(79, 110, 247, 255), width=7)
    if r:
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(79, 110, 247, 150), outline=(255, 255, 255, 255), width=5)
    return Image.alpha_composite(im.convert("RGBA"), lay).convert("RGB")


def build(out, names):
    raw = [phone(n) for n in names]
    pics = [mark(p, n) if i < len(names) - 1 or n == "contacts" else p for i, (p, n) in enumerate(zip(raw, names))]
    frames, ms = [], []
    for i, (n, im) in enumerate(zip(names, pics)):
        last = i == len(names) - 1
        frames.append(im); ms.append(HOLD + (800 if last else 0))
        if not last and HIT.get(n):
            for r, t in ((44, 150), (30, 300), (44, 120)):
                frames.append(mark(raw[i], n, r)); ms.append(t)
        for a in (.35, .7):
            frames.append(Image.blend(im, pics[(i + 1) % len(pics)], a)); ms.append(100)
    W, H = pics[0].size
    sheet = Image.new("RGB", (W * len(pics), H))
    for i, n in enumerate(names):
        sheet.paste(mark(raw[i], n, 44), (W * i, 0))
    pal = sheet.quantize(255, method=Image.Quantize.MEDIANCUT)
    v = pal.getpalette()[:765] + [255, 255, 255]     # 마지막 색은 순백: 바탕이 슬라이드와 이어지게
    pal.putpalette(v)
    q = []
    for f in frames:
        idx = np.array(f.quantize(palette=pal, dither=Image.Dither.NONE))
        idx[(np.array(f) == 255).all(2)] = 255
        h = Image.fromarray(idx); h.putpalette(v); q.append(h)
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, out + ".gif")
    q[0].save(path, save_all=True, append_images=q[1:], duration=ms, loop=0, optimize=False)
    print(out, len(names), "화면", sum(ms) / 1000, "초", round(os.path.getsize(path) / 1e6, 1), "MB")


build("1_비서", ["way", "uploaded", "jan-review", "jan-send", "ask", "answer"])
build("2_연락", ["mar", "mar-draft", "contacts"])
build("3_이의제기", ["may-notice", "may-dispute", "may-request", "may-fix-send"])
