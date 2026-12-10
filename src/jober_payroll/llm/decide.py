"""Decisions API 하네스 — 배치표를 객관식 질문으로 쪼개 묻고, 코드가 조립한다 (docs/23).

ReAct(agent.py)와 달리 모델이 루프를 돌리지 않는다. 코드가 순서를 정한다.
  ① 구조 요청 1회: 보기마다 '직원 1명이 몇 줄인가'·'첫 직원 블록 시작 행', 그리고 '어느 보기가 직원 표인가' (choice)
  ② 칸 요청 1회: 블록 안 값이 있는 칸마다 '이 칸은 무엇인가' (choice: 표준 항목·합계·인적사항·모름·무시)
  ③ 코드가 배치표 조립 → 확률이 낮은 표준명은 비움, 중복·정산 규칙 위반은 결정적으로 정리 → layout.evaluate
  ④ 실패하면 ①의 차선 구조(다른 줄 수·시작 행)로 ②를 한 번 더 (최대 cfg.dec_tries)
금액은 여전히 규칙 엔진이 원본 셀에서 읽는다. 모델은 객관식 답(과 확률)만 낸다.
"""
from __future__ import annotations

import os
import re
import time

from ..std_items import ITEMS
from . import config, layout as L, views as V
from .agent import Run

HEIGHTS = [str(h) for h in range(1, 21)]
LOW_P = 0.5          # 표준명 확률이 이보다 낮으면 std=null (모르면 비움 — 담당자 선택으로)
ID_OPTS = [("id:성명", "직원 이름"), ("id:사번", "사원번호·코드"), ("id:부서", "부서"), ("id:직위", "직위·직책·직급"),
           ("id:생년월일", "생년월일"), ("id:No", "순번·번호"), ("id:입사일", "입사일"), ("id:퇴사일", "퇴사일")]
TOT_OPTS = [("gross", "지급총액·지급합계·급여총액"), ("dedtot", "공제총액·공제합계"), ("net", "실지급액·실수령액·차인지급액")]
MISC_OPTS = [("pay:?", "지급 항목이지만 아래 표준 항목에 없음"), ("ded:?", "공제 항목이지만 아래 표준 항목에 없음"),
             ("att", "근무일수·근로시간·시급 같은 근태·단가"), ("info", "비과세 합계 등 표시용 값"),
             ("ignore", "값이 아님 / 라벨 글자 / 빈 칸")]


def _choices():
    out = [{"value": v, "description": d} for v, d in ID_OPTS + TOT_OPTS]
    out += [{"value": f"pay:{s.code}", "description": f"지급 · {s.desc}"} for s in ITEMS if s.kind == "지급"]
    out += [{"value": f"ded:{s.code}", "description": f"공제 · {s.desc}"} for s in ITEMS if s.kind == "공제"]
    out += [{"value": v, "description": d} for v, d in MISC_OPTS]
    return out


def _vname(vid):
    return re.sub(r"[^A-Za-z0-9_]", "_", vid)


def _row_text(g, r):
    return "  ".join(f"({c}){str(v)[:24]}" for c, v in g.row_values(r))


def structure_body(cfg, views):
    """보기마다 줄 수·시작 행 질문 + 어느 보기인가 질문."""
    parts, qs = [], []
    for vid, g in views.items():
        parts.append(V.show_raw(g, vid, 1, min(g.nrows, 45)))
        rows = [str(r) for r in range(1, min(g.nrows, 60) + 1)] or ["1"]
        if len(rows) < 2:
            rows.append("2")
        qs.append({"type": "choice", "name": f"h__{_vname(vid)}",
                   "instructions": f"보기 [{vid}]에서 직원 한 명의 자료가 차지하는 행 수(블록 높이)는? "
                                   "한 줄 1인 표면 1. 블록 사이 구분용 빈 줄이 있으면 그 줄도 센다.",
                   "choices": [{"value": h} for h in HEIGHTS]})
        qs.append({"type": "choice", "name": f"r__{_vname(vid)}",
                   "instructions": f"보기 [{vid}]에서 첫 번째 직원 블록이 시작하는 행 번호는? (헤더·제목 줄 다음, 첫 직원 자료의 첫 줄)",
                   "choices": [{"value": r} for r in rows]})
    if len(views) > 1:
        qs.append({"type": "choice", "name": "view",
                   "instructions": "직원별 급여 금액을 가장 정확하게(칸 하나에 값 하나) 담은 보기는? "
                                   "PDF는 pdftable 보기가 보통 열이 정확하다.",
                   "choices": [{"value": v} for v in views]})
    text = ("아래는 급여대장 파일을 여러 방식으로 읽은 '보기'들이다. 형식: 행번호: (열)값\n\n" + "\n\n".join(parts))
    return {"model": cfg.decision_model, "input": text, "questions": qs}


def _top(ans, name, k=2):
    a = ans.get(name)
    if not a or a.get("type") != "choice":
        return []
    ps = sorted(a.get("probabilities") or [{"value": a["choice"], "probability": 1.0}], key=lambda x: -x["probability"])
    return [(p["value"], p["probability"]) for p in ps[:k]]


def candidates(ans, views, k=2):
    """구조 후보 (보기, 높이, 시작 행) — 확률 곱 순. 코드가 찾은 반복 주기 높이도 섞는다 (모델 시작 행과 짝)."""
    vs = _top(ans, "view", 3) if len(views) > 1 else [(next(iter(views)), 1.0)]
    out = []
    for vid, pv in vs:
        if vid not in views:
            continue
        for h, ph in _top(ans, f"h__{_vname(vid)}", k):
            for r, pr in _top(ans, f"r__{_vname(vid)}", k):
                out.append((pv * ph * pr, vid, int(h), int(r)))
        for h, first in periods(views[vid]).items():
            tops = [int(r) for r, _ in _top(ans, f"r__{_vname(vid)}", k)] or [first]
            for r in tops:
                if not any(x[1:] == (vid, h, r) for x in out):
                    out.append((pv * 0.5, vid, h, r))       # 코드 후보: 보기 확률의 절반으로 순위
    return sorted(out, reverse=True)


def periods(g, max_h=20):
    """코드가 찾는 블록 높이 후보: 같은 열에 같은 글자(숫자 아님)가 일정한 간격으로 3번 이상 → (간격, 첫 행).
    긴 블록(세로 카드)의 높이는 객관식으로 맞히기 어려워서 (9차 실측 C3: 16을 17로) 코드가 보탠다."""
    pos = {}
    for (r, c), cell in g.cells.items():
        v = cell.value
        if isinstance(v, str) and v.strip() and not re.fullmatch(r"[\d,.\-\s]+", v):
            pos.setdefault((c, v.strip()), []).append(r)
    out = {}
    for rows in pos.values():
        rows = sorted(rows)
        if len(rows) >= 3:
            d = {b - a for a, b in zip(rows, rows[1:])}
            if len(d) == 1 and 2 <= next(iter(d)) <= max_h:
                h = next(iter(d))
                out[h] = min(out.get(h, rows[0]), rows[0])
    return out


def siblings(views, vid):
    """같은 양식의 다른 쪽 (pdftable 여러 쪽): 같은 종류·같은 열 수·위 3행 글자가 같은 보기."""
    g = views[vid]
    kind = vid.split(":")[0]
    head = lambda x: [str(v) for r in range(1, 4) for _, v in x.row_values(r) if isinstance(v, str)]
    same = [v for v, x in views.items() if v.split(":")[0] == kind and x.ncols == g.ncols and head(x)[:6] == head(g)[:6]]
    return same if len(same) > 1 else [vid]


def field_cells(grids, top, h):
    """블록 안 '값' 칸: 모든 쪽·모든 블록에서 한 번이라도 값이 있고, 블록마다 늘 같은 글자(라벨)가 아닌 칸.
    (1차 실측: 앞 3명만 보면 일부 직원에게만 있는 상여금·직무수당 칸을 놓침)
    반환: {(dr, c): [예시 값 최대 2개]}"""
    seen = {}
    for g in grids:
        t = top
        while t <= g.nrows:
            for dr in range(h):
                for c, v in g.row_values(t + dr):
                    seen.setdefault((dr, c), []).append(str(v).strip())
            t += h
    cells = {}
    for (dr, c), vals in sorted(seen.items()):
        if len(vals) >= 2 and len(set(vals)) == 1 and not re.fullmatch(r"[\d,.\-]+", vals[0]):
            continue          # 블록마다 같은 글자 = 라벨
        ex = []
        for v in vals:
            if v not in ex:
                ex.append(v)
            if len(ex) == 2:
                break
        cells[(dr, c)] = ex
    return cells


def label_of(g, top, h, dr, c):
    """칸의 헤더 글자: ① 첫 블록 바로 위 h줄 헤더 띠의 같은 칸 ② 같은 블록 줄의 라벨 글자(세로 카드형)."""
    hr = top - h + dr
    if hr >= 1:
        v = g.get(hr, c)
        if isinstance(v, str) and v.strip():
            return v.strip()
    for cc, v in g.row_values(top + dr):
        if cc != c and isinstance(v, str) and v.strip() and not re.fullmatch(r"[\d,.\-\s]+", v):
            return v.strip()
    return ""


def cells_body(cfg, g, vid, top, h, cells):
    band = [f"{r}: {_row_text(g, r)}" for r in range(max(1, top - max(h, 3)), top)]
    blocks = [f"{r}: {_row_text(g, r)}" for r in range(top, min(g.nrows, top + 2 * h - 1) + 1)]
    from ..normalize import parse_amount
    notes = [f"{r}: {_row_text(g, r)}" for r in range(top, g.nrows + 1)
             if g.row_values(r) and not any(parse_amount(v).value is not None for _, v in g.row_values(r))][:40]
    notes = [x for x in notes if x not in blocks]
    text = (f"급여대장 보기 [{vid}]. 직원 한 명 = {h}줄 블록, 첫 블록은 {top}행부터.\n"
            f"[헤더·제목 줄]\n" + "\n".join(band) + "\n[첫 두 직원 블록]\n" + "\n".join(blocks)
            + ("\n[표 안·아래의 숫자 없는 줄 (범례·각주일 수 있음)]\n" + "\n".join(notes) if notes else "")
            + ("\n[표 바깥 글자]\n" + " / ".join(getattr(g, "context", [])[:8]) if getattr(g, "context", None) else ""))
    opts = _choices()
    qs = []
    for (dr, c), ex in cells.items():
        lab = label_of(g, top, h, dr, c)
        qs.append({"type": "choice", "name": f"c_{dr}_{c}",
                   "instructions": f"블록 안 {dr + 1}번째 줄 {c}열 칸. 헤더/라벨 글자: '{lab}'. "
                                   f"이 칸에 들어 있는 값 예: {', '.join(repr(x) for x in ex)}. 이 칸은 무엇인가? "
                                   "'정산' 열은 건강보험정산·장기요양정산 외에는 pay:?/ded:? 로.",
                   "choices": opts})
    return {"model": cfg.decision_model, "input": text, "questions": qs}


def assemble(ans, g, top, h, cells, vids):
    fields, probs = [], {}
    for dr, c in cells:
        tops = _top(ans, f"c_{dr}_{c}", 1)
        if not tops:
            continue
        val, p = tops[0]
        lab = label_of(g, top, h, dr, c) or f"{dr + 1}줄{c}열"
        f = {"dr": dr, "c": c, "label": lab}
        if val.startswith("id:"):
            f.update(role="id", std=val[3:])
        elif val in ("gross", "dedtot", "net", "att", "info", "ignore"):
            f.update(role=val, std=None)
        elif val.startswith(("pay:", "ded:")):
            role, std = val.split(":", 1)
            f.update(role=role, std=None if std == "?" or p < LOW_P else std)
        else:
            continue
        if f["role"] == "att":
            f["role"] = "info"      # 근태 표준명은 묻지 않았으므로 표시용으로 (금액 검산에 안 들어감)
        probs[(dr, c)] = p
        fields.append(f)
    _tidy(fields, probs, ans)
    return {"views": vids, "first_data_row": top, "block_height": h, "fields": fields}


def _tidy(fields, probs, ans):
    """형식 검사에 걸릴 것을 결정적으로 정리: 성명 1개(성명 확률 최대 칸), 정산 열, 같은 표준명 중복(확률 높은 칸만)."""
    def p_name(f):
        a = ans.get(f"c_{f['dr']}_{f['c']}") or {}
        return next((x["probability"] for x in a.get("probabilities", []) if x["value"] == "id:성명"), 0)
    names = [f for f in fields if f["role"] == "id" and f["std"] == "성명"]
    if len(names) != 1:
        best = max(fields, key=p_name, default=None)
        for f in names:
            f.update(role="info", std=None)
        if best is not None and p_name(best) > 0:
            best.update(role="id", std="성명")
    for f in fields:
        if f["role"] in ("pay", "ded") and f.get("std") and "정산" in f["label"].replace(" ", "") \
                and f["std"] not in L.SETTLE_STD:
            f["std"] = None
    by = {}
    for f in fields:
        if f["role"] in ("pay", "ded", "id") and f.get("std") and f["std"] not in L.MULTI_OK:
            by.setdefault((f["role"], f["std"]), []).append(f)
    exact = lambda f: re.sub(r"\s", "", f["label"]) == f["std"]
    for fs in by.values():
        # 같은 표준명이 여러 칸: 헤더 글자가 표준명과 똑같은 칸 우선, 그다음 확률 (실측: 직무수당·직책수당 → 둘 다 직책수당)
        fs.sort(key=lambda f: (not exact(f), -probs.get((f["dr"], f["c"]), 0)))
        for f in fs[1:]:
            if f["role"] == "id":
                f.update(role="info", std=None)
            else:
                f["std"] = None


def run_decisions(path: str, year: int = 2026, transport=None, cfg=None) -> Run:
    cfg = cfg or config.load()
    transport = transport or config.transport(cfg, "decisions")
    run = Run(os.path.basename(path), cfg.decision_model)
    views = V.views(path)
    t0 = time.time()

    def call(body, what):
        resp = transport(body)
        run.turns += 1
        run.tool_calls += len(body["questions"])
        u = resp.get("usage") or {}
        run.tokens_in += u.get("input_tokens", 0)
        run.tokens_out += u.get("output_tokens", 0)
        run.cached_in = getattr(run, "cached_in", 0) + (u.get("input_tokens_details") or {}).get("cached_tokens", 0)
        ans = {a.get("name"): a for a in resp.get("answers", [])}
        run.trace.append({"turn": run.turns, "tool": what, "questions": len(body["questions"]),
                          "answers": {k: (v.get("choice"), v.get("confidence")) for k, v in list(ans.items())[:80]}})
        return ans

    try:
        st = call(structure_body(cfg, views), "구조")
        tried = set()
        for _, vid, h, top in candidates(st, views, k=3):
            sib = siblings(views, vid)
            key = (tuple(sib), h, top)
            if key in tried:
                continue          # 같은 양식 다른 쪽이 1위로 뽑혀도 같은 시도 (1차 실측: 중복 시도)
            if len(tried) >= cfg.dec_tries:
                break
            tried.add(key)
            g = views[vid]
            cells = field_cells([views[v] for v in sib], top, h)
            if not cells:
                continue
            ans = call(cells_body(cfg, g, vid, top, h, cells), f"칸 {vid} h={h} r={top}")
            spec = assemble(ans, g, top, h, cells, sib)
            ev = L.evaluate(spec, views, year)
            run.tries.append({"spec": spec, "eval": ev})
            from .assist import _ok
            if _ok(ev):
                run.final_spec, run.final_eval, run.stop = spec, ev, "검산 전원 통과"
                break
        else:
            b = run.best()
            if b and b["eval"].get("n"):
                run.final_spec, run.final_eval = b["spec"], b["eval"]
                run.stop = "후보 소진 → 시도 중 최선"
            else:
                run.stop = "실패: 쓸 만한 배치표 없음"
    except Exception as e:
        run.stop = f"호출 실패: {type(e).__name__}: {str(e)[:200]}"
    run.seconds = time.time() - t0
    return run
