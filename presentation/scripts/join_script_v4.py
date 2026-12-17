"""v4(14장) 대본 묶기: 발표대본.md(1~5장·마무리) + 발표대본_6-13장_v4.md(최정일) → Word 한 파일."""
import os, re, sys
from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "2026-12-17_최종발표")
read = lambda f: open(os.path.join(D, f), encoding="utf-8").read()
sections = lambda t, mark: [x.split("\n", 1) for x in re.split(rf"^{mark} ", t, flags=re.M)[1:]]

me, myqa = read("발표대본.md").split("\n---", 1)
me = sections(me, "##")
ji, jiqa = read("발표대본_6-13장_v4.md").split("# 기술 질문 16개\n", 1)
ji, jiqa = sections(ji, "##"), sections(jiqa.split("## 근거 자료")[0], "###")

# 최종본(혼자 발표): 14장을 모두 쓰고, 6~13장은 장마다 핵심만 남긴다 (사실·숫자는 원문 그대로)
SHORT = len(sys.argv) > 1 and sys.argv[1] == "short"
TALK = {
    6: ("40초", ["아까 다섯 명 중 한 명만 확인이 필요했죠. 비서는 어떻게 찾았을까요?",
                "먼저 우리 프로그램이 규칙으로 읽습니다. 여기서 읽히면 AI는 부르지 않습니다.",
                "헷갈리면 AI에게 **객관식**으로 묻습니다. \"이 칸은 기본급일까요, 식대일까요?\" 그러면 AI가 답을 고르고, **얼마나 확실한지**도 알려 줍니다. 길게 쓰지 않고 고르기만 하니 빠릅니다.",
                "그래도 안 풀리면, 더 큰 AI가 표를 직접 살펴봅니다. 금액은 언제나 프로그램이 원본에서 읽습니다."]),
    7: ("25초", ["먼저 AI 없이 해결한 사례입니다. 표가 길어서 마지막 직원이 두 쪽으로 잘렸습니다. 이름은 4쪽에, 실지급액은 5쪽에 있었습니다.",
                "잘린 두 쪽을 한 사람으로 이어 읽게 했더니, 가상 PDF 72개 중 다 맞은 파일이 **9개에서 72개**로 늘었습니다."]),
    8: ("30초", ["이번엔 한 사람이 세 줄입니다. 지급총액, 공제총액, 실지급액. 그런데 그 아래 줄은 벌써 다음 직원입니다.",
                "사람은 보면 알지만, 컴퓨터는 어디서 끊어야 할지 모릅니다. 그래서 AI에게 객관식으로 묻습니다. **\"한 사람이 몇 줄인가요?\"**",
                "AI가 세 줄을 고르면, 프로그램이 세 줄씩 끊어 읽습니다. 네 명 모두 정답과 맞았습니다."]),
    9: ("35초", ["그럼 계산만 맞으면 끝일까요? 엑셀은 한 시트를 통째로 볼 수 있지만, PDF는 한 쪽씩 나뉘어 있습니다.",
                "그래서 일부러 첫 쪽만 읽혀 봤습니다. 다섯 명 모두 계산이 맞았습니다. 여기서 멈추면 다 된 줄 압니다.",
                "그런데 **다음 쪽에 세 명이 더 있었습니다.** 검산 도구가 안 읽은 줄이 남았다고 알려 줬고, 두 쪽을 함께 읽으니 여덟 명이 모두 맞았습니다."]),
    10: ("30초", ["AI에게 이름과 월급까지 보내야 할까요? 항목 이름만 낯설다면, **승인한 제목만** 보낼 수 있습니다.",
                 "가상 엑셀 48개를 세 모델 모두 맞혔고, 비용은 오픈AI 약 12.4센트, 오픈게이트웨이의 에르고는 약 **0.34센트**였습니다.",
                 "처음에 걱정했던 **비용과 개인정보**, 둘 다 줄일 방법을 찾은 겁니다."]),
    11: ("20초", ["스캔은 더 까다롭습니다. 식대 20만 원에서 0 하나가 빠져 **2만 원**으로 읽혔습니다.",
                 "더해 보니 18만 원이 모자라서 잡아냈습니다. 금액을 누르면 원본이 옆에 떠서, 보고 고치면 됩니다."]),
    12: ("25초", ["1원이라도 다르면 그 직원은 보류합니다. 누구 몫인지 모르는 정산 메모가 있으면 **대장 전체를 보류합니다.**",
                 "가상 문서로 각각 2,048개씩 시험했고, 확인이 필요한 내역이 자동으로 확정된 경우는 한 건도 없었습니다."]),
    13: ("15초", ["다시 카페 사장님입니다. 다섯 명을 다 계산할 필요가 없습니다. **5천 원이 다른 한 명만** 물어보면 됩니다."]),
}
# 발표자가 내용을 이해하려고 보는 줄 (읽지 않음)
WHY = {
    6: "왜 객관식인가: 보통 AI는 문장을 지어내지만, 이 AI는 우리가 준 보기 중 하나를 고르고 '90% 확실' 같은 점수를 같이 줘요. "
       "확신이 절반도 안 되면 항목 이름을 비워 두고 사람에게 물어요. 고른 답을 모아 표를 읽는 건 우리 프로그램이고, 큰 AI는 그걸로 안 풀릴 때만 나서요.",
    7: "긴 표를 PDF로 바꾸면 종이 끝에서 사람이 잘려요. 앞쪽은 이름만, 뒤쪽은 금액만 남으니 짝을 맞춰 준 거예요.",
    8: "왜 묻나: 세 줄을 한 사람으로 묶지 않으면 공제총액을 다른 직원의 월급으로 읽을 수 있어요. 보기는 1줄, 2줄, 3줄… 중에 고르기예요.",
    9: "왜 이 시험을 했나: 읽은 사람의 계산이 맞는 것과, 모두 읽은 것은 달라요. PDF·워드·한글은 쪽이 나뉘어서 뒤쪽을 빠뜨리기 쉬워요. "
       "그래서 '안 읽은 줄이 있나'까지 확인해요. 실시간 AI 시연이 아니라, 가상 PDF로 검산 도구를 다시 돌려 본 결과예요.",
    10: "센트는 48개 파일 전체 비용이에요. 1센트가 십몇 원이니 둘 다 싸지만, 에르고가 약 36분의 1이에요. 제목 분류만 잰 값이에요. 개인정보가 안 나가는 건 우리가 제목만 골라 보내서예요. 제출 후 별도 버전에서 시험했어요.",
    11: "스캔은 글자가 아니라 사진이라 숫자를 잘못 볼 수 있어요. 항목을 더한 값과 적힌 총액이 다르면 틀린 걸 알 수 있어요.",
    12: "1원 차이는 누구인지 아니까 그 사람만 멈춰요. '정산 미반영 37,000' 메모는 누구 돈인지 몰라서 전부 멈춰요.",
}

d = Document()
for name in ("Normal", "Heading 1", "Heading 2"):
    st = d.styles[name]; st.font.name = "맑은 고딕"
    rf = st.element.get_or_add_rPr().get_or_add_rFonts()
    for k in list(rf.attrib):
        del rf.attrib[k]
    for k in ("ascii", "hAnsi", "eastAsia", "cs"):
        rf.set(qn("w:" + k), "맑은 고딕")
for name, size, col in (("Heading 1", 20, "111111"), ("Heading 2", 15, "3556D8")):
    st = d.styles[name]; st.font.size, st.font.bold, st.font.color.rgb = Pt(size), True, RGBColor.from_string(col)
    st.paragraph_format.space_before, st.paragraph_format.space_after = Pt(12), Pt(4)
    st.paragraph_format.keep_with_next = True
for k in ("autoSpaceDE", "autoSpaceDN"):      # 숫자와 한글 사이가 벌어지지 않게
    e = OxmlElement("w:" + k); e.set(qn("w:val"), "0")
    d.styles["Normal"].element.get_or_add_pPr().append(e)
s = d.sections[0]
s.page_width, s.page_height = Cm(21), Cm(29.7)
s.left_margin = s.right_margin = Cm(2); s.top_margin = s.bottom_margin = Cm(1.5)
p = s.footer.paragraphs[0]; p.alignment = WD_ALIGN_PARAGRAPH.CENTER
for t, txt in (("begin", None), (None, "PAGE"), ("end", None)):
    r = p.add_run()
    if t:
        e = OxmlElement("w:fldChar"); e.set(qn("w:fldCharType"), t)
    else:
        e = OxmlElement("w:instrText"); e.text = txt
    r._r.append(e)


def para(t, size=13, color=None, after=5, keep=False):
    p = d.add_paragraph(); f = p.paragraph_format
    f.space_after, f.line_spacing, f.keep_with_next, f.keep_together = Pt(after), 1.2, keep, True
    for i, b in enumerate(t.split("**")):
        r = p.add_run(b); r.font.size = Pt(size); r.bold = i % 2 == 1
        if color: r.font.color.rgb = RGBColor.from_string(color)
    return p


def scene(no, title, sec, lines, cue=None):
    d.add_heading(f"{no}장 · {title} ({sec})", 2)
    if cue:
        para("▶ " + cue, 10.5, "5B6170", keep=True)
    for i, l in enumerate(lines):
        para(l, keep=i == 0)


def mine(no, block):
    m = re.match(r"\d+장 · (.+) \((.+)\)", block[0].strip())
    scene(no, m[1], m[2], [l.strip() for l in block[1].split("\n") if l.strip()])


d.add_heading("팀 유일 최종 발표 대본 · 최종본" if SHORT else "팀 유일 최종 발표 대본 (v4 · 14장)", 1)
para("▶ 가리킬 곳과 [이해용] 회색 칸은 읽지 않습니다. 검은 글씨만 읽으세요.", 11, "5B6170")
d.add_heading("1부 · 서비스 소개", 1)
for i in range(5):
    mine(i + 1, me[i])
d.add_heading("2부 · 어떻게 읽나", 1)
for head, body in ji:
    no, title = re.match(r"(\d+)장\s+(.+)", head).groups()
    lines = [l.strip() for l in body.split("\n") if l.strip()]
    sec, cue = re.match(r"\*\*.+? / (.+?)\*\*\s*(.*)", lines[0]).groups()
    scene(no, title, *(TALK[int(no)] if SHORT else (sec, lines[1:])), cue)
    if SHORT and int(no) in WHY:
        p = para("**[이해용]** " + WHY[int(no)], 10.5, "5B6170", after=8)
        p.paragraph_format.left_indent = Cm(0.3)
        sh = OxmlElement("w:shd"); sh.set(qn("w:val"), "clear"); sh.set(qn("w:fill"), "F1F2F4")
        pp = p._p.get_or_add_pPr(); pp.insert_element_before(sh, "w:tabs", "w:spacing", "w:ind", "w:jc", "w:rPr")
d.add_heading("3부 · 마무리", 1)
mine(14, me[7])

h = d.add_heading("예상 질문 (읽지 않음)", 1); h.paragraph_format.page_break_before = True
d.add_heading("서비스 질문", 2)
myqa = myqa.replace("7장의 개선과 OpenGateway", "PDF·스캔 읽기 개선과 OpenGateway")
assert "PDF·스캔" in myqa
ls = [l.strip() for l in myqa.split("\n") if l.strip() and not l.startswith("#")]
for l in ls:
    q = l.startswith("**")
    para(l, 11, after=2 if q else 8, keep=q)
d.add_heading("기술 질문 16개", 2)
for head, body in jiqa:
    ref, ans = re.match(r"\*\*(\d+장).*?\*\*\s*(.+)", body.strip(), flags=re.S).groups()
    para(f"**{head.strip()}** ({ref})", 11, after=2, keep=True)
    para(ans.strip(), 11, after=8)
d.core_properties.title, d.core_properties.author = "팀 유일 최종 발표 대본", "팀 유일"
out = os.path.join(D, "★★발표대본_쉬운버전.docx" if SHORT else "발표대본_전체_v4.docx"); d.save(out); print(len(ji), len(jiqa))
