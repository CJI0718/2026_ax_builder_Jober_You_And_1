import csv, io, openpyxl, pdfplumber
from PIL import Image, ImageDraw, ImageFont
RAW = "C:/Users/CJI/dev/2026_ax_builder_Jober_You_And_1/data/raw/"
F = ImageFont.truetype(r"C:\Windows\Fonts\malgun.ttf", 15)
FB = ImageFont.truetype(r"C:\Windows\Fonts\malgunbd.ttf", 15)

def sheet_img(rows, out, colw=104, rowh=30, maxc=9, maxr=9, hdr_rows=()):
    rows = [r[:maxc] for r in rows[:maxr]]
    nc = max(len(r) for r in rows)
    W = 46 + colw * nc; H = 30 + rowh * len(rows)
    im = Image.new("RGB", (W, H), "white"); d = ImageDraw.Draw(im)
    d.rectangle([0, 0, W, 30], fill=(232, 236, 241)); d.rectangle([0, 0, 46, H], fill=(232, 236, 241))
    for c in range(nc):
        d.text((46 + c * colw + colw / 2 - 5, 6), chr(65 + c), font=F, fill=(90, 100, 115))
    for r, row in enumerate(rows):
        y = 30 + r * rowh
        d.text((16, y + 6), str(r + 1), font=F, fill=(90, 100, 115))
        if r in hdr_rows:
            d.rectangle([46, y, W, y + rowh], fill=(234, 242, 251))
        for c in range(nc):
            v = row[c] if c < len(row) else ""
            v = "" if v is None else (f"{v:,}" if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v))
            x = 46 + c * colw
            d.rectangle([x, y, x + colw, y + rowh], outline=(214, 220, 228))
            t = v
            while t and d.textlength(t, font=F) > colw - 10:
                t = t[:-1]
            num = v.replace(",", "").replace("-", "").isdigit()
            d.text((x + colw - 6 - d.textlength(t, font=F) if num else x + 5, y + 6), t, font=FB if r in hdr_rows else F, fill=(32, 43, 54))
    im.save(out)

# csv: 카페소라결
raw = open(RAW + "카페소라결_급여대장_2026-11.csv", "rb").read()
try:
    txt = raw.decode("utf-8-sig")
except UnicodeDecodeError:
    txt = raw.decode("cp949")
rows = list(csv.reader(io.StringIO(txt)))
sheet_img(rows, "img/in_csv.png", hdr_rows=(1,))
# xlsx: 라임결 (2행1인, 나하고 출력)
wb = openpyxl.load_workbook(RAW + "급여대장출력_20261124153012.xlsx", data_only=True); ws = wb.worksheets[0]
rows = [[c for c in r] for r in ws.iter_rows(values_only=True)]
rows = [r for r in rows if any(v not in (None, "") for v in r)]
sheet_img(rows, "img/in_xlsx.png", hdr_rows=(2, 3), maxr=10)
print([r[:6] for r in rows[:4]])
# pdf: 말랑솔
with pdfplumber.open(RAW + "말랑솔분식_급여대장_2026-11.pdf") as pdf:
    pg = pdf.pages[0]
    im = pg.to_image(resolution=130).original.convert("RGB"); w, h = im.size; im.crop((0, 0, w, int(h * 0.34))).save("img/in_pdf.png")
print("ok")
