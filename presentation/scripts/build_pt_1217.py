"""최종 발표(2026-12-17) PPT: 8장, 4분 20초, 서비스 → 엔진 순서. 장면은 실제 앱 화면 움짤(make_gif_1217.py), 설명은 슬라이드에 고정.

숫자 출처 (모두 가상 자료)
- 203.5초 → 8.1초: docs/23 §3 (시험 파일 5개, ReAct medium → Decisions)
- 48/48, 12.39센트 → 0.34센트: docs/33 §4 (시드 179711, OpenAI Sol 제목 분류 → OpenGateway Ergo)
- 9 → 72, 23 → 160: docs/33 §1 (Word에서 내보낸 PDF)
- 51 → 104/131명, 틀린 확정 0(16개·116명): docs/37 (fix/scan-pdf)
사용: python presentation/scripts/build_pt_1217.py
"""
import os, re

HERE = os.path.dirname(os.path.abspath(__file__))
# 2차 발표와 같은 모양을 쓰려고 도우미 함수 부분만 그대로 가져온다
exec(open(os.path.join(HERE, "build_pt_1203.py"), encoding="utf-8").read().split("# ───────── 1. 표지")[0])

DIR = os.path.join(REPO, "presentation", "2026-12-17_최종발표")
GIF = os.path.join(DIR, "움짤")
OUT = os.path.join(DIR, "2026-12-17_최종발표_팀유일_v3.pptx")
BLUE = RGBColor(0x4F, 0x6E, 0xF7)
C = PP_ALIGN.CENTER

# 대본은 발표대본.md 한 곳에만 쓰고, 슬라이드 노트로 옮긴다
NOTES = re.split(r"^## .*$", open(os.path.join(DIR, "발표대본.md"), encoding="utf-8").read(), flags=re.M)[1:]


def foot(sl, s):
    text(sl, 0.75, 6.8 if "\n" in s else 6.98, 11.9, 0.5, s, 11, color=MUTE)


def new():
    sl = prs.slides.add_slide(BLANK)
    sl.notes_slide.notes_text_frame.text = NOTES[len(prs.slides) - 1].split("\n---")[0].strip()
    return sl


def title(sl, s, sub=None):
    text(sl, 0.75, 0.55, 11.9, 0.8, s, 38, bold=True)
    if sub:
        text(sl, 0.75, 1.4, 11.9, 0.5, sub, 20, color=MUTE)


def movie(gif, no, color, head, steps, tag=None):
    sl = new()
    pill(sl, 0.75, 0.75, 1.75, 0.5, f"시연 {no} / 3", 17, color)
    if tag:
        pill(sl, 2.65, 0.75, 1.9, 0.5, tag, 17, INK, WHITE)
    text(sl, 0.75, 1.5, 7.4, 0.9, head, 44, bold=True)
    gap = 3.9 / len(steps)
    for i, (a, b) in enumerate(steps):
        y = 2.85 + i * gap
        shape(sl, MSO_SHAPE.OVAL, 0.75, y, 0.7, 0.7, color)
        text(sl, 0.75, y, 0.7, 0.7, str(i + 1), 22, bold=True, align=C, anchor=MSO_ANCHOR.MIDDLE)
        text(sl, 1.7, y - 0.03, 6.4, 0.5, a, 26, bold=True)
        text(sl, 1.7, y + 0.47, 6.4, 0.4, b, 18, color=MUTE)
    foot(sl, "실제 앱 화면 · 가상 회사 · 메일과 알림톡은 모의")
    h = 7.1
    p = sl.shapes.add_picture(os.path.join(GIF, gif + ".gif"), Inches(8.95), Inches(0.2), height=Inches(h))
    p._element.nvPicPr.cNvPr.set("descr", head + " 앱 화면 움직이는 그림")


# 1. 표지
sl = new()
circles(sl, [((9.0, 0.9, 3.4), HR), ((11.6, 0.45, 1.25), LIME), ((8.25, 4.75, 1.6), MINT), ((10.4, 3.95, 2.3), LAV), ((7.55, 6.3, 0.75), ORANGE)])
text(sl, 0.85, 1.75, 7.6, 0.6, "자버 급여명세서", 28, color=MUTE)
text(sl, 0.85, 2.4, 7.6, 1.3, "급여 비서", 66, bold=True)
text(sl, 0.85, 3.85, 7.3, 0.6, "어떤 양식이 와도, 읽어 냅니다", 26, bold=True)
pill(sl, 0.85, 4.95, 3.15, 0.55, "팀 유일 · 최종 발표", 17, INK, WHITE)
text(sl, 0.85, 5.7, 6, 0.4, "2026. 12. 17.", 15, color=MUTE)

# 2~4. 서비스
movie("1_비서", 1, LIME, "채팅하듯 쓰는 급여 비서", [
    ("처음 한 번, 채팅으로 설정", "메일을 연결하거나, 받은 파일만 올려도 돼요"),
    ("급여대장이 오면 확인하고 보내기", "누르기 전에는 나가지 않아요"),
    ("“이번 달 얼마야?”", "궁금하면 채팅으로 물어보기")])
movie("2_연락", 2, HR, "막히면, 전문가에게 바로", [
    ("이상한 곳을 짚어 주고", "계산과 5,000원 차이 나는 한 명만"),
    ("질문을 대신 써 주고", "몇 행 몇 열인지까지"),
    ("세무사·노무사에게 바로 전화", "메일도 버튼 하나로")], "새로 추가")
movie("3_이의제기", 3, MINT, "직원도 바로 묻기", [
    ("명세서에서 ‘이상해요’", "직원 휴대폰에서 바로"),
    ("“식대 10만 원이 빠졌어요”", "고르고 한 줄만 적으면 끝"),
    ("사장님에게 할 일로", "세무사에게 물을지는 사장님이"),
    ("바뀐 한 명에게만 다시", "식대 0원 → 100,000원")])

# 5. 도전
sl = new()
title(sl, "AI에 안 보내고, 우리 힘으로 읽어 보자", "승부는 하나, 어떤 양식이 와도 제대로 읽는가")
for i, (lab, head, sub, col) in enumerate([
        ("처음", "우리가 만든\n시스템으로만", "AI는 부를 때마다 비용\n급여대장은 개인정보", LIME),
        ("부딪힌 벽", "양식은\n끝이 없다", "규칙을 만들면\n또 새로운 모양이 온다", ORANGE),
        ("바꾼 생각", "우리가 먼저,\n막힐 때만 AI", "비용도, 나가는 정보도\n꼭 필요한 만큼만", HR)]):
    x = 0.75 + i * 4.08
    card(sl, x, 2.35, 3.68, 3.95, col, radius=0.08)
    pill(sl, x + 0.3, 2.65, 1.6, 0.48, lab, 17, WHITE)
    text(sl, x + 0.3, 3.4, 3.2, 1.3, head, 30, bold=True)
    text(sl, x + 0.3, 5.05, 3.2, 0.9, sub, 18)
    if i < 2:
        text(sl, x + 3.66, 4.0, 0.44, 0.6, "→", 24, bold=True, color=MUTE, align=C)

# 6. 읽는 순서
sl = new()
title(sl, "아는 길은 그냥, 모르는 길만 AI에게")
for i, (num, nm, like, what, tag, col) in enumerate([
        ("1", "우리 규칙", "늘 가던 길", "흔한 양식은 바로 읽어요\n밖으로 나가는 정보 없음", "AI 비용 0원", LIME),
        ("2", "객관식 AI · Cascade", "보기에서 고르기", "“기본급? 식대?”\n고르기만 해서 빠르고 싸요", "203초 → 8초", HR),
        ("3", "큰 AI · ReAct", "탐정 부르기", "그래도 막히면\nOpenAI가 단서를 찾아요", "끝까지 막힌 파일만", LAV)]):
    x = 0.75 + i * 4.08
    card(sl, x, 1.6, 3.68, 3.1, col, radius=0.08)
    text(sl, x + 0.3, 1.78, 3.2, 0.4, f"{num}  {nm}", 17, bold=True)
    text(sl, x + 0.3, 2.2, 3.3, 0.7, like, 29, bold=True)
    text(sl, x + 0.3, 2.95, 3.25, 0.9, what, 17)
    pill(sl, x + 0.3, 4.0, 3.08, 0.48, tag, 17, WHITE)
    if i < 2:
        text(sl, x + 3.66, 2.8, 0.44, 0.6, "→", 24, bold=True, color=MUTE, align=C)
card(sl, 0.75, 4.95, 7.76, 1.75, GRAYCARD, radius=0.1)
text(sl, 1.05, 5.1, 7.2, 0.4, "OpenGateway · 칸 제목만 보내는 방식도 시험", 19, bold=True)
text(sl, 1.05, 5.57, 0.9, 0.4, "보냄", 15, color=MUTE)
for i, t in enumerate(["기본급", "식대", "소득세"]):
    pill(sl, 1.95 + i * 1.15, 5.53, 1.05, 0.4, t, 12, MINT)
text(sl, 1.05, 6.12, 0.9, 0.4, "안 보냄", 15, color=MUTE)
for i, t in enumerate(["이름", "생년월일", "금액"]):
    pill(sl, 1.95 + i * 1.15, 6.08, 1.05, 0.4, t, 12, WHITE, MUTE)
text(sl, 5.6, 5.48, 2.8, 0.5, "표 48개 모두 정답", 18, bold=True)
text(sl, 5.6, 5.95, 2.8, 0.5, "12.4센트 → 0.34센트", 18, bold=True, color=BLUE)
card(sl, 8.91, 4.95, 3.68, 1.75, INK, radius=0.1)
text(sl, 8.91, 4.95, 3.68, 1.75, "금액은 AI가 쓰지 않고\n원본 칸에서 그대로", 20, bold=True, color=WHITE, align=C, anchor=MSO_ANCHOR.MIDDLE)
foot(sl, "출처(가상 자료): docs/23 §3 시험 파일 5개, 탐정 방식 → 객관식 · docs/33 §4 같은 제목 분류를 OpenAI → OpenGateway Ergo · 실제 적용 전 계약·처리 위치 확인 필요")

# 7. 가장 힘들었던 양식
RED = RGBColor(0xD9, 0x3A, 0x2B)
sl = new()
title(sl, "가장 힘들었던 건, 0이 사라지는 스캔")
card(sl, 0.75, 1.6, 7.76, 4.35, MINT, radius=0.06)
for i, (lab, t, col) in enumerate((("종이에 적힌 값", "200,000", INK), ("컴퓨터가 읽은 값", "20,000", RED))):
    card(sl, 1.05 + i * 3.63, 1.9, 3.53, 1.3, WHITE, radius=0.1)
    text(sl, 1.05 + i * 3.63, 2.02, 3.53, 0.35, lab, 15, color=MUTE, align=C)
    text(sl, 1.05 + i * 3.63, 2.36, 3.53, 0.75, t, 38, bold=True, color=col, align=C)
text(sl, 1.05, 3.42, 3.0, 0.5, "그래서 자리를 쟀어요", 20, bold=True)
for k, t in enumerate("20000?"):
    q = t == "?"
    shape(sl, MSO_SHAPE.RECTANGLE, 4.3 + k * 0.65, 3.38, 0.58, 0.62, ORANGE if q else WHITE, RED if q else LINE)
    text(sl, 4.3 + k * 0.65, 3.38, 0.58, 0.62, t, 22, bold=True, color=RED if q else INK, align=C, anchor=MSO_ANCHOR.MIDDLE)
text(sl, 1.05, 4.18, 7.2, 0.4, "숫자 6개 자리인데 5개만 읽혔다 → 그 칸만 다시 읽기", 17)
text(sl, 1.05, 4.75, 4.2, 1.0, "51 → 104명", 46, bold=True)
text(sl, 5.3, 5.0, 3.1, 0.7, "새 스캔 20개, 131명 중\n이름·금액이 다 맞은 사람", 15)
for i, (head, how, n, u, col) in enumerate((
        ("두 쪽으로 갈라진 사람", "이름은 4쪽, 월급은 5쪽 → 다시 잇기", "9 → 72", "파일 72개 중", LIME),
        ("한 덩어리로 붙은 칸", "워드를 PDF로 바꾸면 생겨요 → 다시 떼기", "23 → 160", "파일 160개 중", HR))):
    y = 1.6 + i * 2.25
    card(sl, 8.83, y, 3.76, 2.1, col, radius=0.1)
    text(sl, 9.08, y + 0.15, 3.4, 0.4, head, 19, bold=True)
    text(sl, 9.08, y + 0.56, 3.45, 0.4, how, 12.5)
    text(sl, 9.08, y + 0.93, 3.4, 0.7, n, 34, bold=True)
    text(sl, 9.08, y + 1.62, 3.4, 0.35, u, 14)
card(sl, 0.75, 6.12, 11.84, 0.62, INK, radius=0.35)
text(sl, 0.75, 6.12, 11.84, 0.62, "까다로운 파일 16개 · 116명에서 틀린 채로 확정한 것 0건", 21, bold=True, color=WHITE, align=C, anchor=MSO_ANCHOR.MIDDLE)
foot(sl, "출처: docs/33 §1(Word에서 내보낸 PDF), docs/37(새 가상 스캔 20개, 팀 제작 시험 파일) · 제출 후 개선판 · 가상 자료라 실제 사업장 정확도가 아님 · 스캔은 사람이 확인")

# 8. 마무리
sl = new()
circles(sl, [((11.0, 0.5, 1.9), LAV), ((12.0, 5.9, 0.9), MINT), ((10.5, 2.1, 0.7), LIME)])
text(sl, 0.85, 0.9, 10, 0.6, "AI를 많이 쓰는 팀이 아니라", 26, color=MUTE)
text(sl, 0.85, 1.55, 10.2, 2.0, "꼭 필요할 때만\nAI를 쓰는 팀", 54, bold=True)
for i, (a, b, col) in enumerate([
        ("먼저", "우리 힘으로 읽고", LIME),
        ("막히면", "AI에게 묻고", HR),
        ("그래도 모르면", "사람에게 묻습니다", MINT)]):
    x = 0.85 + i * 3.95
    card(sl, x, 4.15, 3.65, 1.5, col)
    text(sl, x + 0.3, 4.35, 3.1, 0.4, a, 18)
    text(sl, x + 0.3, 4.78, 3.2, 0.6, b, 25, bold=True)
text(sl, 0.85, 6.4, 8, 0.5, "감사합니다 · 팀 유일", 20, bold=True, color=MUTE)

assert len(NOTES) == len(prs.slides), (len(NOTES), len(prs.slides))
prs.core_properties.title, prs.core_properties.author = "급여 비서 최종 발표", "팀 유일"
prs.save(OUT)
print(OUT, len(prs.slides), "장", round(os.path.getsize(OUT) / 1e6, 1), "MB")
