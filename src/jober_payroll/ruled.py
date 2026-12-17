"""스캔본의 표 선(괘선) → 칸. OCR 글자를 간격으로 짐작하지 않고 그려진 칸에 넣는다.

- 선은 '양옆보다 어두운 가는 줄'이 길게 이어진 곳. 옅은 회색 선도 찾고, 글자·색칠한 줄은 길이로 거른다.
- 그림에서 위치만 얻는다. 글자와 금액은 OCR이 읽은 그대로이며 여기서 만들거나 고치지 않는다.
- 한 쪽을 크기만 바꿔 세 번 읽고 칸마다 대조한다. 서로 다르게 읽힌 금액과, 글자는 보이는데 못 읽은 칸은 사람이 보게 남긴다.
- 선이 뚜렷한 표가 없으면 빈 목록 → 예전 방식(글자 간격)으로 읽는다.
"""
from __future__ import annotations

import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import numpy as np

WIDTH = 2000        # 선을 찾을 때 쓰는 그림 폭 (좌표는 원래 그림으로 되돌린다)


@dataclass
class Table:
    ys: list                                    # 가로선 위치 (줄 경계)
    xs: list                                    # 세로선 위치 (열 경계)
    open_: set = field(default_factory=set)     # (줄, 세로선) — 그 줄에서 끊긴 세로선 = 옆으로 합친 칸
    tall: set = field(default_factory=set)      # (줄, 열) — 아랫줄과의 사이에 선이 없음 = 아래로 합친 칸

    slope: float = 0.0                          # 바로잡고 남은 기울기 (세로/가로)

    def flat(self, x, y):
        return x + self.slope * y, y - self.slope * x

    def box(self, r, c):
        """칸의 네모 (왼쪽, 위, 오른쪽, 아래) — 그림 좌표."""
        cx, cy = (self.xs[c] + self.xs[c + 1]) / 2, (self.ys[r] + self.ys[r + 1]) / 2
        dx, dy = -self.slope * cy, self.slope * cx
        return self.xs[c] + dx, self.ys[r] + dy, self.xs[c + 1] + dx, self.ys[r + 1] + dy

    def at(self, x, y):
        """점이 든 칸 (줄, 열). 합친 칸이면 맨 왼쪽·맨 아래 칸. 표 밖이면 None."""
        x, y = self.flat(x, y)
        r = sum(v < y for v in self.ys) - 1
        c = sum(v < x for v in self.xs) - 1
        if not (0 <= r < len(self.ys) - 1 and 0 <= c < len(self.xs) - 1):
            return None
        while (r, c) in self.open_ and c > 0:
            c -= 1
        while (r, c) in self.tall:
            r += 1
        return r, c


def _box(a, n, axis):
    """axis 방향 n칸 이동 평균 (같은 크기)."""
    pad = [(0, 0), (0, 0)]
    pad[axis] = (n // 2 + 1, n - n // 2 - 1)
    c = np.cumsum(np.pad(a, pad, mode="edge"), axis=axis, dtype=np.float64)
    hi = np.take(c, range(n, c.shape[axis]), axis=axis)
    lo = np.take(c, range(0, c.shape[axis] - n), axis=axis)
    return (hi - lo) / n


def _ridge(g, axis, length):
    """axis 방향으로 길게 이어진, 양옆(직각 방향)보다 어두운 가는 선의 세기."""
    s = _box(g, length, axis)
    cross = 1 - axis
    out = np.full(g.shape, np.inf)
    for d in (5, 6):
        a, b = np.roll(s, d, cross), np.roll(s, -d, cross)
        out = np.minimum(out, np.minimum(a, b) - s)
    edge = [slice(None)] * 2
    for part in (slice(0, 7), slice(-7, None)):
        edge[cross] = part
        out[tuple(edge)] = 0
    return out


def _lines(g, axis, length):
    """주위보다 어두운 선 또는 (어둡게 칠한 머리글 안의) 밝은 선."""
    return np.maximum(_ridge(g, axis, length), _ridge(255 - g, axis, length)) > 6


def _steps(g):
    """색칠한 머리글과 흰 칸의 경계 (밝기가 크게 바뀌는 가로 경계)."""
    s = _box(g, 31, 1)            # 가로지르는 세로선(가는 줄)에서 끊기지 않을 만큼만
    d = np.abs(np.roll(s, 4, 0) - np.roll(s, -4, 0))
    d[:5] = d[-5:] = 0
    return d > 90


def _shift(a, slope, axis):
    """기울기만큼 줄(열)을 밀어 선을 똑바로 세운다. 픽셀 값은 바꾸지 않는다."""
    n = a.shape[1 - axis]
    off = np.round(slope * np.arange(n)).astype(int)
    other = np.arange(a.shape[axis])
    if axis == 0:
        rows = np.clip(other[:, None] + off[None, :], 0, a.shape[0] - 1)
        return a[rows, np.arange(n)[None, :]]
    cols = np.clip(other[None, :] - off[:, None], 0, a.shape[1] - 1)
    return a[np.arange(n)[:, None], cols]


def _tilt(hor):
    """긴 가로선이 가장 또렷하게 모이는 기울기 (±0.6도 안)."""
    best = (-1.0, 0.0)
    for deg in np.arange(-0.6, 0.601, 0.05):
        t = float(np.tan(np.radians(deg)))
        score = float((_shift(hor, t, 0).mean(axis=1) ** 2).sum())
        if score > best[0] + 1e-9 or (abs(score - best[0]) < 1e-9 and abs(t) < abs(best[1])):
            best = (score, t)
    return best[1]


def _longest(row, gap=5):
    """끊김이 gap 이하인 가장 긴 구간의 길이. 글자 줄은 글자·칸 사이에서 끊기고 진짜 선은 이어진다."""
    on = np.flatnonzero(row)
    if not len(on):
        return 0
    cut = np.flatnonzero(np.diff(on) > gap)
    starts, ends = np.r_[on[0], on[cut + 1]], np.r_[on[cut], on[-1]]
    return int((ends - starts).max())


def _peaks(score, floor, gap=8):
    """score가 floor 이상인 봉우리 위치. gap 안의 이웃은 하나로."""
    out = []
    for i in np.flatnonzero(score >= floor):
        if out and i - out[-1][-1] <= gap:
            out[-1].append(i)
        else:
            out.append([i])
    return [max(p, key=lambda i: score[i]) for p in out]


def find(im):
    """기울기를 바로잡은 그림 → [Table] (위→아래). 좌표는 im의 픽셀."""
    from PIL import Image
    k = im.width / WIDTH
    g = np.asarray(im.convert("L").resize((WIDTH, max(1, round(im.height / k))), Image.LANCZOS), dtype=np.float64)
    if g.shape[0] < 60:
        return []
    hor = _lines(g, 1, 9) | _steps(g)
    slope = _tilt(hor)
    g, hor = _shift(_shift(g, slope, 0), slope, 1), _shift(hor, slope, 0)
    wide = np.maximum.reduce([hor, np.roll(hor, 1, 0), np.roll(hor, -1, 0)])
    cover = np.array([_longest(row) for row in wide]) / WIDTH
    ys = _peaks(cover, 0.3, gap=6)
    if len(ys) < 4:
        return []
    ver = _lines(g, 0, 5) | _steps(g.T).T
    ver = np.maximum.reduce([ver, np.roll(ver, 1, 1), np.roll(ver, -1, 1)])
    # 이웃한 가로선 사이 띠마다 끝까지 이어진 세로선을 찾고, 세로선이 같은 띠끼리 한 표로 묶는다
    bands = []
    for a, b in zip(ys, ys[1:]):
        lines = []
        if 14 <= b - a <= 160:
            lines = _peaks(ver[a + 5:b - 4].mean(axis=0), 0.85)
        bands.append((a, b, lines))
    groups, cur = [], []
    for band in bands:
        if len(band[2]) >= 4 and (not cur or _same(cur[-1][2], band[2])):
            cur.append(band)
            continue
        if cur:
            groups.append(cur)
        cur = [band] if len(band[2]) >= 4 else []
    if cur:
        groups.append(cur)
    out = []
    for rows in groups:
        if len(rows) < 3:
            continue
        xs = _columns(rows)
        if len(xs) < 4:
            continue
        rows = _header_band(g, bands, rows, xs)
        rows, tall = _real_rows(hor, rows, xs)
        if len(rows) < 3:
            continue
        t = Table([rows[0][0]] + [b for _, b, _ in rows], xs, tall=tall)
        t.open_ = {(i, j) for i, (_, _, ls) in enumerate(rows) for j, x in enumerate(xs)
                   if ls and not any(abs(x - v) <= 10 for v in ls)}
        t.ys, t.xs, t.slope = [y * k for y in t.ys], [x * k for x in t.xs], slope
        out.append(t)
    return out


def _closed(row, gap=5):
    """gap 이하로 끊긴 곳을 잇는다."""
    on = np.flatnonzero(row)
    out = row.copy()
    for a, b in zip(on, on[1:]):
        if 1 < b - a <= gap:
            out[a:b] = True
    return out


def _real_rows(hor, rows, xs):
    """글자가 빽빽한 줄을 선으로 센 경우를 지운다: 진짜 가로선은 칸의 왼쪽 끝부터 오른쪽 끝까지 이어진다.
    일부 열에서만 이어지면 나머지 열은 위아래로 합친 칸이다. → (줄 목록, 합친 칸)"""
    def parts(y):
        near = _closed(hor[max(0, y - 3):y + 4].any(axis=0))
        return [near[int(a) + 4:max(int(a) + 5, int(b) - 4)].mean() >= 0.85 for a, b in zip(xs, xs[1:])]

    out, tall = [list(rows[0])], set()
    for a, b, ls in rows[1:]:
        ok = parts(a)
        if np.mean(ok) >= 0.8 or (np.mean(ok) >= 0.3 and len(out) <= 3):      # 일부만 이어진 선은 머리글 근처에서만 인정
            if np.mean(ok) < 0.8:
                tall |= {(len(out) - 1, c) for c, v in enumerate(ok) if not v}
            out.append([a, b, ls])
        else:                                     # 앞줄과 이은 한 칸. 두 띠에 모두 이어진 세로선만 남긴다
            out[-1][1] = b
            out[-1][2] = [x for x in out[-1][2] if any(abs(x - y) <= 10 for y in ls)] if ls else out[-1][2]
    return [tuple(r) for r in out], tall


def _same(a, b):
    """두 띠의 바깥 테두리가 같고 세로선 절반 이상이 겹치는가."""
    hit = sum(any(abs(x - y) <= 10 for y in b) for x in a)
    return abs(a[0] - b[0]) <= 14 and abs(a[-1] - b[-1]) <= 14 and 2 * hit >= min(len(a), len(b))


def _columns(rows):
    seen = []
    for _, _, ls in rows:
        for x in ls:
            near = next((s for s in seen if abs(s[-1] - x) <= 10), None)
            (near.append(x) if near is not None else seen.append([x]))
    return sorted(float(np.median(s)) for s in seen if 2 * len(s) >= len(rows))


def _header_band(g, bands, rows, xs):
    """색칠한 머리글 줄은 세로선이 흰색이라 빠질 수 있다 → 표 바로 위 띠가 표 폭만큼 어두우면 머리글로 더한다."""
    first = next(i for i, b in enumerate(bands) if b[0] == rows[0][0])
    if not first:
        return rows
    a, b, _ = bands[first - 1]
    l, r = int(xs[0]) + 6, int(xs[-1]) - 6
    inside = np.median(g[a + 5:b - 4, l:r]) if b - a > 14 else 255
    if b - a <= 160 and inside < 130 and np.median(g[b + 6:b + 14, l:r]) > 150:
        return [(a, b, []), *rows]
    return rows


# ───────────────────────── 글자를 칸에 넣기

SIZES = (1750, 2700, 3300)      # 같은 쪽을 읽는 그림 폭. 앞의 것이 기준
_AMOUNT = re.compile(r"^\(?-?\d{1,3}(?:,\d{3})*\)?$")
UNREAD = "읽지 못한 글자"


def _squash(t):
    return re.sub(r"\s", "", t)


def _fill(tables, words):
    """OCR 단어 → [(줄, 열): [단어]] (표마다). 한 단어가 두 칸에 걸치면 가운데가 든 칸."""
    out = [{} for _ in tables]
    for w in words:
        for t, cells in zip(tables, out):
            key = t.at((w["x0"] + w["x1"]) / 2, (w["top"] + w["bottom"]) / 2)
            if key:
                cells.setdefault(key, []).append(w)
    return out


def _text(ws):
    """한 칸의 OCR 단어 → 글자. 세로로 절반 이상 겹치면 같은 줄이고 왼쪽부터 잇는다."""
    from .ocr import join_number
    rows = []
    for w in sorted(ws, key=lambda w: w["top"] + w["bottom"]):
        mid = (w["top"] + w["bottom"]) / 2
        near = next((r for r in rows if any(v["top"] <= mid <= v["bottom"] or
                                            w["top"] <= (v["top"] + v["bottom"]) / 2 <= w["bottom"] for v in r)), None)
        (near.append(w) if near is not None else rows.append([w]))
    out = ""
    for w in (w for r in rows for w in sorted(r, key=lambda w: w["x0"])):
        out = join_number(out, w["text"]) or f"{out} {w['text']}".strip()
    if re.fullmatch(r"[\d,()\s.-]+", out):
        out = _squash(out)
    return _glyph(re.sub(r"^[Il|]\s+(?=[가-힣])|(?<=[가-힣])\s+[Il|]$", "", out))      # 이름 옆에 걸린 칸 선


def _glyph(t):
    """OCR이 '0,'을 '이' 한 글자로 붙여 읽는 버릇 (2,99이000). 쉼표 자리가 정확히 맞아떨어질 때만 되돌린다."""
    if re.fullmatch(r"(?:지급|공제|지불)?종액", _squash(t)):      # '총'을 '종'으로
        return t.replace("종", "총")
    if re.fullmatch(r"[\d,이()]+", t) and "이" in t and _AMOUNT.match(fixed := t.replace("이", "0,")):
        return fixed
    return t


def choose(reads, label=False, fit=None):
    """한 칸을 여러 번 읽은 글자 → (쓸 글자, 갈린 다른 숫자들). 글자를 만들지 않고 읽힌 것 중에서만 고른다.

    - 금액: 쉼표 자리가 맞는 것만 후보. 칸 속 글자 폭과 맞는 후보(fit) 먼저, 그다음 많이 나온 쪽.
      갈렸다는 사실은 항상 남긴다.
    - 항목 이름: 아는 항목으로 읽힌 것 먼저. 그 밖의 글자: 많이 나온 쪽, 같으면 앞의 크기."""
    from . import headers as H
    got = [r for r in reads if r]
    if not got:
        return "", []
    money = [r for r in got if _AMOUNT.match(r)]
    if money and 2 * len(money) >= len(got):
        count = Counter(money)
        best = max(count, key=lambda v: (bool(fit and fit(v)), count[v], -money.index(v)))
        return best, [v for v in count if v != best]
    count = Counter(map(_squash, got))
    if label and (known := [r for r in got if H.lookup(r)]):
        return known[0], []
    best = max(count, key=lambda v: (count[v], -[_squash(r) for r in got].index(v)))
    return next(r for r in got if _squash(r) == best), []


def _units(v):
    """숫자 글자 폭 (숫자 한 글자 = 1). 쉼표·괄호는 대략 절반."""
    return sum(1.0 if ch.isdigit() else 0.45 for ch in v)


class _Widths:
    """같은 표의 숫자는 글꼴·크기가 같다 → 칸 속 글자 폭으로 숫자 개수를 따로 세어, OCR이 빠뜨린 숫자를 찾는다."""

    def __init__(self, im, table, picked):
        self.im, self.t = im, table
        self.seen = {}
        ratio = [w / _units(v) for (r, c), v in picked.items() if _AMOUNT.match(v) and len(v) >= 5 and (w := self.width(r, c))]
        self.one = float(np.median(ratio)) if len(ratio) >= 6 else 0.0
        self.ok = self.one > 0 and np.mean([abs(x / self.one - 1) < 0.08 for x in ratio]) >= 0.5     # 글꼴이 섞인 표에는 쓰지 않는다

    def width(self, r, c):
        if (r, c) not in self.seen:
            self.seen[r, c] = _ink(self.im, self.t, r, c)
        return self.seen[r, c]

    def fits(self, r, c, v):
        return not self.ok or abs(self.width(r, c) / self.one - _units(v)) < 0.6


def _ink(im, t, r, c):
    """칸 안 글자의 가로 폭 (표의 보통 줄 높이 = 1). 글자가 없으면 0. 붙임표 하나는 폭이 좁다."""
    x0, y0, x1, y1 = t.box(r, c)
    m = max(6, round(im.width / 300))
    a = np.asarray(im.crop((round(x0) + m, round(y0) + m, round(x1) - m, round(y1) - m)).convert("L"), dtype=np.int16)
    if min(a.shape, default=0) < 6:
        return 0.0
    dark = np.abs(a - np.median(a)) > 70
    tall = dark.sum(axis=0)
    cols = np.flatnonzero((tall >= 2) & (tall < 0.75 * a.shape[0]))       # 칸에 걸친 세로선은 글자가 아니다
    runs = np.split(cols, np.flatnonzero(np.diff(cols) > 4) + 1) if len(cols) else []
    edge = [q for q in runs if not (len(q) <= 2 * m and (q[0] <= 2 or q[-1] >= a.shape[1] - 3))]
    cols = np.concatenate(edge) if edge else cols[:0]         # 칸 끝에 붙은 가는 조각 = 테두리
    return float((cols[-1] - cols[0] + 1) / float(np.median(np.diff(t.ys)))) if len(cols) else 0.0


def _odd_label(t):
    """항목 이름·성명으로 볼 수 없는 글자 (한글이 거의 없고 한자·낱자·기호가 섞임)."""
    t = _squash(t)
    if re.fullmatch(r"[A-Za-z0-9().,/·:-]+", t) and len(t) > 1:
        return False
    return len(re.findall(r"[가-힣]", t)) * 2 <= len(t)


def _again(im, tables, spots, read_image, zooms):
    """못 읽었거나 이름이 깨진 칸만 잘라 세로로 벌려 놓고 다시 읽는다 → {칸: [읽은 글자]}."""
    from PIL import Image, ImageOps

    from .ocr import OcrUnavailable
    out = {k: [] for k in spots}
    if not spots:
        return out
    tiles = []
    for k, r, c in spots:
        x0, y0, x1, y1 = tables[k].box(r, c)
        m = max(5, round(im.width / 400))
        tiles.append(im.crop((round(x0) + m, round(y0) + m, round(x1) - m, round(y1) - m)))

    def one(job):
        (zx, zy), start, size = job
        part = [x.resize((max(8, round(x.width * zx)), max(8, round(x.height * zy))), Image.LANCZOS)
                for x in tiles[start:start + size]]
        gap = 2 * max(x.height for x in part)
        sheet = Image.new("RGB", (max(1200, max(x.width for x in part) + 200), sum(x.height + gap for x in part) + gap), "white")
        y, spans = gap, []
        for x in part:
            if np.median(np.asarray(x.convert("L"))) < 128:       # 색칠한 머리글은 흑백을 뒤집는다
                x = ImageOps.invert(x)
            sheet.paste(x, (100, y))
            spans.append((y - gap / 2, y + x.height + gap / 2))
            y += x.height + gap
        try:
            words = read_image(sheet)
        except OcrUnavailable:                        # 이 묶음만 못 읽음 → 첫 판독과 '확인' 표시가 그대로 남는다
            words = []
        return start, [_text([w for w in words if a <= (w["top"] + w["bottom"]) / 2 < b]) for a, b in spans]

    size = max(1, int(8000 / (3 * max(x.height for x in tiles)) - 1))      # 한 장이 OCR 한도(1만 픽셀)를 넘지 않게 나눈다
    jobs = [(z, a, size) for z in zooms for a in range(0, len(tiles), size)]
    with ThreadPoolExecutor(4) as pool:
        for start, got in pool.map(one, jobs):
            for spot, text in zip(spots[start:], got):
                out[spot].append(text)
    return out


def build(fname, pno, image_path, read, read_image=None, im=None):
    """스캔 한 쪽 → [Grid] (표마다 하나, 위쪽 제목 줄 포함). 선으로 그린 급여표가 없으면 []. read(폭) → OCR 단어."""
    from PIL import Image

    from . import headers as H
    from .grid import Cell, Grid, _group_lines
    from .ocr import _aligned
    from .schema import SourceRef

    if im is None:
        with Image.open(image_path) as src:
            im = _aligned(src)
    tables = find(im)
    if not tables:
        return []
    with ThreadPoolExecutor(len(SIZES)) as pool:
        passes = list(pool.map(read, SIZES))
    filled = [_fill(tables, ws) for ws in passes]
    out = []
    outside = [w for w in passes[0] if not any(t.at((w["x0"] + w["x1"]) / 2, (w["top"] + w["bottom"]) / 2) for t in tables)]
    hs = sorted(w["bottom"] - w["top"] for w in outside) or [10]
    lines = _group_lines(outside, max(3.0, hs[len(hs) // 2] * 0.45)) if outside else []
    above = [ws for ws in lines if ws[0]["top"] < tables[0].ys[0]]
    tops = sorted([(ws[0]["top"], "글", i) for i, ws in enumerate(lines)]
                  + [(t.ys[r], "표", (k, r)) for k, t in enumerate(tables) for r in range(len(t.ys) - 1)], key=lambda x: x[0])
    number = {(what, i): n for n, (_, what, i) in enumerate(tops, 1)}      # 쪽 안 줄 번호 (표 밖 글자도 센다)
    picked = {}                                   # (표, 줄, 열) → (글자, 갈린 숫자)
    doubt = {}
    for k, t in enumerate(tables):
        cells = [(r, c) for r in range(len(t.ys) - 1) for c in range(len(t.xs) - 1)
                 if (r, c) not in t.open_ and (r, c) not in t.tall]
        reads = {rc: [_text(f[k].get(rc, [])) for f in filled] for rc in cells}
        wide = _Widths(im, t, {rc: choose(v)[0] for rc, v in reads.items()})
        for r, c in cells:
            label = r <= 1 or c <= 1
            value, others = choose(reads[r, c], label, lambda v: wide.fits(r, c, v))  # noqa: B023 (바로 씀)
            if not value and wide.width(r, c) > 0.55:          # 붙임표보다 넓은 글자가 있는데 세 번 다 못 읽음
                value = UNREAD
            picked[k, r, c] = value, others
            digits = bool(_AMOUNT.match(value)) or bool(re.match(r"^\(?\d[\d,]{3,}", value))
            if value == UNREAD or (digits and not (_AMOUNT.match(value) and wide.fits(r, c, value))) or (
                    label and value and not digits and _odd_label(value)):
                doubt[k, r, c] = wide, digits
    # 의심 칸만 다시 읽는다. 두 번째는 가로로 늘려서 (붙은 숫자를 빠뜨리는 버릇이 줄어든다)
    for zooms in (((1.0, 1.0), (0.7, 0.7), (0.5, 0.5)), ((1.4, 1.0), (1.0, 0.7), (0.8, 0.5))):
        spots = list(doubt)
        if not read_image or not spots or len(spots) > 120:
            break
        for spot, reads in _again(im, tables, spots, read_image, zooms).items():
            (wide, digits), (k, r, c) = doubt[spot], spot
            old, others = picked[spot]
            money = [x for x in reads if _AMOUNT.match(x)]
            if digits or (old == UNREAD and money):
                good = [x for x in money if wide.fits(r, c, x)]
                if good:
                    value, more = choose(good)
                    picked[spot] = value, [v for v in dict.fromkeys([old, *others, *more]) if v not in (value, UNREAD)]
                    doubt.pop(spot)
            elif good := [x for x in reads if x and not _odd_label(x)]:
                picked[spot] = choose(good, label=True)[0], []
                doubt.pop(spot)
    for spot, (_, digits) in doubt.items():                    # 끝까지 글자 폭과 안 맞는 숫자는 그대로 두되 표시한다
        if digits and picked[spot][0] != UNREAD:
            picked[spot] = picked[spot][0], [*picked[spot][1], "칸 속 글자 폭과 안 맞음"]
    for k, t in enumerate(tables):
        nrows, ncols = len(t.ys) - 1, len(t.xs) - 1
        g = Grid(fname, f"p{pno}" if len(tables) == 1 else f"p{pno} 표{k + 1}", kind="ocr")
        prev = tables[k - 1].ys[-1] if k else None
        heads = [i for i, ws in enumerate(lines) if ws in above or (k and prev < ws[0]["top"] < t.ys[0])]
        row = 0
        for i in heads:
            row += 1
            text = " ".join(w["text"] for w in lines[i])
            g.cells[row, 1] = Cell(text, SourceRef(fname, page=pno, row=number["글", i], col=1, raw_text=text))
        differ = []
        for r in range(nrows):
            row += 1
            no = number["표", (k, r)]
            for c in range(ncols):
                value, others = picked.get((k, r, c), ("", []))
                if not value:
                    continue
                cells = [f[k].get((r, c), []) for f in filled]
                ref = SourceRef(fname, page=pno, row=no, col=c + 1, raw_text=value)
                g.cells[row, c + 1] = Cell(value, ref)
                if others:
                    differ.append(f"{no}행 {c + 1}열 {value} (다른 판독 {', '.join(others)})")
                one = next((ws[0] for ws in cells if len(ws) == 1 and _text(ws) == value), None)
                if one and re.fullmatch(r"\d[\d,]{0,16}", value):
                    g.scan_boxes[row, c + 1] = one["x0"], one["top"], one["x1"], one["bottom"]
        g.nrows, g.ncols = row, ncols
        roles = [H.lookup(c.value) for c in g.cells.values() if isinstance(c.value, str)]
        if len({x for x in roles if x and x[0] in (H.PAY, H.DED, H.GROSS, H.DEDTOT, H.NET)}) < 2:
            continue                              # 급여 항목이 없는 표 (결재란·이체 목록 등)
        g.notes.append("스캔본 — 표의 칸 선을 따라 세 번 읽어 대조했어요. 이름과 금액을 원본과 확인해 주세요.")
        if differ:
            g.notes.append("읽을 때마다 다르게 나온 금액: " + " · ".join(differ[:8]) + (f" 외 {len(differ) - 8}칸" if len(differ) > 8 else ""))
        g.ocr_differ = differ
        out.append(g)
    return out
