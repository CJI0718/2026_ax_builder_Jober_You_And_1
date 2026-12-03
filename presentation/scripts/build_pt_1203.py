"""2차 발표(2026-12-03) PPT — 8장, 글은 최소, 시연 영상 4편을 파일 안에 넣는다.

- 글꼴: 맑은 고딕 (윈도우 기본, 다른 PC에서도 안 깨짐). 자버 느낌은 색(파스텔 원)·검은 알약·둥근 카드로.
- 영상: presentation/2026-12-03_2차발표/영상/*.mp4 를 슬라이드에 임베드 (링크 아님 → PPT 하나만 옮기면 됨).
  자동 재생·끝나면 마지막 장면에서 멈춤은 PowerPoint로 열어 설정한다 (pt_autoplay.ps1).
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

# ───────── 3~6. 장면 4개
SCENES = [
    ("1", "초기 설정", "처음 한 번, 채팅으로", "메일 연결 → 사무소 → 직원 연락처 → 보내는 규칙", "1_초기설정.mp4", HR),
    ("2", "평소 화면", "카드만 누르면 끝", "막히면 아래 채팅·음성으로\n보내기는 사람이 누른다", "2_평소화면.mp4", LIME),
    ("3", "이의제기가 왔을 때", "직원 문의는\n담당자에게만", "세무사 메일은 비서가 원본 금액 붙여 초안\n수정본이 오면 비교 → 바뀐 직원만 정정본", "3_이의제기_수정본.mp4", LAV),
    ("4", "평소와 다른 파일", "다르면 보내기 전에\n먼저 묻는다", "새 항목·금액 변화 → 사실로 묻고\n⚖️ 왜 묻는지 근거도 같이", "4_평소와다른파일.mp4", MINT),
]
NAMES = ["초기 설정", "평소 화면", "이의제기", "평소와 다를 때"]


def poster(path):
    rd = imageio_ffmpeg.read_frames(path)
    meta = next(rd)
    for i, fr in enumerate(rd):          # 2.5초 화면 (첫 화면은 아직 빈 폰일 수 있음)
        if i >= 62:
            break
    im = Image.frombytes("RGB", meta["size"], fr)
    p = path[:-4] + "_poster.png"
    im.save(p)
    return p, meta["size"]


VIDEO_SHAPES = []
for idx, (num, title, key, sub, fname, color) in enumerate(SCENES):
    sl = prs.slides.add_slide(BLANK)
    # 진행 표시
    x = 0.55
    for i, nm in enumerate(NAMES):
        w = 1.95 if i != 3 else 2.35
        if i == idx:
            pill(sl, x, 0.32, w, 0.46, f"{i + 1}  {nm}", 13.5, INK, WHITE)
        else:
            pill(sl, x, 0.32, w, 0.46, f"{i + 1}  {nm}", 13.5, GRAYCARD, MUTE, bold=False)
        x += w + 0.14
    # 왼쪽 글
    shape(sl, MSO_SHAPE.OVAL, 0.6, 1.55, 0.95, 0.95, color)
    text(sl, 0.6, 1.55, 0.95, 0.95, num, 34, bold=True, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE)
    text(sl, 1.8, 1.62, 5.2, 0.8, title, 30, bold=True)
    text(sl, 0.6, 2.95, 6.2, 1.9, key, 38, bold=True)
    text(sl, 0.6, 4.75 if "\n" in key else 4.0, 6.2, 1.4, sub, 17, color=MUTE)
    # 오른쪽 영상
    vp = os.path.join(VID, fname)
    pp, (vw, vh) = poster(vp)
    h = 6.25
    w = h * vw / vh
    left = 13.333 - 0.35 - w
    foot(sl, "시연: 가상 데이터(데모카페) · 메일 연결·알림톡·메일 발송은 모의\n실제 앱 화면을 녹화", w=left - 0.7)
    mv = sl.shapes.add_movie(vp, Inches(left), Inches(0.95), Inches(w), Inches(h), poster_frame_image=pp, mime_type="video/mp4")
    mv.name = f"시연영상{num}"
    VIDEO_SHAPES.append((prs.slides.index(sl) + 1, mv.name))

# ───────── 7. 엔진 전/후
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

# ───────── 8. 질문
sl = prs.slides.add_slide(BLANK)
circles(sl, [((10.6, 0.5, 1.9), LAV), ((10.9, 5.9, 1.0), MINT), ((12.15, 5.45, 0.65), LIME)])
text(sl, 0.9, 1.0, 11.5, 0.5, "대표님께 여쭙고 싶은 것", 20, color=MUTE)
text(sl, 0.9, 1.6, 11.5, 1.9, "어디까지 묻고,\n어디부터 맡길까?", 50, bold=True)
card(sl, 0.9, 4.0, 11.5, 1.45, GRAYCARD)
text(sl, 1.25, 4.1, 10.9, 1.25, "평소와 다른 게 없으면 바로 보내도 될까요,\n그래도 사람이 한 번 보고 누르게 할까요?", 22, anchor=MSO_ANCHOR.MIDDLE)
text(sl, 0.9, 6.15, 11.5, 0.6, "감사합니다 · 팀 유일", 18, bold=True, color=MUTE)

prs.save(OUT)
print("saved", OUT)
for n, nm in VIDEO_SHAPES:
    print("video", n, nm)
