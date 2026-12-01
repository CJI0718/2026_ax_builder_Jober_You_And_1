"""새 형식 시험 파일 만들기 (한 번만): 워드 → 한글(hwpx·hwp), 엑셀 → xls, 표 그림 → png·스캔 PDF.

사용: python -m jober_payroll.make_fixtures   → tests/data/formats/
- hwpx·hwp는 이 PC의 한글(아래아한글)로, xls는 엑셀로 저장한다 (자동화). 두 프로그램이 없으면 그 형식만 건너뛴다.
- 만든 파일은 저장소에 넣어 두고 시험은 그 파일로 한다 → 시험 PC에는 한글·엑셀이 없어도 된다.
- 금액은 카페소라결 배포 가상 데이터 5명 그대로 (정답 = 카페소라결 csv를 읽은 결과).
"""
from __future__ import annotations

import csv
import io
import os
import subprocess
import sys
import tempfile

from .grid import read_text

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
RAW = os.path.join(REPO, "data", "raw")
OUT = os.path.join(REPO, "tests", "data", "formats")
STEM = "카페소라결_급여대장_2026-11"

_HWP_PS1 = r'''param([string]$In, [string]$Out, [string]$Fmt)
$ErrorActionPreference = "Stop"
$hwp = New-Object -ComObject HWPFrame.HwpObject
try { $null = $hwp.RegisterModule("FilePathCheckDLL", "FilePathCheckerModule") } catch {}
$hwp.XHwpWindows.Item(0).Visible = $false
$ok0 = $hwp.Open($In, "", "forceopen:true;versionwarning:false")
$ok1 = $false
if ($ok0) { $ok1 = $hwp.SaveAs($Out, $Fmt, "") }
$hwp.Clear(1); $hwp.Quit()
if (-not $ok1) { throw "hwp save failed" }
'''
_XLS_PS1 = r'''param([string]$In, [string]$Out)
$ErrorActionPreference = "Stop"
$xl = New-Object -ComObject Excel.Application
$xl.DisplayAlerts = $false
try { $wb = $xl.Workbooks.Open($In); $wb.SaveAs($Out, 56); $wb.Close($false) } finally { $xl.Quit() }
'''


def cafe():
    text, _ = read_text(os.path.join(RAW, STEM + ".csv"))
    rows = list(csv.reader(io.StringIO(text)))
    return rows[0][0], rows[1], [r for r in rows[2:] if r and r[0]]


def make_docx(path):
    import docx
    from docx.shared import Pt
    title, header, body = cafe()
    d = docx.Document()
    d.add_paragraph(title)
    d.add_paragraph("작성: 테스트용 (가상 데이터)")
    t = d.add_table(rows=1 + len(body), cols=len(header))
    t.style = "Table Grid"
    for c, h in enumerate(header):
        t.cell(0, c).text = h
    for r, row in enumerate(body, 1):
        for c, v in enumerate(row):
            t.cell(r, c).text = v
    for row in t.rows:
        for cell in row.cells:
            for p in cell.paragraphs:
                for run in p.runs:
                    run.font.size = Pt(7)
    d.save(path)


def make_png(path, scan=False):
    """표를 그림으로 그린다. scan=True면 살짝 기울이고 잡티를 넣어 스캔본처럼."""
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
    import random
    title, header, body = cafe()
    f = ImageFont.truetype(r"C:\Windows\Fonts\malgun.ttf", 22)
    fb = ImageFont.truetype(r"C:\Windows\Fonts\malgunbd.ttf", 22)
    cw = [150 if i < 3 else 128 for i in range(len(header))]
    W = sum(cw) + 80
    rh = 46
    H = 200 + rh * (len(body) + 1) + 80
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    d.text((40, 40), title, font=ImageFont.truetype(r"C:\Windows\Fonts\malgunbd.ttf", 30), fill="black")
    y = 150
    for r, row in enumerate([header] + body):
        x = 40
        for c, v in enumerate(row):
            d.rectangle([x, y, x + cw[c], y + rh], outline="black")
            font = fb if r == 0 else f
            tw = d.textlength(v, font=font)
            tx = x + cw[c] - tw - 8 if r and v.replace(",", "").replace(".", "").isdigit() else x + 8
            d.text((tx, y + 9), v, font=font, fill="black")
            x += cw[c]
        y += rh
    if scan:
        rnd = random.Random(3)
        px = im.load()
        for _ in range(W * H // 400):
            px[rnd.randrange(W), rnd.randrange(H)] = (rnd.randrange(120, 200),) * 3
        im = im.rotate(0.6, resample=Image.BICUBIC, expand=True, fillcolor="white").filter(ImageFilter.GaussianBlur(0.6))
    im.save(path)


def _ps(script, *args):
    fd, p = tempfile.mkstemp(suffix=".ps1"); os.close(fd)
    with open(p, "w", encoding="utf-8-sig") as f:
        f.write(script)
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", p, *args],
                           capture_output=True, timeout=180)
        return r.returncode == 0, r.stderr.decode("utf-8", "replace")[-300:]
    finally:
        os.remove(p)


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    os.makedirs(OUT, exist_ok=True)
    docx_p = os.path.join(OUT, f"{STEM}_F1_워드.docx")
    make_docx(docx_p); print("docx", docx_p)
    for fmt, ext in (("HWPX", "hwpx"), ("HWP", "hwp")):
        p = os.path.join(OUT, f"{STEM}_F2_한글.{ext}")
        for _ in range(3):                           # 한글이 앞 작업을 다 닫기 전이면 실패할 수 있어 몇 번 다시
            ok, err = _ps(_HWP_PS1, "-In", docx_p, "-Out", p, "-Fmt", fmt)
            if ok:
                break
            import time; time.sleep(3)
        print(ext, "ok" if ok else f"건너뜀 (한글 없음/실패: {err.strip()[-120:]})")
    xlsx = os.path.join(tempfile.gettempdir(), f"{STEM}_tmp.xlsx")
    import openpyxl
    title, header, body = cafe()
    wb = openpyxl.Workbook(); ws = wb.active
    ws.append([title]); ws.append(header)
    for row in body:
        ws.append(row)
    wb.save(xlsx)
    p = os.path.join(OUT, f"{STEM}_F3_옛엑셀.xls")
    ok, err = _ps(_XLS_PS1, "-In", xlsx, "-Out", p)
    os.remove(xlsx)
    print("xls", "ok" if ok else f"건너뜀 (엑셀 없음/실패: {err.strip()[-120:]})")
    make_png(os.path.join(OUT, f"{STEM}_F4_표그림.png")); print("png")
    make_png(os.path.join(OUT, f"{STEM}_F5_스캔사진.png"), scan=True); print("scan png")
    import fitz
    from PIL import Image
    img = os.path.join(OUT, f"{STEM}_F5_스캔사진.png")
    jpg = os.path.join(tempfile.gettempdir(), "scan_tmp.jpg")
    Image.open(img).convert("L").save(jpg, quality=70)   # 스캐너처럼 흑백 JPEG (파일 크기도 작게)
    doc = fitz.open(); pix = fitz.Pixmap(jpg)
    pg = doc.new_page(width=pix.width * 72 / 200, height=pix.height * 72 / 200)
    pg.insert_image(pg.rect, filename=jpg)
    doc.save(os.path.join(OUT, f"{STEM}_F6_스캔본.pdf"), deflate=True); os.remove(jpg); print("scan pdf")


if __name__ == "__main__":
    main()
