"""v4 PPT → 최종본: 14장 그대로, 발표자 노트만 최종 대본으로. 원본 v4는 그대로 둔다."""
import os, re
from docx import Document
from pptx import Presentation
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "2026-12-17_최종발표")
talk, no = {}, None
for p in Document(os.path.join(D, "★★발표대본_쉬운버전.docx")).paragraphs:
    if p.style.name == "Heading 1":
        if p.text.startswith("예상 질문"): break
        no = None
    elif p.style.name == "Heading 2":
        no = int(re.match(r"(\d+)장", p.text)[1]); talk[no] = []
    elif no and not p.text.startswith(("▶", "[이해용]")):
        talk[no].append(p.text)
prs = Presentation(os.path.join(D, "2026-12-17_최종발표_팀유일_v4_수정본.pptx"))
for i, s in enumerate(prs.slides, 1):
    s.notes_slide.notes_text_frame.text = "\n".join(talk[i])
prs.save(os.path.join(D, "★★최종발표_쉬운버전.pptx"))
n = {k: len(re.sub(r"\s", "", "".join(v))) for k, v in talk.items()}
print(n, sum(n.values()))
