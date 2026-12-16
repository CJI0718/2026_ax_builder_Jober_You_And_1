"""원본 조각은 선택한 직원 금액과 같은 좌표·같은 파일일 때만 검토 화면에 표시한다."""
from base64 import b64decode
from dataclasses import replace
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

import pytest
from PIL import Image

from jober_payroll import grid, ocr, review
from jober_payroll.schema import Amount, Employee, PayrollRecord, LineItem, ItemKind
from jober_payroll.scan_preview import previews


def tokens(row, labels):
    return [dict(text=label, x0=i*80+10, x1=i*80+57, top=row*30, bottom=row*30+11)
            for i, label in enumerate(labels)]


def lines():
    return [tokens(1, ["성명", "기본급", "식대", "공제총액", "실지급액", "사번"]),
            tokens(2, ["가나다", "30,000", "2,000", "4,000", "28,000", "0102"]),
            tokens(3, ["라사아", "40,000", "1,000", "5,000", "36,000", "0203"])]


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setattr(ocr, "skew_angle", lambda im: 0.0)
    file = tmp_path/"sample.png"
    with Image.new("RGB", (500, 200), "white") as im:
        im.paste("#072776", (330, 90, 377, 101))
        exif = Image.Exif()
        exif[315] = "private"
        im.save(file, exif=exif)
    g = grid._pdf_grid(file.name, 1, lines(), cluster=True)
    g.kind = "ocr"
    monkeypatch.setattr(review, "_grids", lambda path: [g])
    rec = PayrollRecord("id", file.name, "가로표", "가상", "", "2026-08", "", None, "", Employee("라사아"),
                        file_sha=review.file_sha(file), row_source=g.cell(3, 1).ref,
                        net=Amount(Decimal(36000), g.cell(3, 5).ref))
    return file, rec, g


def decode(uri):
    header, data = uri.split(",")
    assert header == "data:image/png;base64"
    return Image.open(BytesIO(b64decode(data)))


def test_shows_no_image_by_default_or_for_other_employee(case):
    path, rec, g = case
    tables = [SimpleNamespace(sheet=g.sheet, layout="가로표", header_row=1)]
    default = review.original_window(path, rec, tables)
    assert not default["has_scans"] and "data:image" not in str(default)
    win = review.original_window(path, rec, tables, scan_previews=True)
    assert "가나다" not in str(win) and "28,000" not in str(win)
    assert [r["location"] for r in win["rows"]] == ["1쪽 1행", "1쪽 3행"]
    cells = [c for row in win["rows"] for c in row["cells"] if c.get("scan")]
    assert len(cells) == 1 and cells[0]["v"] == "36,000"
    with decode(cells[0]["scan"]) as im:
        assert im.size == (49, 13) and im.getpixel((5, 5)) == (7, 39, 118)
        assert not im.getexif()


@pytest.mark.parametrize("fault", ["no_sha", "stale", "other_row", "other_page", "identity", "shared",
                                    "transposed", "oversized", "outside", "empty", "broken"])
def test_ambiguous_or_missing_evidence_is_omitted(case, fault):
    path, rec, g = case
    if fault == "no_sha":
        rec.file_sha = ""
    elif fault == "stale":
        Image.new("RGB", (500, 200), "black").save(path)
    elif fault == "other_row":
        rec.net.source = g.cell(2, 5).ref
    elif fault == "other_page":
        ref = replace(rec.net.source, page=2)
        g.cells[3, 5] = replace(g.cell(3, 5), ref=ref)
        rec.net.source = ref
    elif fault == "identity":
        rec.identity_conflicts["사번"] = [rec.net.source]
    elif fault == "shared":
        rec.items = [LineItem(ItemKind.PAY, label, label, rec.net) for label in ("식대", "상여")]
    elif fault == "transposed":
        rec.layout = "전치형"
    elif fault == "oversized":
        g.scan_boxes[3, 5] = 0, 0, 500, 200
    elif fault == "outside":
        g.scan_boxes[3, 5] = -10, 0, 10, 10
    elif fault == "empty":
        g.scan_boxes.clear()
    elif fault == "broken":
        path.write_bytes(b"bad file")
        rec.file_sha = review.file_sha(path)
    win = review.original_window(path, rec, [], scan_previews=True)
    assert win and not win["has_scans"] and "data:image" not in str(win)


def test_multiple_words_in_one_amount_column():
    words = lines()
    words[2].append(dict(text="00", x0=376, x1=380, top=90, bottom=101))
    g = grid._pdf_grid("demo", 1, words, cluster=True)
    assert (3, 5) not in g.scan_boxes and (2, 5) in g.scan_boxes


@pytest.mark.parametrize("ext", ["tiff", "pdf"])
def test_select_page_and_resolution(case, ext):
    path, rec, g = case
    path = path.with_suffix("."+ext)
    if ext == "tiff":
        frames = [Image.new("RGB", (500, 200), color) for color in ("black", "white")]
        frames[0].save(path, save_all=True, append_images=frames[1:])
    else:
        import pymupdf
        with pymupdf.open() as doc:
            for color in ((0, 0, 0), (1, 1, 1)):
                page = doc.new_page(width=250, height=100)
                page.draw_rect(page.rect, fill=color)
            doc.save(path)
        g.scan_dpi = 144
    rec.file_sha = review.file_sha(path)
    rec.row_source = replace(rec.row_source, page=2)
    rec.net.source = replace(rec.net.source, page=2)
    refs = {rec.row_source: (3, 1), rec.net.source: (3, 5)}
    crops = previews(path, rec, g, refs, set())
    with decode(crops[3, 5]) as im:
        assert im.getpixel((10, 5)) == (255, 255, 255)
