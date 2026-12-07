"""함정 겹치기 — 다른 배포 파일 바탕 (21회차~). combos.py는 카페소라결 5명만 바탕이라 그 모양에만 맞출 위험이 있다.
여기서는 배포 엑셀 11개(가로표·2단헤더·2행1인·카드형·전치형·3개월) 각각에 모양만 바꾸는 버릇을 1~3개씩 입히고,
**원본 그대로 읽은 결과와 같아야** 한다 (직원·귀속월·금액 묶음·확정/보류/제외). 정답을 따로 만들 필요가 없다.

사용: python -m jober_payroll.combos_x [--show] [--file 부분이름]
"""
from __future__ import annotations

import glob
import itertools
import json
import os
import random
import sys
import tempfile
from dataclasses import dataclass

import openpyxl

from .probes import RAW

ROWWISE = {"가로표", "2단헤더"}           # 직원 한 명 = 한 줄 (줄 끼우기·이름 바꾸기 안전)


@dataclass
class Sheet:
    title: str
    cells: dict          # (r, c) -> 값
    merges: list         # (r1, c1, r2, c2)


@dataclass
class Ctx:
    sheets: list
    names: set           # 원본 직원 이름
    layouts: set


_CACHE = {}


def load(path):
    """원본을 한 번만 읽고 (격자·원본 결과) 복사본을 돌려준다."""
    import copy
    if path not in _CACHE:
        _CACHE[path] = _load(path)
    ctx, res = _CACHE[path]
    return copy.deepcopy(ctx), res


def _load(path):
    from .stress import _read
    res = _read(path)
    wb = openpyxl.load_workbook(path, data_only=True)
    sheets = []
    for ws in wb.worksheets:
        cells = {(c.row, c.column): c.value for row in ws.iter_rows() for c in row if c.value is not None}
        merges = [(m.min_row, m.min_col, m.max_row, m.max_col) for m in ws.merged_cells.ranges]
        sheets.append(Sheet(ws.title, cells, merges))
    return Ctx(sheets, {r.employee.name for r in res.records}, {t.layout for t in res.tables}), res


def save(ctx, path):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for sh in ctx.sheets:
        ws = wb.create_sheet(sh.title)
        for (r, c), v in sh.cells.items():
            ws.cell(r, c, v)
        for r1, c1, r2, c2 in sh.merges:
            v = sh.cells.get((r1, c1))
            ws.merge_cells(start_row=r1, start_column=c1, end_row=r2, end_column=c2)
            if v is not None:
                ws.cell(r1, c1).value = v
    wb.save(path)


def _is_emp_name(ctx, v):
    return isinstance(v, str) and v.strip() in ctx.names


def _emp_rows(sh, ctx):
    return sorted({r for (r, c), v in sh.cells.items() if _is_emp_name(ctx, v)})


def _shift_rows(sh, after_rows):
    """after_rows 각 줄 뒤에 빈 줄 하나씩."""
    def nr(r):
        return r + sum(1 for x in after_rows if x < r)
    sh.cells = {(nr(r), c): v for (r, c), v in sh.cells.items()}
    sh.merges = [(nr(a), b, nr(cc), d) for a, b, cc, d in sh.merges]


@dataclass
class XQuirk:
    name: str
    fn: callable
    needs: set = None        # 이 배치에서만 (None이면 모두)


XQ: list[XQuirk] = []


def xq(needs=None):
    def deco(fn):
        XQ.append(XQuirk(fn.__name__, fn, needs))
        return fn
    return deco


@xq(needs=ROWWISE)
def blank_rows_between(ctx):
    for sh in ctx.sheets:
        _shift_rows(sh, _emp_rows(sh, ctx))


@xq(needs=ROWWISE | {"2행1인"})
def signature_footer(ctx):
    for sh in ctx.sheets:
        if not _emp_rows(sh, ctx):
            continue
        last = max(r for r, _ in sh.cells) + 2
        sh.cells[(last, 1)] = "작성자: 김담당"
        for j, v in enumerate(["확인", "대표", "(인)"], 1):
            sh.cells[(last + 1, j)] = v


@xq(needs=ROWWISE)
def dash_as_zero(ctx):
    for sh in ctx.sheets:
        er = set(_emp_rows(sh, ctx))
        for (r, c), v in list(sh.cells.items()):
            if r in er and isinstance(v, (int, float)) and not isinstance(v, bool) and v == 0:
                sh.cells[(r, c)] = "-"


@xq()
def lead_blank_rows(ctx):
    for sh in ctx.sheets:
        sh.cells = {(r + 2, c): v for (r, c), v in sh.cells.items()}
        sh.merges = [(a + 2, b, cc + 2, d) for a, b, cc, d in sh.merges]


@xq()
def lead_blank_col(ctx):
    for sh in ctx.sheets:
        sh.cells = {(r, c + 1): v for (r, c), v in sh.cells.items()}
        sh.merges = [(a, b + 1, cc, d + 1) for a, b, cc, d in sh.merges]


@xq()
def cover_sheet(ctx):
    ctx.sheets.insert(0, Sheet("표지", {(1, 1): "급여대장", (3, 1): "작성: 사무소"}, []))


@xq()
def total_label_english(ctx):
    for sh in ctx.sheets:
        for k, v in list(sh.cells.items()):
            if isinstance(v, str) and v.replace(" ", "") in ("합계", "총계"):
                sh.cells[k] = "Total"


@xq(needs=ROWWISE | {"2행1인"})
def name_code_prefix(ctx):
    for sh in ctx.sheets:
        n = 0
        for k, v in sorted(sh.cells.items()):
            if _is_emp_name(ctx, v):
                n += 1
                sh.cells[k] = f"E{n:03d} {v.strip()}"


@xq(needs=ROWWISE | {"2행1인"})
def name_linebreak_role(ctx):
    for sh in ctx.sheets:
        for k, v in sorted(sh.cells.items()):
            if _is_emp_name(ctx, v):
                sh.cells[k] = f"{v.strip()}\n매니저"
                break


@xq(needs=ROWWISE)
def won_suffix(ctx):
    """직원 줄의 금액(1만 원 이상, 10원 단위) → '1,234,000원' 글자."""
    for sh in ctx.sheets:
        er = set(_emp_rows(sh, ctx))
        for (r, c), v in list(sh.cells.items()):
            if r in er and isinstance(v, int) and not isinstance(v, bool) and 10_000 <= v < 100_000_000 and v % 10 == 0:
                sh.cells[(r, c)] = f"{v:,}원"


XBY = {q.name: q for q in XQ}


def bases():
    return sorted(p for p in glob.glob(os.path.join(RAW, "*.xlsx")))


def _sig_all(res):
    from .stress import _key, _sig
    return sorted((_key(r), _sig(r), r.status.value) for r in res.records)


_WANT = {}


def judge(path, combo, d):
    from .stress import _read
    ctx, orig = load(path)
    want = _WANT.setdefault(path, _sig_all(orig))
    for n in combo:
        XBY[n].fn(ctx)
    dst = os.path.join(d, os.path.basename(path))
    save(ctx, dst)
    try:
        got = _sig_all(_read(dst))
    except Exception as e:
        return {"file": os.path.basename(path), "combo": combo, "ok": False, "wrong": 0, "n": 0,
                "why": f"오류 {type(e).__name__}: {e}"[:160]}
    wk = {(k, s) for k, s, st in want}       # 한 사람·한 달에 줄이 둘인 원본도 있다 (책여울 홍유찬) → 짝으로 대조
    wrong = sorted({k[0] for k, s, st in got if st == "확정" and (k, s) not in wk})
    ok = got == want
    diff = sorted({k[0] for k, s, st in set(got) ^ set(want)})
    why = "" if ok else f"읽음 {len(got)}/{len(want)}, 달라진 사람 {diff[:6]}"
    if wrong:
        why = f"틀린 확정 {wrong} · " + why
    return {"file": os.path.basename(path), "combo": combo, "ok": ok, "wrong": len(wrong), "n": len(got), "why": why}


def combos_for(path, n_random=8, seed=0):
    ctx, _ = load(path)
    lay = ctx.layouts
    names = [q.name for q in XQ if q.needs is None or lay <= q.needs]
    out = [(n,) for n in names] + list(itertools.combinations(names, 2))
    rng = random.Random(seed + len(path))
    triples = list(itertools.combinations(names, 3))      # 버릇이 적은 배치(카드형 등)는 셋 조합이 8개보다 적다
    rng.shuffle(triples)                                  # (21회차: 무한 반복으로 13시간 멈췄던 자리)
    return out + triples[:n_random]


def score(only=None, n_random=8, seed=0):
    out = []
    base = tempfile.mkdtemp(prefix="combox_")
    for p in bases():
        if only and only not in os.path.basename(p):
            continue
        for i, c in enumerate(combos_for(p, n_random, seed)):
            if os.environ.get("COMBOX_TRACE"):
                print(".. " + os.path.basename(p)[:24] + " | " + " + ".join(c), flush=True)
            d = os.path.join(base, f"{len(out)}")
            os.makedirs(d)
            r = judge(p, c, d)
            out.append(r)
            if os.environ.get("COMBOX_TRACE"):
                print(("ok " if r["ok"] else "XX ") + r["file"][:24] + " | " + " + ".join(c) + " " + r["why"], flush=True)
    return out


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    only = sys.argv[sys.argv.index("--file") + 1] if "--file" in sys.argv else None
    res = score(only)
    bad = [r for r in res if not r["ok"]]
    print(f"버릇 {len(XQ)}개 · 배포 파일 {len({r['file'] for r in res})}개 · 조합 {len(res)}개: "
          f"틀린 확정 {sum(1 for r in res if r['wrong'])} · 원본과 다름 {len(bad)}")
    for r in sorted(bad, key=lambda r: (-r["wrong"], r["file"], len(r["combo"]))):
        if "--show" in sys.argv or r["wrong"]:
            print(("  ✗✗ " if r["wrong"] else "  ✗ ") + f"{r['file'][:24]} | " + " + ".join(r["combo"]) + f": {r['why']}")
    out = os.path.join(os.path.dirname(RAW), "..", "outputs", "loop")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "combos_x.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
