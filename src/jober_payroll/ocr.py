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


def _aligned(src, angle=None):
    """OCR 좌표와 대조 화면에서 같은 방향 보정을 사용한다."""
    from PIL import Image, ImageOps
    im = ImageOps.exif_transpose(src).convert("RGB")
    if angle is None:
        angle = skew_angle(im)
    if abs(angle) >= 0.15:
        im = im.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor="white")
    return im


def _prepare(image_path: str, angle: float | None = None, *, low_resolution=False, table_width=0) -> tuple[str, float]:
    """작은 스캔은 확대한다. 좌표는 기울기 보정 뒤 확대하기 전의 그림 기준이다."""
    from PIL import Image
    with Image.open(image_path) as src:
        im = _aligned(src, angle)
    scale = 1.0
    if table_width or im.width < MIN_WIDTH:
        width = table_width or TARGET_WIDTH
        if low_resolution:
            width = 3600 if im.width < 1100 and im.width >= im.height else 2700
        scale = width / im.width
        height = round(im.height * scale) if table_width else int(im.height * scale)
        im = im.resize((width, max(1, height)), Image.LANCZOS)
    fd, tmp = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        im.save(tmp)
    except Exception:
        os.remove(tmp)
        raise
    return tmp, scale


def read_words(image_path: str, *, low_resolution=False, table_width=0, flat=False) -> tuple[list[dict], str]:
    """이미지 → [{'text','x0','x1','top','bottom'}] (좌표는 원본 이미지 픽셀). 같은 파일은 다시 읽지 않는다."""
    with open(image_path, "rb") as f:
        key = (f"table:{table_width}:" if table_width else "low:" if low_resolution else "") + hashlib.sha1(f.read()).hexdigest()
    if key in _CACHE:
        return _CACHE[key]["words"], _CACHE[key]["engine"]
    name = engine_name()
    if not name:
        raise OcrUnavailable("이 PC에 쓸 수 있는 OCR 엔진이 없어요")
    tmp, scale = _prepare(image_path, 0.0 if flat else None, low_resolution=low_resolution, table_width=table_width)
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
                "소특세": "소득세", "지방소특세": "지방소득세",
                "공제홍액": "공제총액", "공제촘액": "공제총액", "지급옹액": "지급총액"}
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


def date_marks(g):
    """생년월일 제목 아래에서 점으로 읽힌 구분자만 바꾼다. 원본 숫자와 출처는 보존한다."""
    from dataclasses import replace
    from . import headers as H
    from .normalize import valid_birth
    column = None
    count = 0
    for r in range(1, g.nrows+1):
        row = g.row_values(r)
        labels = {c: H.lookup(v) for c, v in row}
        if (H.ID, "생년월일") in labels.values() or (H.ID, "성명") in labels.values():
            cols = [c for c, role in labels.items() if role == (H.ID, "생년월일")]
            column = cols[0] if len(cols) == 1 and (H.ID, "성명") in labels.values() else None
        elif column and (cell := g.cell(r, column)):
            text = str(cell.value)
            if not re.fullmatch(r"(?:19|20)\d{2}[-•·ㆍ]\d{2}[-•·ㆍ]\d{2}", text):
                continue
            iso = re.sub(r"[•·ㆍ]", "-", text)
            if iso != text and valid_birth(iso):
                g.cells[r, column] = replace(cell, value=iso)
                count += 1
    if count:
        g.notes.append(f"OCR에서 점으로 읽힌 생년월일 구분자 {count}건을 정리했어요. 날짜를 원본과 대조해 주세요.")


def payroll_rows(g):
    """동일한 직원 표 재판독에 쓸 근거. 행을 고치지 않고 원본에 있는 세 합계를 확인한다."""
    from collections import Counter
    from . import headers as H
    from .extract import _is_name, _norm_birth
    from .normalize import parse_amount, valid_birth
    found = []
    for r in range(1, min(g.nrows, 20)+1):
        fields = {c: H.lookup(v) for c, v in g.row_values(r)}
        roles = Counter(v[0] for v in fields.values() if v)
        if roles[H.PAY] and roles[H.DED] and sum(roles[k] for k in (H.GROSS, H.DEDTOT, H.NET)) >= 2:
            found.append((r, fields))
    if len(found) != 1:
        return
    top, labels = found[0]
    # 중간 소계·주석·두 줄 표는 다른 판독으로 대체하지 않는다.
    if top == g.nrows or any(len(g.row_values(r)) < 6 for r in range(top+1, g.nrows+1)):
        return
    name = next((c for c, role in labels.items() if role == (H.ID, "성명")), None)
    birth = next((c for c, role in labels.items() if role == (H.ID, "생년월일")), None)
    sums = (H.GROSS, H.DEDTOT, H.NET)
    roles = Counter(role[0] for role in labels.values() if role)
    complete = bool(name and birth and len(labels) == g.ncols and None not in labels.values()
                    and len(set(labels.values())) == g.ncols and all(roles[k] == 1 for k in sums))
    identities, verified = Counter(), Counter()
    for r in range(top+1, g.nrows+1):
        person = g.get(r, name)
        born = _norm_birth(g.get(r, birth))
        if not _is_name(person) or not born or not valid_birth(born):
            continue
        key = person, born
        identities[key] += 1
        if not complete:
            continue
        values = {role: parse_amount(g.get(r, c)).value for c, role in labels.items()
                  if role[0] in (*sums, H.PAY, H.DED)}
        if None in values.values():
            continue

        def total(side):
            return sum(v for (role, _), v in values.items() if role == side)

        if (total(H.PAY) == total(H.GROSS) and total(H.DED) == total(H.DEDTOT)
                and total(H.GROSS) - total(H.DEDTOT) == total(H.NET)):
            verified[(key, tuple(sorted(values.items())))] += 1
    return g.nrows - top, labels, identities, verified


def prefer_table(before, after):
    """온전히 검산한 원래 내역·식별자·열의 의미를 잃지 않고 더 많은 행을 검산했을 때만 교체한다."""
    if not before or not after:
        return False
    n, old, ids, checked = before
    m, new, new_ids, new_checked = after
    return (n == m and ids <= new_ids and checked < new_checked and new_checked.total()*2 >= m
            and all(new.get(c) == label for c, label in old.items() if label))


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
