"""서울시립대 세무학과 템플릿 → 자버 중간 PT 초안 (이미지 위주, 영어 최소)."""
import copy, os, subprocess
from PIL import Image
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_LEGEND_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt, Emu

HERE = os.path.dirname(os.path.abspath(__file__))
V3 = os.path.join(HERE, "..", "video3", "shots")
IMG = os.path.join(HERE, "img")
VIDEO = r"C:\Users\CJI\Desktop\데모영상_PT_짧은버전.mp4"
FF = r"C:\Users\CJI\AppData\Local\Microsoft\WinGet\Packages\Gyan.FFmpeg_Microsoft.Winget.Source_8wekyb3d8bbwe\ffmpeg-9.0.2-full_build\bin\ffmpeg.exe"
OUT = os.path.join(HERE, "jober_midterm.pptx")

BLUE, DARK, GREY = RGBColor(0x00, 0x5E, 0xB8), RGBColor(0x20, 0x2B, 0x36), RGBColor(0x61, 0x71, 0x82)
LIGHT, LINE = RGBColor(0xEA, 0xF2, 0xFB), RGBColor(0xD6, 0xDC, 0xE4)
ORANGE, ORANGE_BG = RGBColor(0xC2, 0x41, 0x0C), RGBColor(0xFF, 0xF1, 0xE6)
GREEN, GREEN_BG = RGBColor(0x15, 0x80, 0x3D), RGBColor(0xE7, 0xF6, 0xEC)
WHITE, NAVY = RGBColor(0xFF, 0xFF, 0xFF), RGBColor(0x0B, 0x2A, 0x4F)
FONT, MONO = "Noto Sans KR", "Consolas"
N_TOTAL = 11


# ───────────────────────── 이미지 준비
def crop(src, box, name, w=None):
    im = Image.open(src).convert("RGB").crop(box)
    if w:
        im = im.resize((w, int(im.size[1] * w / im.size[0])), Image.LANCZOS)
    p = os.path.join(IMG, name + ".png")
    im.save(p)
    return p


def prep():
    S = lambda n: os.path.join(V3, n + ".png")
    ui = {}
    for key, shot in [("home", "02_home_aug"), ("files", "30_files_origin"), ("check", "04_aug_check"),
                      ("review", "05_aug_review"), ("statement", "11b_statement_review"), ("send", "12_send"),
                      ("offices", "32_settings_office"), ("request", "34_inquiry_to")]:
        ui[key] = crop(S(shot), (0, 0, 1280, 720), "ui_" + key, 960)
    d = {
        "cand": crop(S("05_aug_review"), (14, 784, 1266, 1160), "dir_cand"),
        "sum": crop(S("05_aug_review"), (640, 470, 1266, 735), "dir_sum"),
        "infer": crop(S("03_jul_check"), (0, 80, 1280, 470), "dir_infer"),
        "rules": crop(S("14_rules"), (0, 60, 1280, 420), "dir_rules"),
        "home_done": crop(S("13_home_done"), (0, 0, 1280, 720), "ctx_home", 960),
        "stmt": crop(S("11_statement"), (380, 60, 900, 760), "ctx_stmt"),
    }
    poster = os.path.join(IMG, "poster.png")
    subprocess.run([FF, "-loglevel", "error", "-y", "-ss", "21.5", "-i", VIDEO, "-frames:v", "1", poster], check=True)
    return ui, d, poster


# ───────────────────────── 도형 도우미
def _font(run, size, bold=False, color=DARK, font=FONT):
    run.font.size = Pt(size); run.font.bold = bold; run.font.color.rgb = color; run.font.name = font
    rPr = run._r.get_or_add_rPr()
    for tag in ("a:ea", "a:cs"):
        el = rPr.find(qn(tag))
        if el is None:
            el = rPr.makeelement(qn(tag), {}); rPr.append(el)
        el.set("typeface", font)


def text(slide, x, y, w, h, s, size=16, bold=False, color=DARK, align=PP_ALIGN.LEFT, font=FONT,
         anchor=MSO_ANCHOR.TOP, name=None):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame; tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = anchor
    for i, line in enumerate(s.split("\n")):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        r = p.add_run(); r.text = line
        _font(r, size, bold, color, font)
    if name:
        tb.name = name
    return tb


def box(slide, x, y, w, h, fill=LIGHT, line=None, radius=0.12, shape=MSO_SHAPE.ROUNDED_RECTANGLE, name=None):
    s = slide.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    if shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        s.adjustments[0] = radius
    s.fill.solid(); s.fill.fore_color.rgb = fill
    if line is None:
        s.line.fill.background()
    else:
        s.line.color.rgb = line; s.line.width = Pt(1.25)
    s.shadow.inherit = False
    if name:
        s.name = name
    return s


def label_box(slide, x, y, w, h, s, size=18, fill=LIGHT, color=BLUE, bold=True, line=None, align=PP_ALIGN.CENTER,
              font=FONT, radius=0.2):
    b = box(slide, x, y, w, h, fill, line, radius)
    tf = b.text_frame; tf.word_wrap = True
    tf.margin_left = tf.margin_right = Inches(0.12); tf.margin_top = tf.margin_bottom = Inches(0.04)
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    for i, line_s in enumerate(s.split("\n")):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        r = p.add_run(); r.text = line_s
        _font(r, size, bold, color, font)
    return b


def arrow(slide, x, y, w=0.5, h=0.38, color=BLUE, shape=MSO_SHAPE.RIGHT_ARROW):
    a = slide.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    a.fill.solid(); a.fill.fore_color.rgb = color; a.line.fill.background(); a.shadow.inherit = False
    return a


def pic(slide, path, x, y, w=None, h=None, border=True):
    kw = {}
    if w: kw["width"] = Inches(w)
    if h: kw["height"] = Inches(h)
    p = slide.shapes.add_picture(path, Inches(x), Inches(y), **kw)
    if border:
        p.line.color.rgb = LINE; p.line.width = Pt(1)
    return p


def badge(slide, x, y, s, d=0.5, fill=BLUE, color=WHITE, size=16):
    c = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(d), Inches(d))
    c.fill.solid(); c.fill.fore_color.rgb = fill; c.line.fill.background(); c.shadow.inherit = False
    tf = c.text_frame; tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]; p.alignment = PP_ALIGN.CENTER
    r = p.add_run(); r.text = s; _font(r, size, True, color)
    return c


# ───────────────────────── 템플릿 틀
def set_runs(shape, s):
    """첫 문단 첫 run 서식을 살려 글자만 바꾼다 (여러 줄은 문단 복제)."""
    tf = shape.text_frame
    p0 = tf.paragraphs[0]
    r0 = copy.deepcopy(p0.runs[0]._r)
    for p in list(tf.paragraphs)[1:]:
        p._p.getparent().remove(p._p)
    for r in list(p0.runs):
        r._r.getparent().remove(r._r)
    lines = s.split("\n")
    p0._p.append(copy.deepcopy(r0)); p0.runs[0].text = lines[0]
    for line in lines[1:]:
        np_ = copy.deepcopy(p0._p); tf._txBody.append(np_)
        tf.paragraphs[-1].runs[0].text = line


KEEP = {"Group 2", "AutoShape 6", "Group 13", "TextBox 16", "TextBox 17", "TextBox 19", "TextBox 20"}


def frame(slide, no, kicker, title):
    for sh in list(slide.shapes):
        if sh.name not in KEEP:
            sh._element.getparent().remove(sh._element)
    t = slide._element.find(qn("p:timing"))
    if t is not None:
        slide._element.remove(t)
    for sh in slide.shapes:
        if sh.name == "TextBox 16": set_runs(sh, kicker)
        if sh.name == "TextBox 17": set_runs(sh, title)
        if sh.name == "TextBox 20": set_runs(sh, f"{no:02d} / {N_TOTAL}")


def notes(slide, s):
    slide.notes_slide.notes_text_frame.text = s


# ───────────────────────── 슬라이드
def s_cover(sl):
    for sh in sl.shapes:
        if not sh.has_text_frame:
            continue
        t = sh.text_frame.text
        if t.startswith("부가가치세"): set_runs(sh, "AX Builder  ·  Jober Track")
        elif t.startswith("소규모"): set_runs(sh, "Payroll Ledger → Pay Statement")
        elif t == "지도교수": set_runs(sh, "Team")
        elif t == "박훈": set_runs(sh, "You & 1  (자버-01)")
        elif t == "연구팀": set_runs(sh, "Members")
        elif t.startswith("이성훈"): set_runs(sh, "최정일  ·  전유정")
        elif t.startswith("서울시립대학교"): set_runs(sh, "University of Seoul  ·  Taxation")
        elif t.startswith("01 /"): set_runs(sh, f"01 / {N_TOTAL}")
    notes(sl, "AX Builder 자버 트랙, 팀 유&일(자버-01) 최정일·전유정입니다. 과제는 세무사·노무사가 보낸 급여대장 한 파일로 직원별 임금명세서 발송까지 끝내는 도구입니다.")


def flow_nodes(sl, y, h, highlight=True, thumbs=None):
    """Office → Ledger → HR staff(우리) → Employees."""
    xs, w = [0.9, 5.65, 10.4, 15.15], 3.95
    names = ["Tax / Labor office", "Payroll ledger", "HR staff", "Employees"]
    subs = ["", "xlsx · csv · pdf", "", "Kakao · Email · SMS"]
    for i, (x, n, s) in enumerate(zip(xs, names, subs)):
        ours = highlight and i == 2
        b = box(sl, x, y, w, h, BLUE if ours else LIGHT, None, 0.08)
        text(sl, x, y + 0.28, w, 0.5, n, 22, True, WHITE if ours else BLUE, PP_ALIGN.CENTER)
        if s:
            text(sl, x, y + 0.82, w, 0.4, s, 15, False, RGBColor(0xCA, 0xDF, 0xF2) if ours else GREY, PP_ALIGN.CENTER)
        if i < 3:
            arrow(sl, x + w + 0.13, y + h / 2 - 0.2, 0.55, 0.42)
    return xs, w


def s_context(sl, d):
    xs, w = flow_nodes(sl, 2.75, 6.9)
    # 각 칸 아래 실제 그림
    ofc = box(sl, xs[0] + 0.35, 4.1, w - 0.7, 4.9, WHITE, LINE, 0.06)
    text(sl, xs[0] + 0.35, 5.5, w - 0.7, 1.6, "payroll calc\nwithholding\n4 insurances", 20, False, GREY, PP_ALIGN.CENTER)
    pic(sl, os.path.join(IMG, "in_xlsx.png"), xs[1] + 0.25, 4.1, w - 0.5)
    pic(sl, os.path.join(IMG, "in_csv.png"), xs[1] + 0.25, 5.45, w - 0.5)
    pic(sl, os.path.join(IMG, "in_pdf.png"), xs[1] + 0.25, 6.65, w - 0.5)
    pic(sl, d["home_done"], xs[2] + 0.25, 4.3, w - 0.5)
    label_box(sl, xs[2] + 0.25, 7.25, w - 0.5, 0.75, "our tool", 18, WHITE, BLUE)
    pic(sl, d["stmt"], xs[3] + 0.6, 4.1, w - 1.2)
    notes(sl, "우리가 가정한 흐름입니다. 급여 계산은 세무사·노무사 사무소가 하고, 회사는 급여대장 파일(엑셀·CSV·PDF)만 받습니다. "
              "이걸 직원별 임금명세서로 바꿔 보내는 일이 회사 담당자에게 남는데, 우리 도구는 그 칸(파란색)을 맡습니다. 마지막 질문 장에서 이 그림을 다시 씁니다.")


LAYERS = [
    ("Read", ["grid.py", "context.py", "normalize.py"]),
    ("Understand", ["extract.py", "headers.py", "std_items.py", "suggest.py", "offices.py", "header_ai.py  (off)"]),
    ("Check", ["verify.py"]),
    ("Review", ["review.py", "app/run.py"]),
    ("Output", ["export.py", "pipeline.py"]),
]


def s_repo(sl):
    # 왼쪽: 폴더 트리 (코드 패널)
    box(sl, 0.76, 2.55, 6.6, 7.85, NAVY, None, 0.04)
    tree = ("2026_ax_builder_Jober_You_And_1/\n"
            "├─ app/\n│   ├─ run.py\n│   └─ templates/   18\n"
            "├─ src/jober_payroll/   18\n"
            "├─ tests/   7 files\n│   └─ 127 passed · 4 xfail\n"
            "├─ data/\n│   ├─ raw/    15 ledgers\n│   └─ demo/   6 variants\n"
            "└─ docs/   01 – 17")
    text(sl, 1.1, 2.9, 6.0, 7.3, tree, 17, False, RGBColor(0xDC, 0xE8, 0xF5), font=MONO)
    # 오른쪽: 층별 모듈
    x0, y0, cw = 7.75, 2.55, 2.2
    for i, (layer, mods) in enumerate(LAYERS):
        x = x0 + i * (cw + 0.12)
        label_box(sl, x, y0, cw, 0.75, layer, 18, BLUE, WHITE)
        for j, m in enumerate(mods):
            off = "(off)" in m
            label_box(sl, x, y0 + 0.95 + j * 0.78, cw, 0.62, m.replace("  (off)", ""), 14,
                      WHITE if not off else RGBColor(0xF3, 0xF4, 0xF6), GREY if off else DARK, False, LINE, font=MONO)
        if i < len(LAYERS) - 1:
            arrow(sl, x + cw - 0.06, y0 + 0.2, 0.22, 0.35)
    label_box(sl, x0, 8.4, 5 * cw + 4 * 0.12, 0.8, "branches   main · feat/ver0 · ver1 · unseen-formats · offices   +   experiments/*", 15,
              LIGHT, BLUE, False, None, font=MONO)
    label_box(sl, x0, 9.4, 5 * cw + 4 * 0.12, 0.8, "eval_headers.py   ·   survey.py", 15, WHITE, GREY, False, LINE, font=MONO)
    notes(sl, "저장소 구조입니다. app은 Flask 화면, src/jober_payroll은 엔진입니다. 엔진은 읽기(grid) → 이해(extract·headers·std_items·suggest·offices) → 검산(verify) → 검토(review) → 출력(export) 순서로 나뉩니다. "
              "header_ai는 헤더 글자만 보내는 AI 후보 자리인데 기본으로 꺼져 있습니다. 테스트 127개 통과, 알려진 한계 4개는 xfail로 고정했습니다(팀원 feat/offices 기준).")


TOOLS = [
    ("Input", [("openpyxl", "xlsx"), ("pdfplumber", "pdf"), ("csv", "utf-8 / cp949")]),
    ("Engine", [("Python 3.14", "rules + arithmetic"), ("Decimal", "exact money")]),
    ("UI", [("Flask", "staff screens"), ("HTML · CSS", "statement · PDF")]),
    ("Law", [("korean-law MCP", "articles · dates")]),
    ("Build", [("Claude Code", "pair dev"), ("pytest", "127 tests"), ("GitHub", "branch · PR")]),
    ("AI slot", [("Claude API", "header text only · off")]),
]


def s_tools(sl):
    cw, gap, x0, y0 = 2.85, 0.27, 0.76, 2.75
    for i, (grp, items) in enumerate(TOOLS):
        x = x0 + i * (cw + gap)
        off = grp == "AI slot"
        label_box(sl, x, y0, cw, 0.8, grp, 20, GREY if off else BLUE, WHITE)
        for j, (name, role) in enumerate(items):
            y = y0 + 1.05 + j * 1.95
            b = box(sl, x, y, cw, 1.7, RGBColor(0xF3, 0xF4, 0xF6) if off else LIGHT, None, 0.1)
            text(sl, x + 0.1, y + 0.32, cw - 0.2, 0.5, name, 20, True, GREY if off else DARK, PP_ALIGN.CENTER)
            text(sl, x + 0.1, y + 0.98, cw - 0.2, 0.4, role, 14, False, GREY, PP_ALIGN.CENTER)
    label_box(sl, 0.76, 9.15, 18.48, 0.95, "money is never written by a model  —  every amount is read from its source cell",
              18, WHITE, BLUE, True, BLUE)
    notes(sl, "도구는 단계별로 보면 됩니다. 입력은 openpyxl·pdfplumber·csv, 엔진은 파이썬 규칙과 Decimal 산술, 화면은 Flask, 법령 근거는 korean-law MCP로 조문과 시행일을 직접 조회했습니다. "
              "개발은 Claude Code와 함께 했고 pytest로 고정했습니다. AI(Claude API)는 처음 보는 헤더 글자만 보내 후보를 받는 자리만 만들어 두고 기본은 꺼 두었습니다. 금액은 모델이 쓰지 않고 항상 원본 셀에서 읽습니다.")


def s_mech(sl):
    y1, h = 3.0, 1.25
    chain = ["File", "Grid\ncell + source", "Table\nheader", "Column\nroles", "Record", "Check\nsum · legal 6/6"]
    w, gap = 2.55, 0.55
    for i, c in enumerate(chain):
        x = 0.76 + i * (w + gap)
        label_box(sl, x, y1, w, h, c, 17, LIGHT, BLUE)
        if i < len(chain) - 1:
            arrow(sl, x + w + 0.08, y1 + h / 2 - 0.19, 0.4, 0.38)
    # 분기
    xc = 0.76 + 5 * (w + gap)
    arrow(sl, xc + w / 2 - 0.2, y1 + h + 0.1, 0.4, 0.55, BLUE, MSO_SHAPE.DOWN_ARROW)
    y2 = y1 + h + 0.8
    label_box(sl, xc - 3.1, y2, 2.9, 1.1, "Confirmed", 19, GREEN_BG, GREEN)
    label_box(sl, xc + 0.25, y2, 2.9, 1.1, "Hold\n+ reason", 19, ORANGE_BG, ORANGE)
    # 확정 → 명세서 → 발송 → 이력 (아래 줄, 왼쪽으로)
    y3 = y2 + 2.05
    out = ["Statement\nlegal 6/6", "Send\nmock", "History\n· archive"]
    for i, c in enumerate(out):
        x = 8.9 - i * 3.1
        label_box(sl, x, y3, 2.55, 1.15, c, 17, GREEN_BG, GREEN)
        if i < len(out) - 1:
            arrow(sl, x - 0.5, y3 + 0.38, 0.4, 0.38, GREEN, MSO_SHAPE.LEFT_ARROW)
    arrow(sl, xc - 1.85, y2 + 1.2, 0.4, 0.75, GREEN, MSO_SHAPE.DOWN_ARROW)
    arrow(sl, 11.55, y3 + 0.38, 0.5, 0.38, GREEN, MSO_SHAPE.LEFT_ARROW)
    # 보류 → 검토 → 규칙 → 다음 달
    label_box(sl, xc + 0.25, y3, 2.9, 1.15, "Review\npick · fix · ask office", 15, ORANGE_BG, ORANGE)
    arrow(sl, xc + 1.5, y2 + 1.2, 0.4, 0.75, ORANGE, MSO_SHAPE.DOWN_ARROW)
    label_box(sl, xc + 0.25, y3 + 1.75, 2.9, 1.0, "Rule\nnext month: auto", 15, LIGHT, BLUE)
    arrow(sl, xc + 1.5, y3 + 1.2, 0.4, 0.5, BLUE, MSO_SHAPE.DOWN_ARROW)
    arrow(sl, xc - 0.95, y3 + 2.05, 1.1, 0.42, BLUE, MSO_SHAPE.LEFT_ARROW)
    label_box(sl, 9.4, y3 + 1.8, 6.25, 0.9, "re-check from the start  ·  every month", 15, WHITE, BLUE, False, BLUE)
    notes(sl, "처리 원리입니다. 파일을 셀 격자로 바꾸고 모든 셀에 원본 위치를 붙입니다. 표와 헤더를 찾고, 열의 역할을 정해 직원별 레코드를 만든 뒤 합계 검산과 법정 기재사항 6개를 확인합니다. "
              "근거가 충분하면 확정되어 명세서·발송·이력으로 가고, 아니면 이유를 붙여 보류합니다. 담당자가 고르거나 고치면 처음부터 다시 검산하고, 그 판단은 규칙으로 저장돼 다음 달부터 자동 적용됩니다. 규칙이 있어도 검산은 매달 다시 합니다.")


def chips(sl, x, y, w, items, fill, color, size=14, h=0.52, gap=0.12):
    for j, s in enumerate(items):
        label_box(sl, x, y + j * (h + gap), w, h, s, size, fill, color, False, None, PP_ALIGN.LEFT, radius=0.3)
    return y + len(items) * (h + gap)


def s_inputs(sl):
    cols = [
        ("xlsx", "in_xlsx.png", ["cached values (data_only)", "merged cells not copied", "2-row header", "2 rows / person",
                                 "transposed", "card  (sheet = person)"],
         ["unlabeled number → hold", "draft note → send lock"]),
        ("csv", "in_csv.png", ["UTF-8 (BOM) → CP949", "title row → company · month", "1,234 · 원 · blank rows"],
         ["no title row → hold", "memo row → skipped"]),
        ("pdf", "in_pdf.png", ["text layer only", "words → lines  (±3 pt)", "columns from number rows", "multi-line header joined"],
         ["scan → not supported", "no hours → hold"]),
    ]
    cw, gap, x0, y0 = 5.95, 0.32, 0.76, 2.55
    for i, (k, img, rules, exc) in enumerate(cols):
        x = x0 + i * (cw + gap)
        box(sl, x, y0, cw, 7.9, WHITE, LINE, 0.04)
        label_box(sl, x + 0.25, y0 + 0.25, 1.4, 0.65, k, 22, BLUE, WHITE)
        im = os.path.join(IMG, img)
        pw = cw - 0.5
        iw, ih = Image.open(im).size
        ph = min(1.95, pw * ih / iw)
        pw2 = ph * iw / ih
        pic(sl, im, x + (cw - pw2) / 2, y0 + 1.1, pw2)
        yy = chips(sl, x + 0.25, y0 + 3.25, cw - 0.5, rules, LIGHT, BLUE, 14, 0.46, 0.07)
        chips(sl, x + 0.25, max(yy + 0.12, y0 + 6.5), cw - 0.5, exc, ORANGE_BG, ORANGE, 14, 0.46, 0.07)
    notes(sl, "형식별 규칙과 예외입니다. 엑셀은 수식의 저장값을 읽고 병합 셀은 금액이 중복되지 않게 채우지 않습니다. 2단 헤더, 직원 한 명이 두 줄(나하고 출력), 직원이 열로 가는 전치형, 시트 하나가 직원 한 명인 카드형까지 읽습니다. "
              "CSV는 UTF-8 다음 CP949로 디코딩하고 제목줄에서 사업장·귀속월을 읽습니다. PDF는 글자 레이어가 있는 것만 읽고, 단어 좌표로 줄을 묶고 숫자가 많은 줄로 열 경계를 잡습니다. "
              "주황색은 예외 처리입니다. 헤더 없는 칸의 숫자, 제목줄이 없어 귀속월 근거가 없는 경우, 근태가 없어 계산방법 근거가 없는 PDF는 보류하고, '세무사님 확인 전' 같은 문구가 있으면 발송을 잠급니다. 스캔 PDF는 지원하지 않는다고 분명히 안내합니다.")


def s_ui(sl, ui):
    order = [("home", "Home"), ("files", "Files · source"), ("check", "Check"), ("review", "Review"),
             ("statement", "Statement"), ("send", "Send"), ("offices", "Offices · roles"), ("request", "Ask office")]
    w, gap = 4.35, 0.36
    hh = w * 720 / 1280
    for i, (k, lab) in enumerate(order):
        r, c = divmod(i, 4)
        x = 0.76 + c * (w + gap); y = 2.6 + r * (hh + 1.15)
        badge(sl, x, y, str(i + 1), 0.5)
        text(sl, x + 0.62, y + 0.05, w - 0.7, 0.45, lab, 18, True, DARK)
        pic(sl, ui[k], x, y + 0.62, w)
        if c < 3:
            arrow(sl, x + w + 0.04, y + 0.62 + hh / 2 - 0.16, 0.28, 0.32)
    notes(sl, "팀원(전유정)이 만든 담당자 화면 흐름입니다. 회사·귀속월을 고르면 오늘 할 일이 나오고, 자료함에서 급여대장 출처(작성 사무소)를 보여 줍니다. 확인 화면에서 보류 건만 열어 원본과 나란히 보며 고르거나 고치고, "
              "명세서는 법정 기재사항 6/6을 확인한 뒤 발송(모의)과 이력으로 이어집니다. 오늘 커밋으로 회사별 세무·노무 사무소와 역할을 등록하고, 확인 요청문이 '그 대장을 만든 사무소'로 가도록 바뀌었습니다. "
              "이 화면은 '회사 담당자가 사무소 파일을 받는다'를 전제로 짜여 있어서, 마지막 질문의 답에 따라 단위가 바뀔 수 있습니다.")


def s_exp(sl):
    tl = [("11/17", "currency units"), ("11/18", "stored vs shown"), ("11/19", "structure holdout"),
          ("11/23", "29 unseen variants"), ("11/23", "75 header eval"), ("11/25", "stray values · pairs")]
    for i, (dte, lab) in enumerate(tl):
        y = 2.65 + i * 1.22
        label_box(sl, 0.76, y, 1.35, 0.85, dte, 17, BLUE, WHITE)
        label_box(sl, 2.25, y, 4.3, 0.85, lab, 17, LIGHT, DARK, False, None, PP_ALIGN.LEFT)
    cd = CategoryChartData()
    cd.categories = ["currency units", "stored vs shown", "structure holdout"]
    cd.add_series("loose", (36, 16, 6))
    cd.add_series("strict (ours)", (4, 0, 0))
    gf = sl.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(7.0), Inches(2.55), Inches(7.4), Inches(7.6), cd)
    ch = gf.chart
    ch.has_title = True
    ch.chart_title.text_frame.text = "wrong auto-approvals"
    _font(ch.chart_title.text_frame.paragraphs[0].runs[0], 18, True, DARK)
    ch.has_legend = True; ch.legend.position = XL_LEGEND_POSITION.BOTTOM; ch.legend.include_in_layout = False
    ch.legend.font.size = Pt(14); ch.legend.font.color.rgb = GREY
    for s, col in zip(ch.series, [RGBColor(0xB8, 0xC4, 0xD2), BLUE]):
        s.format.fill.solid(); s.format.fill.fore_color.rgb = col
    pl = ch.plots[0]; pl.gap_width = 60; pl.has_data_labels = True
    dl = pl.data_labels; dl.font.size = Pt(16); dl.font.bold = True; dl.font.color.rgb = DARK
    dl.position = XL_LABEL_POSITION.OUTSIDE_END
    ch.value_axis.visible = False; ch.value_axis.has_major_gridlines = False
    ch.category_axis.tick_labels.font.size = Pt(14); ch.category_axis.tick_labels.font.color.rgb = GREY
    ch.category_axis.format.line.color.rgb = LINE
    # 큰 숫자
    for j, (big, small, col) in enumerate([("0", "wrong confirms\n29 unseen variants", GREEN), ("7 → 18", "fully confirmed\nof 29", BLUE),
                                            ("59 / 69", "header top-3\nkeyword baseline", GREY)]):
        y = 2.6 + j * 2.6
        box(sl, 14.75, y, 4.49, 2.3, LIGHT if j else GREEN_BG, None, 0.08)
        text(sl, 14.95, y + 0.2, 4.1, 0.95, big, 40, True, col, PP_ALIGN.LEFT)
        text(sl, 14.95, y + 1.25, 4.1, 0.9, small, 15, False, GREY, PP_ALIGN.LEFT)
    notes(sl, "실험 경과입니다. 모두 합성 데이터이고 같은 팀이 만들고 채점했으니 일반화 수치가 아니라 '방향을 정한 근거'로 봐 주세요. "
              "단위 실험(11/17)에서 숫자 뒤 문자를 느슨하게 지우면 천원 단위 자료도 산술이 맞아 틀린 규모를 40건 중 36건 채택했고, 단위 근거를 요구하면 4건(세 금액을 같은 배율로 바꾼 경우)만 남았습니다. "
              "저장값·표시값 실험(11/18)은 16 대 0, 구조 홀드아웃(11/19)은 고정 별칭 6건 오승인 대 0건이었습니다. "
              "그래서 '맞을 것 같으면 확정'이 아니라 '근거가 하나뿐일 때만 확정, 아니면 보류'로 정착했습니다. 처음 보는 양식 변형 29개에서 틀린 확정은 0건, 전원 확정은 7개에서 18개로 늘었습니다. 헤더 후보는 낱말 기준 top-3가 69개 중 59개입니다.")


def s_dir(sl, d):
    steps = [("1", "Rules propose", d["infer"]), ("2", "Numbers decide", d["sum"]),
             ("3", "People choose", d["cand"]), ("4", "Rules remember", d["rules"])]
    cw, chh = 9.06, 3.2
    for i, (n, lab, im) in enumerate(steps):
        r, c = divmod(i, 2)
        x = 0.76 + c * (cw + 0.36); y = 2.55 + r * (chh + 0.25)
        box(sl, x, y, cw, chh, LIGHT if i != 2 else ORANGE_BG, None, 0.05)
        badge(sl, x + 0.3, y + 0.25, n, 0.6, BLUE if i != 2 else ORANGE)
        text(sl, x + 1.05, y + 0.32, 3.0, 0.5, lab, 21, True, DARK)
        iw, ih = Image.open(im).size
        ph = chh - 1.15; pw = ph * iw / ih
        if pw > cw - 0.6:
            pw = cw - 0.6; ph = pw * ih / iw
        pic(sl, im, x + (cw - pw) / 2, y + 1.0 + (chh - 1.15 - ph) / 2, pw)
    label_box(sl, 0.76, 9.4, 9.05, 0.8, "confirm only when exactly one answer fits every row", 16, WHITE, BLUE, True, BLUE)
    label_box(sl, 10.19, 9.4, 9.05, 0.8, "AI  →  candidates from header text only  ·  off by default", 16, WHITE, GREY, False, LINE)
    notes(sl, "정착한 방향입니다. ① 규칙이 후보를 냅니다(헤더 사전·낱말). ② 숫자가 판정합니다. 모든 직원 행에서 합계 관계가 맞는 역할이 딱 하나일 때만 받아들입니다. "
              "③ 숫자로도 정해지지 않는 것(예: '시간외수당'이 연장근로수당인가)은 법령 schema에 기반한 후보와 이유를 보여 주고 담당자가 고릅니다. 숫자 근거가 있는 후보만 미리 선택합니다. "
              "④ 고른 판단은 같은 사업장·같은 헤더 규칙으로 저장돼 다음 달부터 묻지 않습니다. AI는 헤더 글자만 보내 후보를 늘리는 보조 자리이고 기본은 꺼져 있습니다.")


def s_demo(sl, poster):
    w = 14.4; h = w * 9 / 16
    x = (20 - w) / 2
    sl.shapes.add_movie(VIDEO, Inches(x), Inches(2.45), Inches(w), Inches(h), poster_frame_image=poster, mime_type="video/mp4")
    notes(sl, "데모 영상 1분 11초입니다 (가상 '데모카페' 7~12월 + 시험 데이터 말랑솔분식). 업로드 → 처음 보는 헤더 추론 → 후보와 이유 → 한 번 고르면 규칙 → 다음 달 자동 → 잘못 들어간 값 보류 → 처음 보는 항목 두 개 → "
              "작성 사무소 감지·역할·요청문 받는 곳 → 명세서(법정 6/6) → 발송(모의)·이력 → 규칙·승인 이력 순서입니다.")


def s_q(sl):
    xs, w = flow_nodes(sl, 2.7, 1.4)
    qs = [
        ("Q1", "Who builds the statement?", ["ERP / payroll software", "the office", "HR staff  (by hand)"], (xs[1] + w + 0.13, 2.5)),
        ("Q2", "Who is the customer?", ["small business  →  give a template?", "mid-size company", "the tax / labor office"], (xs[2] + w / 2 - 0.35, 2.5)),
        ("Q3", "How far does it go?", ["statement", "→ withholding", "→ closing (accounts)", "→ year-end settlement"], (xs[3] + w - 0.7, 2.5)),
    ]
    cw, gap = 5.95, 0.32
    for i, (q, title, opts, (bx, by)) in enumerate(qs):
        badge(sl, bx, 2.3, "?", 0.62, ORANGE, WHITE, 20)
        x = 0.76 + i * (cw + gap)
        box(sl, x, 4.45, cw, 5.75, WHITE, LINE, 0.04)
        badge(sl, x + 0.3, 4.7, q, 0.8, ORANGE, WHITE, 18)
        text(sl, x + 1.3, 4.82, cw - 1.5, 0.6, title, 21, True, DARK)
        chips(sl, x + 0.3, 5.9, cw - 0.6, opts, LIGHT, BLUE, 16, 0.75, 0.2)
    notes(sl, "질문 세 가지입니다. 처음의 흐름도를 다시 가져왔고, 물음표 세 곳이 우리가 확인하고 싶은 전제입니다. "
              "Q1. 급여명세서 실무가 실제로 어떻게 이뤄지나요? ERP나 급여 프로그램이 있으면 자동으로 나오지 않나요? 기장을 맡긴 회사는 세무사에게 급여대장을 받아 회사가 명세서를 만드는지, 아니면 명세서까지 사무소에 맡기는지 궁금합니다. "
              "Q2. 그렇다면 주 고객은 누구인가요? 담당 부서가 없는 소규모 사업자라면 처음부터 읽기 쉬운 양식을 주는 편이 나을 수 있고, 어느 정도 규모가 있는 회사라면 왜 이 일이 어려운지, 혹은 사무소 자체가 고객인지 알고 싶습니다. "
              "Q3. 급여대장 하나로 원천징수, 결산(판관비·제조원가 분류 등), 연말정산까지 이어질 수 있는데, 이 과제를 그 전체 흐름의 입구로 보시는지, 명세서 발송 하나로 충분한 서비스로 보시는지 궁금합니다.")


# ───────────────────────── 조립
def main():
    ui, d, poster = prep()
    prs = Presentation(os.path.join(HERE, "base.pptx"))
    slides = list(prs.slides)
    cover = slides[0]
    frames = [slides[3]] + slides[17:28]
    plan = [
        (s_context, "I. CONTEXT", "Where we sit", (d,)),
        (s_repo, "II. BUILD", "Repository", ()),
        (s_tools, "II. BUILD", "Tools", ()),
        (s_mech, "II. BUILD", "Mechanism", ()),
        (s_inputs, "III. INPUTS", "xlsx  ·  csv  ·  pdf", ()),
        (s_ui, "IV. UI PIPELINE", "Staff workflow", (ui,)),
        (s_exp, "V. EXPERIMENTS", "Loose vs strict", ()),
        (s_dir, "V. DIRECTION", "Where we settled", (d,)),
        (s_demo, "VI. DEMO", "Demo", (poster,)),
        (s_q, "VII. QUESTIONS", "What we want to ask", ()),
    ]
    s_cover(cover)
    used = [cover]
    for i, (fn, k, t, args) in enumerate(plan):
        sl = frames[i]
        frame(sl, i + 2, k, t)
        fn(sl, *args)
        used.append(sl)
    # 슬라이드 목록: 쓴 것만, 이 순서로
    lst = prs.slides._sldIdLst
    keep_ids = [s.slide_id for s in used]
    els = {int(el.get("id")): el for el in lst}
    for el in list(lst):
        lst.remove(el)
    for sid, el in els.items():
        if sid not in keep_ids:
            prs.part.drop_rel(el.get(qn("r:id")))
    for sid in keep_ids:
        lst.append(els[sid])
    prs.save(OUT)
    print("saved", OUT, len(prs.slides))


if __name__ == "__main__":
    main()
