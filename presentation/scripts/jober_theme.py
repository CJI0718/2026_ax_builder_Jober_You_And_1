"""중간 PT 초안 → 자버 톤 (jober.io 디자인 요소: Pretendard · #111 · 검정 알약 · 큰 라운드 · 제품 파스텔).

pass 1 (python-pptx): 학교 로고 → 자버 HR 태그, 표지 흰 바탕 + 파스텔 도형, 큰 파란 박스 → 페리윙클, 모서리 둥글게
pass 2 (xml): 색 바꾸기 · 글꼴 Pretendard · 큰 글씨 자간 좁게
원본은 건드리지 않고 새 파일로 저장한다.
"""
import io, os, re, shutil, sys, tempfile, zipfile
from copy import deepcopy

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE, MSO_SHAPE_TYPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

# 사용: python presentation/scripts/jober_theme.py [원본.pptx] [결과.pptx]   (Pretendard 글꼴이 설치돼 있어야 화면에 제대로 보임)
HERE = os.path.dirname(os.path.abspath(__file__))
SRC = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "..", "2026-11-26_중간PT_초안.pptx")
DST = sys.argv[2] if len(sys.argv) > 2 else os.path.join(HERE, "..", "2026-11-26_중간PT_자버톤.pptx")

INK, HR, LIME, MINT, LAV, ORANGE = "111111", "96AFF9", "ECFE75", "75FBA2", "CEADF9", "F3AC6B"
BLUES = {"005EB8", "0066B8", "004B93"}
TAG_TEXT = "자버 인사관리 · 급여명세서"
FOOT_TEXT = "AX Builder 2026  ·  자버 트랙  ·  유&일 (자버-01)"
EMU_IN = 914400


def inch(v):
    return v / EMU_IN if v is not None else 0


def fill_hex(sh):
    try:
        if sh.fill.type == 1:   # solid
            return str(sh.fill.fore_color.rgb)
    except Exception:
        return None
    return None


def has_picture(sh):
    if sh.shape_type == MSO_SHAPE_TYPE.PICTURE:
        return True
    if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
        return any(has_picture(s) for s in sh.shapes)
    return False


def set_font(run, size=None, bold=None, color=INK, face="Pretendard"):
    f = run.font
    if size: f.size = Pt(size)
    if bold is not None: f.bold = bold
    f.color.rgb = RGBColor.from_string(color)
    f.name = face
    rPr = run._r.get_or_add_rPr()
    for tag in ("a:ea", "a:cs"):
        el = rPr.find(qn(tag))
        if el is None:
            el = rPr.makeelement(qn(tag), {}); rPr.append(el)
        el.set("typeface", face)


def pill(slide, x, y, w, h, text, fill=HR, color=INK, size=11):
    s = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, y, w, h)
    s.adjustments[0] = 0.5
    s.fill.solid(); s.fill.fore_color.rgb = RGBColor.from_string(fill)
    s.line.fill.background(); s.shadow.inherit = False
    tf = s.text_frame; tf.margin_left = tf.margin_right = Inches(0.08); tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]; p.alignment = PP_ALIGN.CENTER
    r = p.add_run(); r.text = text
    set_font(r, size, True, color, "Pretendard SemiBold")
    return s


def to_back(slide, shape):
    tree = slide.shapes._spTree
    tree.remove(shape._element)
    tree.insert(2, shape._element)


def round_corners(sh):
    """모서리: 작은 태그는 알약, 카드는 반지름 약 0.28인치."""
    if sh.shape_type != MSO_SHAPE_TYPE.AUTO_SHAPE:
        return
    try:
        st = sh.auto_shape_type
    except Exception:
        return
    w, h = inch(sh.width), inch(sh.height)
    if w >= 19 or h < 0.2 or w < 0.3:
        return
    if st not in (MSO_SHAPE.ROUNDED_RECTANGLE, MSO_SHAPE.RECTANGLE):
        return
    if st == MSO_SHAPE.RECTANGLE:
        if fill_hex(sh) is None:
            return
        prst = sh._element.spPr.find(qn("a:prstGeom"))
        if prst is None:
            return
        prst.set("prst", "roundRect")
    try:
        sh.adjustments[0] = 0.5 if h <= 0.65 else min(0.5, 0.28 / min(w, h))
    except Exception:
        pass


def white_text_to_ink(sh):
    if not sh.has_text_frame:
        return
    for p in sh.text_frame.paragraphs:
        for r in p.runs:
            try:
                if r.font.color and r.font.color.type is not None and str(r.font.color.rgb) == "FFFFFF":
                    r.font.color.rgb = RGBColor.from_string(INK)
            except Exception:
                pass


def overlaps(a, b):
    ax, ay, aw, ah = a; bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def pass1(prs):
    for i, slide in enumerate(prs.slides, 1):
        # 학교 로고(그림이 든 그룹·그림) → 자버 HR 태그
        for sh in list(slide.shapes):
            top_right = inch(sh.left) > 14 and inch(sh.top) < 1.0 and inch(sh.height) < 0.8
            cover_logo = i == 1 and inch(sh.top) < 2 and inch(sh.left) < 5 and inch(sh.height) < 1
            is_logo = has_picture(sh) or sh.shape_type == MSO_SHAPE_TYPE.GROUP    # 로고가 그림이 아니라 벡터 도형 묶음
            if (top_right or cover_logo) and is_logo and not sh.has_text_frame:
                x, y, w, h = sh.left, sh.top, sh.width, sh.height
                sh._element.getparent().remove(sh._element)
                tw = Inches(2.9)
                if i == 1:
                    pill(slide, x, y + Emu(int(h * 0.1)), tw, Inches(0.46), "자버 트랙  ·  AX Builder 2026", fill=INK, color="FFFFFF", size=12)
                else:
                    pill(slide, x + w - tw, y + Emu(int((h - Inches(0.4)) / 2)), tw, Inches(0.4), TAG_TEXT, size=11)
        # 학교 꼬리말 → 팀 꼬리말
        for sh in slide.shapes:
            if sh.has_text_frame and sh.text_frame.text.strip().startswith("Department of Science in Taxation"):
                runs = [r for p in sh.text_frame.paragraphs for r in p.runs]
                if runs:
                    runs[0].text = FOOT_TEXT
                    for r in runs[1:]:
                        r.text = ""
        # 큰 파란 박스 → 페리윙클 (+ 그 위 흰 글씨는 검정)
        boxes = []
        for sh in slide.shapes:
            if sh.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE and fill_hex(sh) in BLUES and inch(sh.width) * inch(sh.height) >= 8 and inch(sh.width) < 19:
                sh.fill.fore_color.rgb = RGBColor.from_string(HR)
                boxes.append((sh.left, sh.top, sh.width, sh.height))
                white_text_to_ink(sh)
        if boxes:
            for sh in slide.shapes:
                if sh.has_text_frame and fill_hex(sh) is None and any(overlaps((sh.left, sh.top, sh.width, sh.height), b) for b in boxes):
                    white_text_to_ink(sh)
        for sh in slide.shapes:
            round_corners(sh)

    # 표지: 흰 바탕 + 검정 글씨 + 자버 제품 파스텔 도형
    cover = prs.slides[0]
    bg = cover.background.fill
    bg.solid(); bg.fore_color.rgb = RGBColor.from_string("FFFFFF")
    for el in cover.shapes._spTree.iter(qn("a:srgbClr")):       # 표지의 흰 글씨·선 → 검정 (제자리에서)
        if el.get("val", "").upper() == "FFFFFF":
            el.set("val", INK)
    for sh in cover.shapes:                                       # 표지 글자색을 흰 바탕에 맞게 직접 지정
        if not sh.has_text_frame:
            continue
        t = sh.text_frame.text.strip()
        for p in sh.text_frame.paragraphs:
            for r in p.runs:
                if t.startswith("자버 트랙"):
                    r.font.color.rgb = RGBColor.from_string("FFFFFF")
                elif t in ("Team", "Members") or t.startswith(("University of Seoul", "AX Builder 2026", "01 /")):
                    r.font.color.rgb = RGBColor.from_string("5B6170")
                else:
                    r.font.color.rgb = RGBColor.from_string(INK)
        if t.startswith("자버 트랙"):
            sh.fill.fore_color.rgb = RGBColor.from_string(INK)
    blobs = [(13.4, 1.3, 4.6, HR), (16.4, 0.7, 1.9, LIME), (12.2, 4.9, 2.2, MINT), (16.2, 4.4, 2.9, LAV), (18.1, 6.05, 1.1, ORANGE)]
    for x, y, d, c in blobs:
        o = cover.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(d), Inches(d))
        o.fill.solid(); o.fill.fore_color.rgb = RGBColor.from_string(c)
        o.line.fill.background(); o.shadow.inherit = False
        to_back(cover, o)
    for sh in list(cover.shapes):                     # 학교 템플릿의 왼쪽 세로 띠 제거
        if inch(sh.left) < 0.05 and inch(sh.width) < 0.3 and inch(sh.height) > 10:
            sh._element.getparent().remove(sh._element)
    t = cover.shapes.add_textbox(Inches(1.24), Inches(6.35), Inches(10.5), Inches(0.6))
    t.text_frame.margin_left = 0
    r = t.text_frame.paragraphs[0].add_run()
    r.text = "자버 인사관리(HR)에 붙이는 급여대장 → 임금명세서 도구 — 자버 톤앤매너로 만든 팀 시제품"
    set_font(r, 15, False, "5B6170")


COLOR_MAP = {
    "005EB8": INK, "0066B8": INK, "004B93": INK, "0B2A4F": INK, "202B36": INK, "1F497D": INK,
    "EAF2FB": "F4F4F6", "DCE8F5": "E8EDFE", "CADFF2": "E8EDFE", "D2E8FA": "E8EDFE", "71B2E8": HR, "5FAAE1": HR,
    "D6DCE4": "E6E7EB", "DCE3EA": "EBEBEF", "B8C4D2": "D9DAE0", "617182": "5B6170", "6D798F": "9A9EAA",
    "C2410C": "A64B0E", "FFF1E6": "FDEBD9", "15803D": "1F5C3C", "E7F6EC": "DCFCE7",
}
FONT_MAP = {"Noto Sans KR": "Pretendard", "Noto Sans Bold": "Pretendard SemiBold", "Malgun Gothic": "Pretendard",
            "맑은 고딕": "Pretendard", "Calibri (MS)": "Pretendard", "Calibri (MS) Bold": "Pretendard SemiBold",
            "Arial": "Pretendard", "Calibri": "Pretendard", "Calibri Light": "Pretendard"}


VIDEO = os.path.join(HERE, "..", "2026-11-26_데모영상_71초_자버톤.mp4")   # video_render_jober.py 결과 (있으면 10번 장 영상 교체)
POSTER_AT = "21.5"                                                       # 표지 그림 시점 (build.py와 같음)


def video_swaps(zin):
    """영상이 든 슬라이드에서 영상 파일·표지 그림의 zip 경로 → 새 내용. 자버 톤 영상이 없으면 빈 dict."""
    if not os.path.exists(VIDEO):
        return {}
    try:
        import imageio_ffmpeg
        ff = imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        ff = "ffmpeg"
    poster = os.path.join(tempfile.mkdtemp(), "poster.png")
    import subprocess
    subprocess.run([ff, "-loglevel", "error", "-y", "-ss", POSTER_AT, "-i", VIDEO, "-frames:v", "1", poster], check=True)
    out = {}
    for n in zin.namelist():
        if not re.fullmatch(r"ppt/slides/slide\d+\.xml", n):
            continue
        x = zin.read(n).decode("utf-8")
        for pic in re.findall(r"<p:pic>.*?</p:pic>", x, re.S):
            v = re.search(r'<a:videoFile r:link="([^"]+)"', pic)
            b = re.search(r'<a:blip r:embed="([^"]+)"', pic)
            if not v:
                continue
            rels = zin.read(n.replace("slides/", "slides/_rels/") + ".rels").decode("utf-8")
            tgt = lambda rid: "ppt/" + re.search(rf'Id="{rid}"[^>]*Target="\.\./([^"]+)"', rels).group(1)
            out[tgt(v.group(1))] = open(VIDEO, "rb").read()
            if b:
                out[tgt(b.group(1))] = open(poster, "rb").read()
    return out


def pass2(path_in, path_out):
    zin = zipfile.ZipFile(path_in)
    zout = zipfile.ZipFile(path_out, "w", zipfile.ZIP_DEFLATED)
    swaps = video_swaps(zin)
    for k in swaps:
        print("영상 교체:", k)
    for item in zin.infolist():
        data = swaps.get(item.filename) or zin.read(item.filename)
        if item.filename.startswith("ppt/") and item.filename.endswith(".xml"):
            x = data.decode("utf-8")
            x = re.sub(r'srgbClr val="([0-9A-Fa-f]{6})"', lambda m: f'srgbClr val="{COLOR_MAP.get(m.group(1).upper(), m.group(1))}"', x)
            x = re.sub(r'typeface="([^"]+)"', lambda m: f'typeface="{FONT_MAP.get(m.group(1), m.group(1))}"', x)
            # 큰 글씨(24pt 이상)는 자버처럼 자간을 좁게
            x = re.sub(r'<a:rPr((?:(?!spc=)[^>])*?) sz="(\d+)"', lambda m: (f'<a:rPr{m.group(1)} sz="{m.group(2)}" spc="-{int(int(m.group(2)) * 0.035)}"'
                                                                        if int(m.group(2)) >= 2400 else m.group(0)), x)
            if item.filename.startswith("ppt/theme/"):
                x = re.sub(r'(<a:(?:latin|ea) typeface=")[^"]*(")', r'\1Pretendard\2', x)
            data = x.encode("utf-8")
        zout.writestr(item, data)
    zout.close()


def main():
    prs = Presentation(SRC)
    pass1(prs)
    tmp = os.path.join(tempfile.mkdtemp(), "p1.pptx")
    prs.save(tmp)
    pass2(tmp, DST)
    print("saved", DST, os.path.getsize(DST))


main()
