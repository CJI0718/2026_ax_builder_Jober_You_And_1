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
from ..patterns import legend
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


def _view_keys(views):
    """같은 길이의 한글 시트명이 밑줄로 치환되어 서로의 답을 덮지 않게 한다."""
    keys = {v: _vname(v) for v in views}
    if len(set(keys.values())) != len(keys) or any(len(k) > 54 for k in keys.values()):
        return {v: f"view_{i}" for i, v in enumerate(views)}
    return keys


def _row_text(g, r):
    return "  ".join(f"({c}){str(v).replace(chr(10), '⏎')[:60]}" for c, v in g.row_values(r))


def structure_body(cfg, views):
    """보기마다 줄 수·시작 행 질문 + 어느 보기인가 질문."""
    parts, qs = [], []
    keys = _view_keys(views)
    for vid, g in views.items():
        parts.append(V.show_raw(g, vid, 1, min(g.nrows, 45)))
        rows = [str(r) for r in range(1, min(g.nrows, 60) + 1)] or ["1"]
        if len(rows) < 2:
            rows.append("2")
        qs.append({"type": "choice", "name": f"h__{keys[vid]}",
                   "instructions": f"보기 [{vid}]에서 직원 한 명의 자료가 차지하는 행 수(블록 높이)는? "
                                   "한 줄 1인 표면 1. 블록 사이 구분용 빈 줄이 있으면 그 줄도 센다.",
                   "choices": [{"value": h} for h in HEIGHTS]})
        qs.append({"type": "choice", "name": f"r__{keys[vid]}",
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
    keys = _view_keys(views)
    for vid, pv in vs:
        if vid not in views:
            continue
        for h, ph in _top(ans, f"h__{keys[vid]}", k):
            for r, pr in _top(ans, f"r__{keys[vid]}", k):
                out.append((pv * ph * pr, vid, int(h), int(r)))
        ids = id_starts(views[vid])
        if ids:         # 사번 모양으로 찾은 시작 행 — 간격이 불규칙한 표(소계가 낀 표)도 잡는다
            gaps = [b - a for a, b in zip(ids, ids[1:])]
            h = max(set(gaps), key=gaps.count)
            if 2 <= h <= L.MAX_BLOCK:
                out.append((pv * 0.9, vid, h, ids[0]))
        for h, first in periods(views[vid]).items():
            tops = [int(r) for r, _ in _top(ans, f"r__{keys[vid]}", k)] or [first]
            for r in tops:
                if not any(x[1:] == (vid, h, r) for x in out):
                    out.append((pv * 0.5, vid, h, r))       # 코드 후보: 보기 확률의 절반으로 순위
    return sorted(out, reverse=True)


def row_structure(views):
    """단일 표에서 이름·생일·금액 위치가 매 행 반복되면 구조 질문만 생략한다."""
    if len(views) != 1:
        return
    vid, g = next(iter(views.items()))
    if (g.kind not in ("xlsx", "xls", "xlsm", "csv") or g.transposed or g.hidden_rows
            or g.hidden_cols or g.uncached or not 7 <= g.ncols <= 256):
        return
    from ..extract import _norm_birth, _is_name
    from ..normalize import parse_amount, valid_birth
    for header in range(1, min(g.nrows-2, 31)):
        labels = [(c, str(v).strip()) for c, v in g.row_values(header)]
        names = [c for c, v in labels if v in ("성명", "직원명", "사원명", "이름")]
        births = [c for c, v in labels if v in ("생년월일", "생일")]
        if len(names) != 1 or len(births) != 1 or len(labels) < 7:
            continue
        name, birth = names[0], births[0]
        top, end, signature = header+1, header, None
        for r in range(top, g.nrows+1):
            values = g.row_values(r)
            money = {c for c, v in values if c not in (name, birth) and parse_amount(v).value is not None}
            if not money and not g.get(r, name) and not g.get(r, birth):
                continue
            if (r != end+1 or len(money) < 5 or (signature and money != signature)
                    or not _is_name(g.get(r, name)) or not valid_birth(_norm_birth(g.get(r, birth)) or "")):
                return
            end, signature = r, money
        if end-top >= 2:
            return vid, top
        return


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
    if g.kind in ("xlsx", "xls", "xlsm"):
        return [vid]   # 엑셀은 layout.apply에서 시트마다 실제 열 제목·기간·금액을 대조한다.
    kind = vid.split(":")[0]
    head = lambda x: [str(v) for r in range(1, 4) for _, v in x.row_values(r) if isinstance(v, str)]
    same = [v for v, x in views.items() if v.split(":")[0] == kind and x.ncols == g.ncols and head(x)[:6] == head(g)[:6]]
    return same if len(same) > 1 else [vid]


def _shape(v) -> str | None:
    """사번처럼 생긴 글자의 모양: 'NC-101' → 'AA-999', '1004' → '9999'. 날짜·금액·글은 None."""
    t = str(v).split("\n")[0].strip()
    if not re.fullmatch(r"[A-Za-z]{0,5}-?\d{2,6}(-\d{1,4})?", t) or re.fullmatch(r"(19|20)\d\d-\d\d?", t):
        return None
    return re.sub(r"[A-Za-z]", "A", re.sub(r"\d", "9", t))


def id_starts(g) -> list[int]:
    """코드가 찾는 직원 시작 행: 앞쪽 3열에서 모양이 같은 사번이 2번 이상 나오는 행들 (간격이 불규칙해도 됨)."""
    best = []
    for c in range(1, min(3, g.ncols) + 1):
        by = {}
        for r in range(1, g.nrows + 1):
            sh = _shape(g.get(r, c)) if g.get(r, c) is not None else None
            if sh:
                by.setdefault(sh, []).append(r)
        for rows in by.values():
            if len(rows) >= 2 and len(rows) > len(best):
                best = rows
    return best


def block_starts(g, top, h):
    """시작 행 목록: 사번으로 찾은 것이 top에서 시작하면 그것, 아니면 일정 간격."""
    ids = id_starts(g)
    if ids and ids[0] == top and h > 1:
        return ids
    return list(range(top, g.nrows + 1, h))


def field_cells(grids, top, h, starts=None):
    """블록 안 '값': 모든 쪽·모든 블록에서 한 번이라도 값이 있고, 블록마다 늘 같은 글자(라벨)가 아닌 것.
    (1차 실측: 앞 3명만 보면 일부 직원에게만 있는 상여금·직무수당 칸을 놓침)
    한 칸에 늘 같은 개수의 값이 들어 있으면('연금 / 건강') 값마다 따로 묻는다.
    반환: {(dr, c) 또는 (dr, c, part): [예시 값 최대 2개]}"""
    seen = {}
    for i, g in enumerate(grids):
        for t in (starts[i] if starts else range(top, g.nrows + 1, h)):
            for dr in range(h):
                if t + dr <= g.nrows:
                    for c, v in g.row_values(t + dr):
                        seen.setdefault((dr, c), []).append(str(v).strip())
    cells = {}

    def put(key, vals):
        if len(vals) >= 2 and len(set(vals)) == 1 and not re.search(r"\d", vals[0]) and vals[0] != "-":
            return                # 블록마다 같은 글자 = 라벨 ('식대 200,000'처럼 숫자가 있으면 모두 같은 금액인 것)
        cells[key] = list(dict.fromkeys(vals))[:2]
    for (dr, c), vals in sorted(seen.items()):
        ks = [len(L.tokens(v)) for v in vals]
        k = max(set(ks), key=ks.count)
        if 2 <= k <= 6 and ks.count(k) >= 0.6 * len(ks):
            for part in range(k):
                put((dr, c, part), [L.tokens(v)[part] for v in vals if len(L.tokens(v)) > part])
        else:
            put((dr, c), vals)
    return cells


_MARKS = "①②③④⑤⑥⑦⑧⑨"


def label_of(g, top, h, dr, c, part=None, ex=()):
    """값의 헤더 글자: ① 값마다 붙은 이름('기본급 5,200,000') ② 머리글 칸의 '② 소득세'처럼 줄 번호가 맞는 것
    ③ 첫 블록 바로 위 h줄 헤더 띠의 같은 칸 ④ 그 열의 가장 가까운 머리글 중 조각 수가 맞는 것
    ⑤ 같은 블록 줄에서 왼쪽에 있는 라벨 글자(세로 카드형)."""
    named = [m.group(1).strip() if m else None for m in (L._NAMED.fullmatch(x) for x in ex)]
    if named and named[0] and len(set(named)) == 1 and len(named[0]) <= 20:
        return named[0]

    def piece(v):
        ts = L.tokens(v)
        return ts[part] if part is not None and part < len(ts) else " ".join(v.split())
    for r in range(top - 1, max(0, top - 7), -1):
        v = g.get(r, c)
        if isinstance(v, str) and dr < len(_MARKS) and _MARKS[dr] in v:
            line = next(x for x in v.split("\n") if _MARKS[dr] in x)
            return piece(line.split(_MARKS[dr], 1)[1])
    hr = top - h + dr
    if hr >= 1:
        v = g.get(hr, c)
        if isinstance(v, str) and v.strip():
            return piece(v)
    if part is not None:
        for r in range(top - 1, max(0, top - 7), -1):
            v = g.get(r, c)
            if isinstance(v, str) and part < len(L.tokens(v)):
                return piece(v)
    for cc, v in sorted(g.row_values(top + dr), reverse=True):
        if cc < c and isinstance(v, str) and v.strip() and not re.search(r"\d", v):
            return piece(v)
    return ""


def _cname(key):
    return "c_" + "_".join(str(x) for x in key)


def cells_body(cfg, g, vid, top, h, cells, starts=None):
    band = [f"{r}: {_row_text(g, r)}" for r in range(max(1, top - max(h, 3)), top)]
    firsts = (starts or [top, top + h])[:2]
    blocks = [f"{r}: {_row_text(g, r)}" for s in firsts for r in range(s, min(g.nrows, s + h - 1) + 1)]
    from ..normalize import parse_amount
    notes = [f"{r}: {_row_text(g, r)}" for r in range(top, g.nrows + 1)
             if g.row_values(r) and not any(parse_amount(v).value is not None for _, v in g.row_values(r))][:40]
    notes = [x for x in notes if x not in blocks]
    text = (f"급여대장 보기 [{vid}]. 직원 한 명 = {h}줄 블록, 첫 블록은 {top}행부터.\n"
            f"[헤더·제목 줄]\n" + "\n".join(band) + "\n[첫 두 직원 블록]\n" + "\n".join(blocks)
            + ("\n[표 안·아래의 숫자 없는 줄 (범례·각주일 수 있음)]\n" + "\n".join(notes) if notes else "")
            + ("\n[표 바깥 글자]\n" + " / ".join(getattr(g, "context", [])[:8]) if getattr(g, "context", None) else ""))
    opts = _choices()
    codes = legend(g)
    qs = []
    for key, ex in cells.items():
        dr, c, part = (*key, None)[:3]
        lab = label_of(g, top, h, dr, c, part, ex)
        mean = f" (범례에 적힌 뜻: '{codes[lab]}')" if lab in codes else ""
        nth = "" if part is None else f" 안의 {part + 1}번째 값 (칸을 '/'·줄바꿈으로 나눔)"
        qs.append({"type": "choice", "name": _cname(key),
                   "instructions": f"블록 안 {dr + 1}번째 줄 {c}열 칸{nth}. 헤더/라벨 글자: '{lab}'{mean}. "
                                   f"이 칸에 들어 있는 값 예: {', '.join(repr(x) for x in ex)}. 이 칸은 무엇인가? "
                                   "'정산' 열은 건강보험정산·장기요양정산 외에는 pay:?/ded:? 로.",
                   "choices": opts})
    return {"model": cfg.decision_model, "input": text, "questions": qs}


def assemble(ans, g, top, h, cells, vids, start_rows=None):
    fields, probs = [], {}
    for key in cells:
        dr, c, part = (*key, None)[:3]
        tops = _top(ans, _cname(key), 1)
        if not tops:
            continue
        val, p = tops[0]
        ex = cells[key] if isinstance(cells, dict) else ()
        lab = label_of(g, top, h, dr, c, part, ex) or f"{dr + 1}줄{c}열"
        f = {"dr": dr, "c": c, "label": lab}
        if part is not None:
            f["part"] = part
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
        probs[key] = p
        fields.append(f)
    _tidy(fields, probs, ans)
    spec = {"views": vids, "first_data_row": top, "block_height": h, "fields": fields}
    if start_rows:
        spec["start_rows"] = start_rows
    return spec


def _repair(spec, ev, views, year):
    """표준명을 못 붙인 지급·공제 칸이 사실은 메모('사우회비 15,000'이 적힌 정산내역 칸)일 수 있다.
    하나씩 빼 보고 검산이 맞는 직원이 늘 때만 표시용(info)으로 바꾼다. 모델을 부르지 않는다."""
    for i, f in enumerate(spec["fields"]):
        if f["role"] in ("pay", "ded") and not f.get("std"):
            s2 = {**spec, "fields": [{**x, "role": "info"} if j == i else x for j, x in enumerate(spec["fields"])]}
            e2 = L.evaluate(s2, views, year)
            if e2.get("ok") and e2["sums_ok"] > ev.get("sums_ok", 0):
                spec, ev = s2, e2
    return spec, ev


def _fkey(f):
    return (f["dr"], f["c"]) if f.get("part") is None else (f["dr"], f["c"], f["part"])


def _tidy(fields, probs, ans):
    """형식 검사에 걸릴 것을 결정적으로 정리: 성명 1개(성명 확률 최대 칸), 정산 열, 같은 표준명 중복(확률 높은 칸만)."""
    def p_name(f):
        a = ans.get(_cname(_fkey(f))) or {}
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
        fs.sort(key=lambda f: (not exact(f), -probs.get(_fkey(f), 0)))
        for f in fs[1:]:
            if f["role"] == "id":
                f.update(role="info", std=None)
            else:
                f["std"] = None


def _answers(resp, questions):
    """요청에 없는 선택지·비정상 확률·중복 답변은 배치표에 반영하지 않는다."""
    choices = {q["name"]: {c["value"] for c in q["choices"]} for q in questions}
    answers = resp.get("answers")
    if not isinstance(answers, list):
        raise ValueError("객관식 답변 목록 누락")
    out = {}
    for a in answers:
        if not isinstance(a, dict) or not isinstance(a.get("name"), str) or a["name"] not in choices:
            raise ValueError("질문과 일치하지 않는 답변")
        key = a["name"]
        if key in out:
            raise ValueError("같은 질문에 여러 개의 답변")
        if a.get("type") == "choice":
            if not isinstance(a.get("choice"), str) or a["choice"] not in choices[key]:
                raise ValueError("선택지에 없는 답변")
            ps = a.get("probabilities") or []
            if not isinstance(ps, list) or not all(
                    isinstance(p, dict) and isinstance(p.get("value"), str) and p["value"] in choices[key]
                    and type(p.get("probability")) in (int, float) and 0 <= p["probability"] <= 1 for p in ps):
                raise ValueError("잘못된 선택지 또는 확률")
            a = {**a, "probabilities": ps}
        out[key] = a
    return out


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
        run.count_usage(resp)
        ans = _answers(resp, body["questions"])
        run.trace.append({"turn": run.turns, "tool": what, "questions": len(body["questions"]),
                          "answers": {k: (v.get("choice"), v.get("confidence")) for k, v in list(ans.items())[:80]}})
        return ans

    try:
        from . import titles
        pages = titles.multiline(views) if cfg.titles_only else None
        if pages:
            # 구조와 원본 좌표는 로컬에서 대조했다. 승인된 제목만 한 번에 분류한다.
            answers = call(titles.questions(cfg.decision_model, pages), "다단 제목")
            selected = [_top(answers, f"item{i}", 1) for i in range(len(pages.money))]
            picked = [p[0][0] if p and p[0][1] >= LOW_P else "unknown" for p in selected]
            spec = titles.specification(pages, picked)
            from .assist import _ok
            if spec:
                ev = L.evaluate(spec, views, year)
                if _ok(ev) and ev["n"] == len(pages.starts):
                    run.tries.append({"spec": spec, "eval": ev})
                    run.final_spec, run.final_eval, run.stop = spec, ev, "다단 제목과 전원 검산 통과"
            options = []
        elif cfg.titles_only:
            options = []
        elif known := row_structure(views):
            vid, top = known
            options = [(1., vid, 1, top)]
            run.trace.append({"turn": 0, "tool": "구조 확인", "view": vid, "first": top, "height": 1})
        else:
            st = call(structure_body(cfg, views), "구조")
            options = candidates(st, views, k=3)
        tried = set()
        for _, vid, h, top in options:
            sib = siblings(views, vid)
            key = (tuple(sib), h, top)
            if key in tried:
                continue          # 같은 양식 다른 쪽이 1위로 뽑혀도 같은 시도 (1차 실측: 중복 시도)
            if len(tried) >= cfg.dec_tries:
                break
            tried.add(key)
            g = views[vid]
            by_id = h > 1 and all((id_starts(views[v]) or [0])[0] == top for v in sib)
            starts = {v: id_starts(views[v]) for v in sib} if by_id else None
            cells = field_cells([views[v] for v in sib], top, h, list(starts.values()) if starts else None)
            if not cells or len(cells) > 390:
                continue
            ans = call(cells_body(cfg, g, vid, top, h, cells, starts and starts[vid]), f"칸 {vid} h={h} r={top}")
            spec = assemble(ans, g, top, h, cells, sib, starts)
            ev = L.evaluate(spec, views, year)
            from .assist import _ok
            if ev.get("ok") and ev.get("n") and not _ok(ev):
                spec, ev = _repair(spec, ev, views, year)
            run.tries.append({"spec": spec, "eval": ev})
            if _ok(ev):
                run.final_spec, run.final_eval, run.stop = spec, ev, "검산 전원 통과"
                break
    except Exception as e:
        if isinstance(e, config.ProviderBusy):
            run.retry_after = e.seconds
        run.stop = f"호출 실패: {type(e).__name__}: {str(e)[:200]}"
    if run.final_spec is None:
        b = run.best()
        if b and b["eval"].get("n"):
            run.final_spec, run.final_eval = b["spec"], b["eval"]
            run.recovered = bool(run.stop)
            run.stop = (run.stop or "후보 소진") + " → 시도 중 최선"
        elif not run.stop:
            run.stop = "실패: 쓸 만한 배치표 없음"
    run.seconds = time.time() - t0
    return run
