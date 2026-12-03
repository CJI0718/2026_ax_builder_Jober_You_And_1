"""2차 발표 백업 영상: 시연 4편을 1920×1080 흰 바탕 가운데에 놓고 장면 번호 꼬리표를 붙여 한 파일로 잇는다.
PPT 영상이 안 돌 때 이 파일 하나만 틀고 말하면 된다.

사용: .venv/Scripts/python.exe presentation/scripts/backup_video_1203.py
"""
import io, os, subprocess, sys

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
DIR = os.path.join(HERE, "..", "2026-12-03_2차발표")
VID = os.path.join(DIR, "영상")
OUT = os.path.join(DIR, "2026-12-03_2차발표_시연영상_백업.mp4")
SC = [("1_초기설정.mp4", "1  초기 설정"), ("2_평소화면.mp4", "2  평소 화면"),
      ("3_이의제기_수정본.mp4", "3  이의제기가 왔을 때"), ("4_평소와다른파일.mp4", "4  평소와 다른 파일")]
W, H, FPS = 1920, 1080, 25
F = ImageFont.truetype(os.path.join("C:" + os.sep, "Windows", "Fonts", "malgunbd.ttf"), 40)

ff = imageio_ffmpeg.get_ffmpeg_exe()
p = subprocess.Popen([ff, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
                      "-i", "-", "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p",
                      "-movflags", "+faststart", OUT], stdin=subprocess.PIPE)
for fname, title in SC:
    rd = imageio_ffmpeg.read_frames(os.path.join(VID, fname))
    meta = next(rd)
    vw, vh = meta["size"]
    base = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(base)
    tw = d.textlength(title, font=F)
    x0 = 60 if vw > 1000 else 120
    d.rounded_rectangle([x0, 60, x0 + tw + 60, 130], radius=35, fill=(17, 17, 17))
    d.text((x0 + 30, 68), title, font=F, fill="white")
    ox = (W - vw) // 2 + (180 if vw < 1000 else 150)
    for raw in rd:
        im = base.copy()
        im.paste(Image.frombytes("RGB", (vw, vh), raw), (ox, 0))
        p.stdin.write(im.tobytes())
p.stdin.close(); p.wait()
print("→", OUT)
