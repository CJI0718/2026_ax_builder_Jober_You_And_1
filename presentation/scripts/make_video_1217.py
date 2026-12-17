"""백업용 전체 시연 영상(소리 없음): 실제 앱 화면을 자막과 함께 차례로 보여 준다.
화면은 check_season.py --shots 와 추가 캡처(모두 가상 자료). 사용: python presentation/scripts/make_video_1217.py <shots 폴더> <extra 폴더>"""
import glob, json, os, subprocess, sys
import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

SHOTS, EXTRA = sys.argv[1:3]
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
OUT = os.path.join(ROOT, "presentation", "2026-12-17_최종발표", "★★시연영상_백업.mp4")
html = open(glob.glob(os.path.join(ROOT, "outputs", "final", "*2027*.html"))[0], encoding="utf-8").read()
HIT = {s["name"]: s["hit"] for s in json.JSONDecoder().raw_decode(html[html.index("const steps=") + 12:])[0]}
HIT["way"], HIT["ask"] = [138 / 390, 434 / 844, 141 / 390, 44 / 844], [332 / 390, 786 / 844, 46 / 390, 46 / 844]
W, H, FPS = 1920, 1080, 25
F = lambda n, b=False: ImageFont.truetype(f"C:/Windows/Fonts/malgun{'bd' if b else ''}.ttf", n)
Y, B, G, P, O = "#EBFF71", "#95AEF8", "#74FB9B", "#CDADF7", "#F4AB68"

CH = [
    ("처음 설정", Y, [
        ("way", "급여대장을 받는 방법 두 가지", "메일을 연결하거나, 파일을 직접 올려요"),
        ("uploaded", "파일 하나로 회사와 직원을 찾아요", "엑셀 · CSV · PDF · 한글 · 워드 · 사진"),
        ("done", "설정 끝", "이제 채팅하듯 쓰면 됩니다")]),
    ("매달 보내기", B, [
        ("jan-review", "이번 달 급여가 한눈에", "확인할 일이 없으면 바로 보내기로"),
        ("jan-send", "누구에게 얼마인지 보고 보내기", "누르기 전에는 나가지 않아요. 예약도 돼요"),
        ("+payslip", "직원이 받는 임금명세서", "지급 · 공제 · 계산방법까지"),
        ("ask", "“이번 달 얼마야?”", "궁금하면 채팅으로 물어봐요"),
        ("answer", "바로 보여 줘요", "직원별 금액과 이 달에 있었던 일")]),
    ("처음 보는 항목", P, [
        ("feb", "처음 보는 ‘시간외수당’", "모르는 이름은 짐작하지 않고 물어봐요"),
        ("feb-review", "한 번 정하면 다음 달부터 자동", "같은 질문을 또 하지 않아요")]),
    ("금액이 안 맞을 때", O, [
        ("mar", "5,000원 차이를 찾았어요", "맞는 네 명은 확정, 한 명만 확인"),
        ("mar-draft", "세무사에게 보낼 질문을 대신 써요", "몇 행 몇 열인지까지"),
        ("contacts", "전화와 메일도 바로", "저장해 둔 세무사 · 노무사 연락처"),
        ("mar-review", "수정본이 오면 다시 확인", "해결된 문의를 알려 줘요")]),
    ("새 직원 · 동명이인", G, [
        ("apr", "새 직원과 같은 이름을 구별해요", "생년월일이 다르면 다른 사람"),
        ("apr-save", "새 직원 번호 채우기", "급여대장에서 이름과 생년월일을 가져와요"),
        ("apr-inbox", "같은 이름도 각자에게", "두 김영우 님이 서로 다른 명세서를 받아요")]),
    ("직원 이의제기", B, [
        ("may-notice", "직원 휴대폰에서 ‘이상해요’", "명세서에서 바로 눌러요"),
        ("may-dispute", "“식대 10만 원이 빠졌어요”", "고르고 한 줄만 적으면 끝"),
        ("may-request", "사장님에게 할 일로 떠요", "세무사에게 물을지는 사장님이 정해요"),
        ("may-mail", "문의 메일 초안", "직원이 한 말과 원본 금액을 함께"),
        ("may-fix-review", "고친 파일이 도착", "무엇이 바뀌었는지 먼저 비교해요"),
        ("may-fix-send", "바뀐 한 명에게만 다시", "식대 0원 → 100,000원")]),
    ("이상한 줄", O, [
        ("jun", "‘테스트’라는 줄이 섞였어요", "평소와 다른 점을 짚어 줘요"),
        ("jun-mail", "사무소에 확인 요청", "위치와 금액을 담아 초안을 써요"),
        ("end", "여섯 달 급여가 모두 정리됐어요", "지난달 카드는 아래에 쌓여요")]),
    ("메뉴 구석구석", Y, [
        ("+menu", "메뉴 하나에 다 있어요", "설정 · 보관함 · 연락처 · 직접 올리기"),
        ("+archive", "보관함", "달마다 무엇을 받고 보냈는지 찾아요"),
        ("+row", "원본 대조", "금액마다 원본 몇 행 몇 열인지"),
        ("+roster", "직원 명부", "엑셀 명부도 가져올 수 있어요"),
        ("+settings", "설정 고치기", "받는 방법 · 사무소 · 보내는 시각")]),
    ("PC에서도", P, [
        ("*pc-review", "PC 화면: 확인할 항목만 모아 보기", "원본과 나란히 대조하고, 확정된 사람부터 보내요"),
        ("*pc-admin", "세무사 · 노무사용 거래처 현황", "여러 회사를 한 화면에서 검토해요"),
        ("*pc-sent", "발송 이력", "누구에게 언제 얼마를 보냈는지 남아요 (모의 발송)")]),
]


def card(big, small, col):
    im = Image.new("RGB", (W, H), "white"); d = ImageDraw.Draw(im)
    for x, y, r, c in ((1560, 300, 230, B), (1700, 660, 170, P), (1330, 820, 110, G), (1760, 130, 90, Y)):
        d.ellipse((x - r, y - r, x + r, y + r), fill=c)
    d.text((130, 400), big, font=F(92, True), fill="#111111")
    d.text((134, 550), small, font=F(38), fill="#5B6170")
    return im


def scene(name, ch, col, title, sub, r=0):
    im = Image.new("RGB", (W, H), "white"); d = ImageDraw.Draw(im)
    pc = name[0] == "*"; top = 46 if pc else 330
    w = d.textlength(ch, font=F(30, True))
    d.rounded_rectangle((110, top, 110 + w + 60, top + 58), 29, fill=col)
    d.text((140, top + 8), ch, font=F(30, True), fill="#111111")
    n = name.lstrip("+*")
    path = os.path.join(EXTRA, n + ".png") if name[0] in "+*" else glob.glob(os.path.join(SHOTS, f"[0-9][0-9]-{n}.png"))[0]
    shot = Image.open(path).convert("RGB")
    if pc:
        d.text((170 + w + 30, top + 2), title, font=F(38, True), fill="#111111")
        d.text((110, top + 76), sub, font=F(30), fill="#5B6170")
        shot = shot.resize((1520, 855), Image.LANCZOS)
        im.paste(shot, (200, 190)); d.rectangle((199, 189, 1720, 1045), outline="#C9CDD6", width=2)
        return im
    size = 62
    while d.textlength(title, font=F(size, True)) > 1060: size -= 2
    d.text((110, top + 92), title, font=F(size, True), fill="#111111")
    d.text((112, top + 92 + size * 1.6), sub, font=F(36), fill="#5B6170")
    d.text((112, 990), "실제 앱 화면 · 가상 회사 · 메일과 알림톡은 모의", font=F(24), fill="#8A90A0")
    pw, ph = 456, 987; px, py = 1310, 46
    d.rounded_rectangle((px - 13, py - 13, px + pw + 13, py + ph + 13), 64, fill="#111111")
    shot = shot.resize((pw, ph), Image.LANCZOS); m = Image.new("L", shot.size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, pw - 1, ph - 1), 52, fill=255); im.paste(shot, (px, py), m)
    if r and HIT.get(n) and name[0] != "+":
        x, y, ww, hh = HIT[n]; x0, y0, x1, y1 = px + x * pw, py + y * ph, px + (x + ww) * pw, py + (y + hh) * ph
        lay = Image.new("RGBA", im.size, (0, 0, 0, 0)); e = ImageDraw.Draw(lay)
        e.rounded_rectangle((x0 - 6, y0 - 6, x1 + 6, y1 + 6), 28, outline=(79, 110, 247, 255), width=5)
        if r > 1:
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            e.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(79, 110, 247, 150), outline="white", width=4)
        im = Image.alpha_composite(im.convert("RGBA"), lay).convert("RGB")
    return im


seq = [(card("급여 비서", "팀 유일 · 전체 기능 시연", Y), 2.5)]
for ch, col, items in CH:
    for name, t, s in items:
        hit = name[0] not in "+*" and HIT.get(name)
        a = scene(name, ch, col, t, s)
        seq.append((a, 1.2 if hit else (4.2 if name[0] == "*" else 3.4)))
        if hit:
            seq += [(scene(name, ch, col, t, s, 1), 1.7), (scene(name, ch, col, t, s, 32), .18), (scene(name, ch, col, t, s, 22), .3)]
seq.append((card("감사합니다", "팀 유일 · 화면은 모두 가상 자료입니다", Y), 3))

enc = subprocess.Popen([imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                        "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart", OUT],
                       stdin=subprocess.PIPE)
n = 0
for i, (im, sec) in enumerate(seq):
    raw = im.tobytes()
    for _ in range(round(sec * FPS)):
        enc.stdin.write(raw); n += 1
    if i + 1 < len(seq) and sec != .18 and seq[i + 1][1] != .18:
        for k in range(1, 8):
            enc.stdin.write(Image.blend(im, seq[i + 1][0], k / 8).tobytes()); n += 1
enc.stdin.close(); assert enc.wait() == 0
print(sum(len(c[2]) for c in CH), "화면", round(n / FPS), "초", round(os.path.getsize(OUT) / 1e6, 1), "MB")
