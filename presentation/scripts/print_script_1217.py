"""발표대본.md → 인쇄용 Word (큰 글씨, 장마다 한 묶음)."""
import os, re
from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.oxml.ns import qn
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "2026-12-17_최종발표")
d = Document(); st = d.styles["Normal"]; st.font.name = "맑은 고딕"; st.element.rPr.rFonts.set(qn("w:eastAsia"), "맑은 고딕")
for s in d.sections: s.page_width, s.page_height, s.left_margin, s.right_margin, s.top_margin, s.bottom_margin = Cm(21), Cm(29.7), Cm(2), Cm(2), Cm(1.6), Cm(1.6)
def para(t, size, bold=False, color=None, before=0, after=4, keep=True):
    p = d.add_paragraph(); f = p.paragraph_format; f.space_before, f.space_after, f.line_spacing = Pt(before), Pt(after), 1.3; f.keep_with_next = keep
    for i, b in enumerate(t.split("**")):
        r = p.add_run(b); r.font.size = Pt(size); r.bold = bold or i % 2 == 1
        if color: r.font.color.rgb = RGBColor.from_string(color)
    return p
lines = [l.strip() for l in open(os.path.join(D, "발표대본.md"), encoding="utf-8")]
lines = [l for l in lines if l and l != "---"]; qa = False
for i, l in enumerate(lines):
    end = i + 1 == len(lines) or lines[i + 1].startswith(("#", "**"))
    if l.startswith("# "):
        p = para(l[2:], 18, True, after=8)
        if i: p.paragraph_format.page_break_before = True; qa = True
    elif l.startswith("## "): para(l[3:], 14, True, "4F6EF7", before=12)
    else: para(l, 11 if qa else 13, keep=not end)
d.save(os.path.join(D, "발표대본_인쇄용.docx"))
