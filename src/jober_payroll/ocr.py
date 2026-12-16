"""스캔본·사진 → 단어와 위치 (OCR). 이 PC 안에서만 처리하고 외부로 보내지 않는다.

엔진
- windows: Windows 내장 OCR (Windows.Media.Ocr, 한국어 언어팩). 설치할 것 없음. `ocr_win.ps1`을 PowerShell로 부른다.
- 다른 엔진(Tesseract·RapidOCR 등)은 `ENGINES`에 같은 모양(이미지 경로 → 단어 목록)으로 붙이면 된다.

원칙
- OCR은 숫자를 잘못 읽을 수 있다 (콤마 → 마침표, 콤마 → '|', 차인 → 자인). 그래서 OCR로 읽은 파일의 직원은
  검산이 맞아도 **자동 확정하지 않고** '스캔본(OCR) 대조'로 보류한다 (extract).
- 숫자 토큰만 좁게 고친다: 세 자리 묶음 사이의 '.'·'|'를 콤마로 ('13.970' → '13,970'). 나머지 글자는 그대로 둔다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
_CACHE: dict[str, dict] = {}
TARGET_WIDTH = 2400          # 작은 사진은 이 폭까지 키워서 읽는다 (작은 글자 인식률)
MIN_WIDTH = 2200             # 150dpi A4 가로 표(약 1750px)도 확대하되 큰 스캔은 원본 해상도를 보존한다.


class OcrUnavailable(RuntimeError):
    pass


def _windows(image_path: str, lang: str = "ko") -> dict:
    if sys.platform != "win32" or not shutil.which("powershell"):
        raise OcrUnavailable("Windows 내장 OCR은 Windows에서만 쓸 수 있어요")
    ps1 = os.path.join(HERE, "ocr_win.ps1")
    p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1, "-Image", image_path, "-Lang", lang],
                       capture_output=True, timeout=180)
    if p.returncode != 0:
        msg = p.stderr.decode("utf-8", "replace").strip().splitlines()
        raise OcrUnavailable("Windows OCR 실패: " + (msg[-1] if msg else "알 수 없음"))
    return json.loads(p.stdout.decode("utf-8-sig"))


ENGINES = {"windows": _windows}


def engine_name() -> str | None:
    if sys.platform == "win32" and shutil.which("powershell"):
        return "windows"
    return None


def skew_angle(im, limit=3.0, step=0.1) -> float:
    """스캔 기울기(도) 추정: 작게 줄인 흑백 그림을 조금씩 돌려 가며, 가로줄(글자 줄)이 가장 또렷해지는 각도.
    (행마다 검은 점 수의 분산이 최대인 각도 — 흔히 쓰는 projection profile 방식)"""
    import numpy as np
    from PIL import Image
    g = im.convert("L")
    w = 1000
    g = g.resize((w, max(1, int(g.height * w / g.width))))
    best, best_v = 0.0, -1.0
    a = -limit
    while a <= limit + 1e-9:
        arr = np.asarray(g.rotate(a, resample=Image.BILINEAR, fillcolor=255), dtype=np.uint8) < 128
        v = float(arr.sum(axis=1).var())
        if v > best_v:
            best, best_v = a, v
        a = round(a + step, 3)
    return best


def _prepare(image_path: str, angle: float | None = None, *, low_resolution=False) -> tuple[str, float]:
    """PNG로 바꾸고 작으면 키우고, 기울어졌으면 바로 세운다. 반환: (임시 PNG 경로, 원본 대비 배율).
    기울임을 바로 세우면 좌표는 바로 세운 그림 기준이 된다 (줄·열 복원에는 그쪽이 맞다)."""
    from PIL import Image, ImageOps
    im = Image.open(image_path)
    im = ImageOps.exif_transpose(im).convert("RGB")
    if angle is None:
        angle = skew_angle(im)
    if abs(angle) >= 0.15:
        im = im.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor="white")
    scale = 1.0
    if im.width < MIN_WIDTH:
        width = TARGET_WIDTH
        if low_resolution:
            width = 3600 if im.width < 1100 and im.width >= im.height else 2700
        scale = width / im.width
        im = im.resize((width, int(im.height * scale)), Image.LANCZOS)
    fd, tmp = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    im.save(tmp)
    return tmp, scale


def read_words(image_path: str, *, low_resolution=False) -> tuple[list[dict], str]:
    """이미지 → [{'text','x0','x1','top','bottom'}] (좌표는 원본 이미지 픽셀). 같은 파일은 다시 읽지 않는다."""
    with open(image_path, "rb") as f:
        key = ("low:" if low_resolution else "") + hashlib.sha1(f.read()).hexdigest()
    if key in _CACHE:
        return _CACHE[key]["words"], _CACHE[key]["engine"]
    name = engine_name()
    if not name:
        raise OcrUnavailable("이 PC에 쓸 수 있는 OCR 엔진이 없어요")
    tmp, scale = _prepare(image_path, low_resolution=low_resolution)
    try:
        out = ENGINES[name](tmp)
    finally:
        os.remove(tmp)
    words = []
    for w in out.get("words") or []:
        t = str(w.get("text", "")).strip()
        if t:
            words.append({"text": fix_number(t), "raw": t, "x0": w["x0"] / scale, "x1": w["x1"] / scale,
                          "top": w["top"] / scale, "bottom": w["bottom"] / scale})
    _CACHE[key] = {"words": words, "engine": name}
    return words, name


_GROUPED = re.compile(r"^[-+]?\d{1,3}(?:[.,|｜이]\d{3})+$")


def header_hints(g):
    """제목 한 줄에서만 OCR의 흔한 글자 혼동을 보조한다. 원본 글자와 금액·이름은 그대로 둔다."""
    from dataclasses import replace
    from .headers import norm
    variants = {"지급종액": "지급총액", "공제종액": "공제총액",
                "지급좀액": "지급총액", "공제좀액": "공제총액",
                "소특세": "소득세", "지방소특세": "지방소득세"}
    for row in range(1, min(g.nrows, 20)+1):
        labels = {c: norm(v) for c, v in g.row_values(row)}
        raw = set(labels.values())
        if not (raw & {"성명", "사원명", "직원명", "이름"} and "기본급" in raw):
            continue
        mapped = [variants.get(label, label) for label in labels.values()]
        if len(set(mapped)) != len(mapped) or not {"실지급액", "공제총액", "지급총액"} <= set(mapped):
            continue
        for c, label in labels.items():
            if label in variants:
                g.cells[row, c] = replace(g.cell(row, c), value=variants[label])
                g.notes.append(f"OCR 머리글 '{label}'을 '{variants[label]}' 후보로 읽었어요. 원본과 대조해 주세요.")


def fix_number(t: str) -> str:
    """OCR 숫자 토큰만 좁게: '13.970' · '3|820' · '11이970'(콤마를 '이'로) · '1,093.920' → 콤마.
    소수(예: 127.5)나 글자는 그대로. 이렇게 고쳐도 OCR 파일은 자동 확정하지 않는다."""
    if _GROUPED.match(t):
        return re.sub(r"[.|｜이]", ",", t)
    return t


def join_number(prev: str, new: str) -> str | None:
    """같은 칸에 붙은 두 조각이 한 숫자로 보이면 콤마로 잇는다: '11' + '000' → '11,000'. 아니면 None."""
    if re.fullmatch(r"[-+]?\d{1,3}(?:,\d{3})*", prev) and re.fullmatch(r"\d{3}(?:,\d{3})*", new):
        return f"{prev},{new}"
    return None
