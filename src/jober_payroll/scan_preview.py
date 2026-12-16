"""검토 화면에서만 사용하는 스캔 금액 조각. 파일·페이지 전체를 응답이나 저장소에 담지 않는다."""
from __future__ import annotations

import base64
import hashlib
from io import BytesIO
import math
from pathlib import Path


def _page(data, number, dpi):
    from PIL import Image
    from .ocr import _aligned

    if dpi:
        import pymupdf
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            pix = doc[number - 1].get_pixmap(dpi=dpi)
            src = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
            return _aligned(src)
    with Image.open(BytesIO(data)) as src:
        if getattr(src, "n_frames", 1) > 1:
            src.seek(number - 1)
            return _aligned(src.convert("RGB"))
        if number == 1:
            return _aligned(src)


def _clip(im, box):
    left, top, right, bottom = box
    if not (0 <= left < right <= im.width and 0 <= top < bottom <= im.height):
        return
    if not (2 <= right - left <= min(900, im.width / 3) and 4 <= bottom - top <= min(180, im.height / 6)):
        return
    # 글자 외곽만 여유를 두고 메타데이터(EXIF·썸네일 포함)를 전달하지 않는다.
    rect = (max(0, math.floor(left) - 1), max(0, math.floor(top) - 1),
            min(im.width, math.ceil(right) + 1), min(im.height, math.ceil(bottom) + 1))
    part = im.crop(rect)
    part.info.clear()
    output = BytesIO()
    part.save(output, format="PNG")
    return "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii")


def previews(path, rec, grid, refs, excluded):
    """같은 파일·쪽·직원 행의 단독 금액에 한정한다. 실패하면 기존 검토 흐름을 유지한다."""
    source = rec.row_source
    if not rec.file_sha or not source.page or source.page < 1 or not grid.scan_boxes:
        return {}
    amounts = [rec.gross, rec.deduction_total, rec.net, *(i.amount for i in rec.items if not i.synthetic)]
    boxes = {}
    for amount in amounts:
        ref = amount.source if amount else None
        if (not ref or ref not in refs or ref == source or ref in excluded
                or ref.page != source.page or ref.row != source.row or refs[ref][0] != refs[source][0]):
            continue
        if box := grid.scan_boxes.get(refs[ref]):
            boxes[refs[ref]] = box
    if not boxes:
        return {}
    try:
        data = Path(path).read_bytes()
        if hashlib.sha1(data).hexdigest()[:12] != rec.file_sha:
            return {}
        page = _page(data, source.page, grid.scan_dpi)
        if page is not None:
            with page:
                return {pos: encoded for pos, box in boxes.items() if (encoded := _clip(page, box))}
    except (OSError, ImportError, IndexError, ValueError, RuntimeError, EOFError):
        pass
    return {}
