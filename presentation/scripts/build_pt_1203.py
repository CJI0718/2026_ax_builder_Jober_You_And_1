"""2차 발표(2026-12-03) PPT — 9장, 글은 최소. 장면은 실제 앱 캡처본(폰 가운데) + 클릭마다 설명 하나씩.

- 글꼴: 맑은 고딕 (윈도우 기본, 다른 PC에서도 안 깨짐). 자버 느낌은 색(파스텔 원)·검은 알약·둥근 카드로.
- 장면: presentation/2026-12-03_2차발표/캡처/ (capture_pt.py가 실제 앱을 원본 해상도로 찍고 강조 위치를 boxes.json에 저장).
  영상은 발표자가 따라가기 어려워 캡처본으로 바꿈 (영상은 백업 mp4로만). 클릭 등장 효과는 pt_autoplay.ps1이 PowerPoint로 붙인다.
- 숫자 출처: 엔진 전/후 = docs/19 (feat/normalize-v2, 최정일). '후'는 2026-12-03 그 브랜치를 다시 돌려 같은 값 확인.

사용: .venv/Scripts/python.exe presentation/scripts/build_pt_1203.py
"""
import io, os, sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
from pptx import Presentation
from pptx.util import Inches, Pt, Emu
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
import imageio_ffmpeg
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", ".."))
DIR = os.path.join(REPO, "presentation", "2026-12-03_2차발표")
VID = os.path.join(DIR, "영상")
OUT = os.path.join(DIR, "2026-12-03_2차발표_팀유일_raw.pptx")

FONT = "맑은 고딕"
INK, MUTE, LINE = RGBColor(0x11, 0x11, 0x11), RGBColor(0x5B, 0x61, 0x70), RGBColor(0xE6, 0xE7, 0xEB)
HR, LIME, MINT, ORANGE, LAV = (RGBColor(0x96, 0xAF, 0xF9), RGBColor(0xEC, 0xFE, 0x75), RGBColor(0x75, 0xFB, 0xA2),
                               RGBColor(0xF3, 0xAC, 0x6B), RGBColor(0xCE, 0xAD, 0xF9))
GRAYCARD, WHITE = RGBColor(0xF2, 0xF3, 0xF5), RGBColor(0xFF, 0xFF, 0xFF)

prs = Presentation()
prs.slide_width, prs.slide_height = Inches(13.333), Inches(7.5)
BLANK = prs.slide_layouts[6]


def text(sl, x, y, w, h, s, size, bold=False, color=INK, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP):
    tb = sl.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = anchor
    for i, line in enumerate(s.split("\n")):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.line_spacing = 1.15
        r = p.add_run()
        r.text = line
        r.font.name, r.font.size, r.font.bold, r.font.color.rgb = FONT, Pt(size), bold, color
        r._r.get_or_add_rPr().set("lang", "ko-KR")
        ea = r._r.get_or_add_rPr().makeelement("{http://schemas.openxmlformats.org/drawingml/2006/main}ea", {"typeface": FONT})
        r._r.get_or_add_rPr().append(ea)
    return tb


def shape(sl, kind, x, y, w, h, fill, line=None):
    s = sl.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
    s.fill.solid(); s.fill.fore_color.rgb = fill
    if line:
        s.line.color.rgb = line; s.line.width = Pt(1.25)
    else:
        s.line.fill.background()
    s.shadow.inherit = False
    return s


def pill(sl, x, y, w, h, s, size, fill, color=INK, bold=True):
    p = shape(sl, MSO_SHAPE.ROUNDED_RECTANGLE, x, y, w, h, fill)
    p.adjustments[0] = 0.5
    tf = p.text_frame
    tf.margin_left = tf.margin_right = Inches(0.1); tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    para = tf.paragraphs[0]; para.alignment = PP_ALIGN.CENTER
    r = para.add_run(); r.text = s
    r.font.name, r.font.size, r.font.bold, r.font.color.rgb = FONT, Pt(size), bold, color
    return p


def card(sl, x, y, w, h, fill, line=None, radius=0.12):
    c = shape(sl, MSO_SHAPE.ROUNDED_RECTANGLE, x, y, w, h, fill, line)
    c.adjustments[0] = radius
    return c


def circles(sl, spots):
    for (x, y, d), c in spots:
        shape(sl, MSO_SHAPE.OVAL, x, y, d, d, c)


def foot(sl, s, w=12.2):
    text(sl, 0.55, 6.82 if "\n" in s else 7.02, w, 0.5, s, 10.5, color=MUTE)


# ───────── 1. 표지
sl = prs.slides.add_slide(BLANK)
circles(sl, [((9.0, 0.9, 3.4), HR), ((11.6, 0.45, 1.25), LIME), ((8.25, 4.55, 1.6), MINT), ((10.4, 3.95, 2.3), LAV), ((7.55, 6.3, 0.75), ORANGE)])
text(sl, 0.85, 2.35, 7.2, 1.0, "자버 급여명세서", 30, color=MUTE)
text(sl, 0.85, 3.0, 7.4, 1.4, "급여 비서", 66, bold=True)
pill(sl, 0.85, 4.65, 3.15, 0.55, "팀 유일 · 2차 발표", 17, INK, WHITE)
text(sl, 0.85, 5.4, 6, 0.4, "2026. 12. 3.", 15, color=MUTE)

# ───────── 2. 컨셉
sl = prs.slides.add_slide(BLANK)
circles(sl, [((10.3, 0.55, 2.2), HR), ((0.55, 5.6, 1.1), LIME), ((11.75, 5.65, 1.05), MINT), ((1.3, 0.75, 0.6), LAV)])
text(sl, 0.5, 0.95, 12.3, 0.6, "저희 컨셉은", 26, color=MUTE, align=PP_ALIGN.CENTER)
text(sl, 0.5, 1.55, 12.3, 2.2, "비서", 130, bold=True, align=PP_ALIGN.CENTER)
text(sl, 0.5, 3.85, 12.3, 0.7, "사장님 폰 속 급여 비서", 30, align=PP_ALIGN.CENTER)
steps = [("받고", HR), ("읽고", LIME), ("묻고", LAV), ("사람이 보낸다", MINT)]
ws = [1.45, 1.45, 1.45, 2.55]
gap, aw = 0.25, 0.35
total = sum(ws) + gap * 6 + aw * 3
x = (13.333 - total) / 2
for i, ((s, c), w) in enumerate(zip(steps, ws)):
    pill(sl, x, 5.0, w, 0.72, s, 22, c)
    x += w + gap
    if i < 3:
        text(sl, x, 5.06, aw, 0.6, "→", 22, color=MUTE, align=PP_ALIGN.CENTER); x += aw + gap

# ───────── 3~7. 장면 (캡처본 · 폰 가운데 · 클릭하면 설명이 하나씩)
# 좌표는 1920×1080 화면 기준 px로 잡고 인치로 바꾼다 (1in = 144px). 글자 크기 pt = px × 0.5
import json
from PIL import ImageDraw as _D, ImageFilter as _F
from pptx.enum.shapes import MSO_CONNECTOR
from pptx.oxml.ns import qn

CAP = os.path.join(DIR, "캡처")
BOXES = json.load(open(os.path.join(CAP, "boxes.json"), encoding="utf-8"))
BLUE = RGBColor(0x4F, 0x6E, 0xF7)


def I(px):
    return Inches(px / 144)


def phone_png(name, ph_px):
    """캡처(390×844 css, 3배) + 검은 테두리 → 투명 바탕 PNG. 슬라이드에서 ph_px 높이로 쓴다."""
    scr = Image.open(os.path.join(CAP, name + ".png")).convert("RGB")
    sw, sh = scr.size                      # 1170 × 2532
    bez = int(sw * 16 / 457)
    W, H = sw + 2 * bez, sh + 2 * bez
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = _D.Draw(im)
    d.rounded_rectangle([0, 0, W - 1, H - 1], radius=int(W * 0.15), fill=(17, 17, 17, 255))
    m = Image.new("L", (sw, sh), 0)
    _D.Draw(m).rounded_rectangle([0, 0, sw, sh], radius=int(sw * 0.125), fill=255)
    im.paste(scr, (bez, bez), m)
    p = os.path.join(CAP, "_phone_" + name + ".png")
    im.save(p)
    return p, bez / sw


def add_phone(sl, name, x, y, ph):
    """화면 높이 ph px로 폰을 놓는다. (화면 왼쪽 위 x,y px · 화면 폭 pw px · css→px 배율) 반환."""
    p, bz = phone_png(name, ph)
    pw = ph * 390 / 844
    b = pw * bz
    sl.shapes.add_picture(p, I(x - b), I(y - b), I(pw + 2 * b), I(ph + 2 * b))
    return x, y, pw, pw / 390


def rect(sl, x0, y0, x1, y1, name):
    s = sl.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, I(x0), I(y0), I(x1 - x0), I(y1 - y0))
    s.adjustments[0] = min(0.5, 18 / max(1, min(x1 - x0, y1 - y0)))
    s.fill.background(); s.line.color.rgb = BLUE; s.line.width = Pt(3.5); s.shadow.inherit = False
    s.name = name
    return s


def line(sl, x0, y0, x1, y1, name, arrow=False, w=2.25):
    c = sl.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, I(x0), I(y0), I(x1), I(y1))
    c.line.color.rgb = BLUE; c.line.width = Pt(w); c.name = name
    if arrow:
        ln = c.line._get_or_add_ln()
        ln.append(ln.makeelement(qn("a:tailEnd"), {"type": "triangle", "w": "med", "len": "med"}))
    return c


def bubble(sl, x, y, w, h, n, head, body, col, tag):
    c = card(sl, x / 144, y / 144, w / 144, h / 144, col, radius=0.14); c.name = tag + "_card"
    o = shape(sl, MSO_SHAPE.OVAL, (x + 24) / 144, (y + 24) / 144, 48 / 144, 48 / 144, INK); o.name = tag + "_num"
    t = text(sl, (x + 24) / 144, (y + 24) / 144, 48 / 144, 48 / 144, n, 13, bold=True, color=WHITE, align=PP_ALIGN.CENTER,
             anchor=MSO_ANCHOR.MIDDLE); t.name = tag + "_numt"
    t = text(sl, (x + 90) / 144, (y + 26) / 144, (w - 110) / 144, 50 / 144, head, 17, bold=True); t.name = tag + "_head"
    t = text(sl, (x + 28) / 144, (y + 92) / 144, (w - 50) / 144, (h - 100) / 144, body, 13.5); t.name = tag + "_body"


def progress_v(sl, cur):
    for i, nm in enumerate(NAMES):
        y = 70 + i * 58
        if i == cur:
            pill(sl, 70 / 144, y / 144, 260 / 144, 44 / 144, f"{i + 1}  {nm}", 11, INK, WHITE)
        else:
            pill(sl, 70 / 144, y / 144, 260 / 144, 44 / 144, f"{i + 1}  {nm}", 11, GRAYCARD, MUTE, bold=False)


def scene_left(sl, cur, num, title, sub, color):
    progress_v(sl, cur)
    shape(sl, MSO_SHAPE.OVAL, 70 / 144, 380 / 144, 100 / 144, 100 / 144, color)
    text(sl, 70 / 144, 380 / 144, 100 / 144, 100 / 144, num, 28, bold=True, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    text(sl, 70 / 144, 505 / 144, 420 / 144, 170 / 144, title, 27, bold=True)
    text(sl, 70 / 144, 690 / 144, 430 / 144, 220 / 144, sub, 20, bold=True, color=INK)


FOOT = "실제 앱 화면 · 가상 데이터(데모카페) · 메일·알림톡은 모의"
NAMES = ["초기 설정", "평소 화면", "이의제기", "평소와 다를 때"]


def single(cur, num, title, sub, color, shot, calls):
    """폰 한 대 가운데 + 오른쪽 설명(클릭마다 하나씩: 강조 상자 + 선 + 설명 카드)."""
    sl = prs.slides.add_slide(BLANK)
    scene_left(sl, cur, num, title, sub, color)
    PH = 990
    PW = PH * 390 / 844
    px, py = (1920 - PW) / 2, (1080 - PH) / 2
    add_phone(sl, shot, px, py, PH)
    k = PW / 390
    cx = px + PW + 16 + 110
    CW, CH, GAPY = 540, 200, 34
    n = len(calls)
    ys = []
    for key, *_ in calls:
        b = BOXES[shot][key]
        ys.append(py + (b[1] + b[3]) / 2 * k - CH / 2)
    # 겹치지 않게 아래로 밀고, 화면 밖이면 위로 당김
    for i in range(1, n):
        ys[i] = max(ys[i], ys[i - 1] + CH + GAPY)
    over = ys[-1] + CH - 1040
    if over > 0:
        ys = [y - over for y in ys]
    ys[0] = max(ys[0], 40)
    for i in range(1, n):
        ys[i] = max(ys[i], ys[i - 1] + CH + GAPY)
    for i, ((key, head, body, col), y) in enumerate(zip(calls, ys)):
        tag = f"c{i + 1}"
        b = BOXES[shot][key]
        x0, y0, x1, y1 = px + (b[0] - 4) * k, py + (b[1] - 4) * k, px + (b[2] + 4) * k, py + (b[3] + 4) * k
        rect(sl, x0, y0, x1, y1, tag + "_box")
        my = (y0 + y1) / 2
        line(sl, x1, my, cx, y + CH / 2, tag + "_line")
        d = shape(sl, MSO_SHAPE.OVAL, (x1 - 8) / 144, (my - 8) / 144, 16 / 144, 16 / 144, BLUE); d.name = tag + "_dot"
        bubble(sl, cx, y, CW, CH, str(i + 1), head, body, col, tag)
    foot(sl, FOOT, w=5)
    return sl


def two(cur, num, title, left_shot, right_shot, lkey, rkey, lcall, rcall, mid, labels=(("직원 폰", None), ("담당자 폰", None)), tcolor=None):
    """직원 폰 + 담당자 폰 가운데 나란히. 클릭 1 = 직원 쪽, 클릭 2 = 화살표 + 담당자 쪽."""
    sl = prs.slides.add_slide(BLANK)
    x = 70
    for i, nm in enumerate(NAMES):
        w = 200 if i < 3 else 240
        if i == cur:
            pill(sl, x / 144, 34 / 144, w / 144, 44 / 144, f"{i + 1}  {nm}", 10, INK, WHITE)
        else:
            pill(sl, x / 144, 34 / 144, w / 144, 44 / 144, f"{i + 1}  {nm}", 10, GRAYCARD, MUTE, bold=False)
        x += w + 12
    shape(sl, MSO_SHAPE.OVAL, 70 / 144, 104 / 144, 64 / 144, 64 / 144, tcolor or LAV)
    text(sl, 70 / 144, 104 / 144, 64 / 144, 64 / 144, num, 19, bold=True, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    text(sl, 152 / 144, 108 / 144, 700 / 144, 60 / 144, title, 19, bold=True)
    PH, TOPY, GAP = 850, 200, 270
    PW = PH * 390 / 844
    x1 = (1920 - (2 * PW + GAP)) / 2
    x2 = x1 + PW + GAP
    k = PW / 390
    (l1, c1), (l2, c2) = labels
    for xx, shot, lab, lc in ((x1, left_shot, l1, c1 or LIME), (x2, right_shot, l2, c2 or HR)):
        add_phone(sl, shot, xx, TOPY, PH)
        pw_ = max(170, 34 * len(lab) + 50)
        pill(sl, (xx + PW / 2 - pw_ / 2) / 144, (TOPY - 75) / 144, pw_ / 144, 46 / 144, lab, 13, lc)

    def bx(xx, shot, key):
        b = BOXES[shot][key]
        return xx + (b[0] - 4) * k, TOPY + (b[1] - 4) * k, xx + (b[2] + 4) * k, TOPY + (b[3] + 4) * k
    bE, bM = bx(x1, left_shot, lkey), bx(x2, right_shot, rkey)
    rect(sl, *bE, "c1_box")
    bubble(sl, x1 - 15 - 400, 420, 370, 240, "1", lcall[0], lcall[1], LIME, "c1")
    rect(sl, *bM, "c2_box")
    ay = (bM[1] + bM[3]) / 2
    line(sl, bE[2] + 20, ay, bM[0] - 8, ay, "c2_line", arrow=True, w=4)
    p = pill(sl, ((bE[2] + bM[0]) / 2 - 120) / 144, ((ay + 18) if ay < TOPY + 150 else (ay - 66)) / 144, 240 / 144, 44 / 144, mid, 12, BLUE, WHITE)
    p.name = "c2_mid"
    bubble(sl, x2 + PW + 15 + 30, 420, 370, 240, "2", rcall[0], rcall[1], HR, "c2")
    text(sl, (x1 - 415) / 144, 690 / 144, 380 / 144, 60 / 144, "실제 앱 화면 · 가상 데이터(데모카페)\n알림톡은 모의", 9.5, color=MUTE)
    return sl


TX = BOXES.get("_texts", {})
RED = RGBColor(0xE5, 0x48, 0x4D)


def video_slide(cur, num, title, sub, color, vname, head, body, bcol):
    """폰 가운데에 짧은 시연 영상(자동 재생·반복). 테두리는 검은 둥근 사각형."""
    sl = prs.slides.add_slide(BLANK)
    scene_left(sl, cur, num, title, sub, color)
    PH = 990
    PW = PH * 390 / 844
    px, py = (1920 - PW) / 2, (1080 - PH) / 2
    b = PW * 16 / 457
    fr = shape(sl, MSO_SHAPE.ROUNDED_RECTANGLE, (px - b) / 144, (py - b) / 144, (PW + 2 * b) / 144, (PH + 2 * b) / 144, INK)
    fr.adjustments[0] = 0.07
    vp = os.path.join(CAP, vname + ".mp4")
    mv = sl.shapes.add_movie(vp, I(px), I(py), I(PW), I(PH), poster_frame_image=os.path.join(CAP, vname + "_poster.png"),
                             mime_type="video/mp4")
    mv.name = "영상_" + vname
    bubble(sl, px + PW + 126, 400, 540, 230, "▶", head, body, bcol, "v")
    foot(sl, FOOT, w=5)


def strike_slide(cur, num, title, sub, color, shot):
    """수정본 비교 화면 + 오른쪽에서 '원래 금액을 지우고 → 새 금액'. 숫자는 앱 화면 글자(boxes.json _texts)."""
    sl = prs.slides.add_slide(BLANK)
    scene_left(sl, cur, num, title, sub, color)
    t = TX["3e"]
    PH = 990
    PW = PH * 390 / 844
    px, py = (1920 - PW) / 2, (1080 - PH) / 2
    add_phone(sl, shot, px, py, PH)
    k = PW / 390
    cx, CW = px + PW + 126, 560

    def box(key):
        b = BOXES[shot][key]
        return px + (b[0] - 4) * k, py + (b[1] - 4) * k, px + (b[2] + 4) * k, py + (b[3] + 4) * k
    # 클릭 1: 이의제기 건 + 원래 금액
    x0, y0, x1, y1 = box("dispute")
    rect(sl, x0, y0, x1, y1, "c1_box")
    CY, CH = 150, 470
    line(sl, x1, (y0 + y1) / 2, cx, CY + 120, "c1_line")
    c = card(sl, cx / 144, CY / 144, CW / 144, CH / 144, ORANGE, radius=0.1); c.name = "c1_card"
    tt = text(sl, (cx + 36) / 144, (CY + 30) / 144, (CW - 60) / 144, 60 / 144, "직원 이의제기 · " + t["who"], 17, bold=True); tt.name = "c1_head"
    tt = text(sl, (cx + 36) / 144, (CY + 95) / 144, 200 / 144, 40 / 144, "원래", 13, color=MUTE); tt.name = "c1_l1"
    tt = text(sl, (cx + 36) / 144, (CY + 125) / 144, (CW - 60) / 144, 100 / 144, t["old"], 38, bold=True, color=MUTE); tt.name = "c1_old"
    # 클릭 2: 원래 금액에 줄 긋기 → 새 금액
    sw = 30 + len(t["old"]) * 41
    ln = line(sl, cx + 30, CY + 178, cx + 36 + sw, CY + 178, "c2_wipe", w=7); ln.line.color.rgb = RED
    tt = text(sl, (cx + 36) / 144, (CY + 250) / 144, 300 / 144, 40 / 144, "↓ 수정본", 13, bold=True); tt.name = "c2_after_l2"
    tt = text(sl, (cx + 36) / 144, (CY + 282) / 144, (CW - 40) / 144, 100 / 144, t["new"], 38, bold=True); tt.name = "c2_after_new"
    tt = text(sl, (cx + 36) / 144, (CY + 395) / 144, (CW - 60) / 144, 50 / 144, t["src"].strip("[]") + "에서 읽은 값", 12, color=MUTE)
    tt.name = "c2_src"
    # 클릭 3: 원본 한 줄
    x0, y0, x1, y1 = box("row")
    rect(sl, x0, y0, x1, y1, "c3_box")
    line(sl, x1, (y0 + y1) / 2, cx, 820, "c3_line")
    bubble(sl, cx, 700, CW, 220, "3", "원본 한 줄 그대로", "바뀐 칸에 테두리 —\n담당자가 눈으로 확인해요", HR, "c3")
    foot(sl, FOOT, w=5)


single(0, "1", "초기 설정", "처음 한 번만\n채팅으로 하나씩", HR, "1_초기설정", [
    ("q", "비서가 하나씩 물어요", "메일에서 급여대장 보내는\n사무소를 찾아 확인해요", HR),
    ("chips", "버튼만 누르면 끝", "메일 → 사무소 → 직원 연락처\n→ 보내는 규칙", LIME)])
single(1, "2", "평소 화면", "채팅이 아니라\n카드로 본다", LIME, "2_평소화면", [
    ("hero", "이번 달 카드", "금액·인원·언제 나가는지\n보내기는 사람이 눌러요", LIME),
    ("bar", "막히면 말로", "아래 채팅·음성 칸은\n어느 화면에서나 늘 있어요", MINT)])
_m = BOXES["2c_메뉴"]; _m["both"] = [min(_m["btn"][0], _m["item"][0]), _m["btn"][1], max(_m["btn"][2], _m["item"][2]), _m["item"][3]]
two(1, "2", "필요하면 채팅으로", "2c_메뉴", "2d_대화기록", "both", "head",
    ("오른쪽 위 메뉴", "≡ 를 누르면\n'대화 기록'이 있어요"),
    ("채팅으로 보기", "비서와 주고받은 말을\n채팅처럼 모아 보고,\n이어서 말할 수 있어요"), "대화 기록",
    labels=(("메뉴 열기", LIME), ("채팅으로 보기", HR)), tcolor=LIME)
video_slide(1, "2", "평소 화면", "지난 달 카드를\n누르면 그 달로", LIME, "2b_지난달카드",
            "달마다 쌓이는 카드", "지난 달 카드를 누르면\n그 달 금액·발송을 크게 봐요", LIME)
two(2, "3", "이의제기가 왔을 때", "3a_직원_이의제기", "3b_담당자_이의제기카드", "ask", "card",
    ("직원이 문의", "명세서에서\n'이상해요'를 누르고\n유형·한 줄만 적어요"),
    ("담당자가 받음", "세무사에게 물을지는\n담당자가 정하고,\n메일은 비서가 초안"), "담당자에게만")
single(2, "3", "이의제기가\n왔을 때", "세무사가 고친\n수정본이 오면", LAV, "3d_수정본카드", [
    ("hero", "바뀐 직원만 정정본", "수정본이 와서\n1명만 정정본을 준비했어요", ORANGE),
    ("card", "이의제기 건의 결과", f"{TX['3e']['who']} {TX['3e']['old']} → {TX['3e']['new']}\n원본 칸 위치까지 함께", HR)])
strike_slide(2, "3", "이의제기가\n왔을 때", "원래 숫자와\n나란히 비교", LAV, "3e_수정본비교")
single(3, "4", "평소와\n다른 파일", "보내기 전에\n먼저 묻는다", MINT, "4_평소와다른파일", [
    ("q", "지난달엔 없던 항목", "보내기 전에\n먼저 물어요", LAV),
    ("chips", "사실로 고르기", "매달 주는 고정 수당인지,\n남은 연차를 돈으로 준 건지", LIME),
    ("why", "⚖️ 왜 묻나요?", "임금명세서에 적어야 하는\n근거를 같이 보여 줘요", MINT)])


# ───────── 엔진 전/후
sl = prs.slides.add_slide(BLANK)
text(sl, 0.6, 0.45, 12, 0.8, "읽는 엔진, 무엇이 달라졌나", 32, bold=True)
text(sl, 0.6, 1.2, 12, 0.5, "금액은 원본 칸에서만 읽고, 애매하면 확정하지 않는다 — 원칙은 그대로", 16, color=MUTE)
text(sl, 0.75, 1.85, 4.6, 0.4, "전 (중간 발표)", 15, bold=True, color=MUTE)
text(sl, 7.0, 1.85, 5.6, 0.4, "지금", 15, bold=True)
ROWS = [
    ("읽는 파일", "엑셀 · CSV · PDF", "+ 한글 · 워드 · 사진 · 스캔 PDF", 22),
    ("처음 보는 양식 54개 중\n못 읽은 파일", "25개", "0개", 40),
    ("'천원' 단위 함정", "16억 원대로\n잘못 확정", "멈추고 묻기", 26),
]
y = 2.3
for lab, before, after, size in ROWS:
    card(sl, 0.6, y, 5.25, 1.18, GRAYCARD)
    text(sl, 0.85, y + 0.12, 2.3, 0.95, lab, 13.5, color=MUTE, anchor=MSO_ANCHOR.MIDDLE)
    text(sl, 3.0, y + 0.08, 2.7, 1.02, before, size if size > 30 else 17, bold=size > 30, color=MUTE, anchor=MSO_ANCHOR.MIDDLE)
    text(sl, 6.0, y + 0.2, 0.8, 0.8, "→", 30, bold=True, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    card(sl, 6.95, y, 5.8, 1.18, HR if size == 40 else (LIME if size == 22 else MINT))
    text(sl, 7.25, y + 0.08, 5.3, 1.02, after, size, bold=True, anchor=MSO_ANCHOR.MIDDLE)
    y += 1.38
pill(sl, 3.85, 6.42, 5.65, 0.56, "처음 보는 양식·형식 61개 전체 · 틀린 확정 0건", 16, INK, WHITE)
foot(sl, "출처: docs/19 입력정규화 개선 정리 (feat/normalize-v2, 최정일) · 전 = 중간 발표 코드로 측정 · 지금 = 12/3 다시 돌려 같은 값 확인")

# ───────── 남은 과제
sl = prs.slides.add_slide(BLANK)
text(sl, 0.6, 0.45, 12, 0.8, "최종까지 남은 과제", 32, bold=True)
text(sl, 0.6, 1.2, 12, 0.5, "지금은 시연까지 — 실제로 쓰려면", 16, color=MUTE)
for i, (col, head, now, todo) in enumerate([
        (HR, "메일 자동 연동", "지금은 시연용 모의 연결",
         "네이버(IMAP)·Gmail 실제 연결\n등록한 사무소 메일의 첨부만 읽기\n비밀번호 보관·구글 심사 확인"),
        (LIME, "평소와 다른 파일의 선택지", "지금은 데모 파일에서 나온 경우만",
         "실제 급여대장으로 경우 모으기\n선택지는 '무슨 돈인지' 사실만 묻기\n모르면 '작성처에 물어보기' → 확정 안 함")]):
    x = 0.6 + i * 6.15
    card(sl, x, 2.0, 5.95, 3.55, col)
    text(sl, x + 0.4, 2.3, 5.2, 0.6, head, 24, bold=True)
    pill(sl, x + 0.4, 3.1, 4.2, 0.5, now, 14, WHITE, MUTE, bold=False)
    text(sl, x + 0.4, 3.85, 5.3, 1.6, todo, 19)

# ───────── 질문
sl = prs.slides.add_slide(BLANK)
circles(sl, [((10.6, 0.5, 1.9), LAV), ((10.9, 5.9, 1.0), MINT), ((12.15, 5.45, 0.65), LIME)])
text(sl, 0.9, 1.0, 11.5, 0.5, "대표님께 여쭙고 싶은 것", 20, color=MUTE)
text(sl, 0.9, 1.6, 11.5, 1.9, "어디까지 묻고,\n어디부터 맡길까?", 50, bold=True)
card(sl, 0.9, 4.0, 11.5, 1.45, GRAYCARD)
text(sl, 1.25, 4.1, 10.9, 1.25, "평소와 다른 게 없으면 바로 보내도 될까요,\n그래도 사람이 한 번 보고 누르게 할까요?", 22, anchor=MSO_ANCHOR.MIDDLE)
text(sl, 0.9, 6.15, 11.5, 0.6, "감사합니다 · 팀 유일", 18, bold=True, color=MUTE)

prs.save(OUT)
print("saved", OUT)
