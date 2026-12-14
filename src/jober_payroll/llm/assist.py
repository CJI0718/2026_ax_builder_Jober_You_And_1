"""파이프라인 부착점 — 직원 0명 또는 여러 줄 배치가 의심되는 파일만 LLM으로 보완한다.

탈부착 계약
- 꺼짐(JOBER_LLM≠1): pipeline은 이 모듈을 import하지 않는다 → 기존과 완전히 같다.
- 켜짐: 구조가 의심되는 경우 _better를 통과해야 기존 결과를 바꾼다. 판정은 verify_all이 한다.
- 매 시도는 loop/llm/runs/ 에 남는다 (요약 1줄 runs.jsonl + 전체 기록 json).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections import Counter

from . import config, layout as L, views as V

LOG_DIR = os.path.join(config.ROOT, "loop", "llm", "runs")
CACHE_DIR = os.path.join(config.ROOT, "outputs", "llm_cache")
TRUST_Q = ("LLM 배치표로 읽은 표 — 원본 헤더가 표준 항목에 맞게 연결됐는지 한 번 확인 "
           "(금액은 원본 셀 그대로, 검산은 규칙 엔진이 함)")


def fingerprint(path: str) -> str:
    """양식 지문. 열 이동과 P01/P02 같은 코드 변경은 구분하고 날짜 숫자는 무시한다."""
    parts = []
    for vid, g in sorted(V.views(path).items()):
        words = []
        for r in range(1, min(g.nrows, 8) + 1):
            for c, v in g.row_values(r):
                if isinstance(v, str) and not re.fullmatch(r"[\d,.\-\s/:()]+", v):
                    label = v if re.fullmatch(r"[a-zA-Z]+[\w.-]*\d[\w.-]*", v.strip()) else re.sub(r"\d", "", v)
                    words.append(f"{r},{c}:" + " ".join(label.split()))
        # ERP 양식은 같은 코드라도 아래 범례가 바뀌면 전혀 다른 항목이다.
        if g.kind in ("xlsx", "csv", "xls"):
            from ..patterns import legend
            words.extend(f"{k}={v}" for k, v in sorted(legend(g).items()))
        parts.append(vid.split(":")[0] + "|" + "|".join(words))
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:16]


def _cache_get(fp):
    p = os.path.join(CACHE_DIR, fp + ".json")
    return json.load(open(p, encoding="utf-8")) if os.path.isfile(p) else None


def _cache_put(fp, spec):
    os.makedirs(CACHE_DIR, exist_ok=True)
    json.dump(spec, open(os.path.join(CACHE_DIR, fp + ".json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def _remap_views(spec, views):
    """캐시된 배치표의 보기 id가 이번 파일에 없으면(쪽 수가 달라짐) 같은 종류의 보기 전부로 바꾼다."""
    vs = [v for v in spec.get("views", []) if v in views]
    if len(vs) == len(spec.get("views", [])) and not spec.get("start_rows"):
        return spec
    kind = (spec.get("views") or ["pdftable:"])[0].split(":")[0]
    out = {**spec, "views": vs if len(vs) == len(spec.get("views", [])) else sorted(v for v in views if v.startswith(kind + ":"))}
    if spec.get("start_rows"):       # 시작 행은 인원이 바뀌면 달라지므로 이 파일의 사번으로 다시 찾는다 (못 찾으면 새로 푼다)
        from .decide import id_starts
        out["start_rows"] = {v: id_starts(views[v]) for v in out["views"]}
    return out


# 규칙 엔진이 스스로 '표 구조를 잘못 읽었을 수 있다'고 남긴 보류 사유 (extract.py)
DOUBT_MARKS = ("직원 한 명이 2줄보다 긴 블록", "둘째 줄의 금액 항목")


def trigger(res) -> str | None:
    """LLM을 부를 이유. None이면 부르지 않는다 (규칙 엔진 결과 그대로)."""
    if not res.records:
        return "0명"
    if 2 * sum(_doubted(r) for r in res.records) >= len(res.records):      # 절반 이상 (전원이면 부서명을 직원으로 읽은 줄 때문에 놓침)
        return "구조 의심"
    return None


def _doubted(rec) -> bool:
    return any(q.startswith(DOUBT_MARKS) for q in rec.questions)


def _better(rule_recs, ev, llm_recs) -> bool:
    """구조 의심 파일에서 LLM 결과를 채택할 조건: 더 많이(같거나) 읽고, 배치표가 쓸 만하고(_good),
    규칙이 의심 없이 읽은 이름을 모두 포함. (의심한 줄은 부서명 등을 직원으로 읽은 것일 수 있어 인원 비교에서 뺀다)"""
    rule_recs = [r for r in rule_recs if not _doubted(r)]
    names = Counter(r.employee.name for r in llm_recs)
    return (ev.get("n", 0) >= len(rule_recs) and _good(ev)
            and Counter(r.employee.name for r in rule_recs) <= names)


MIN_COVERAGE = 0.9

# 앱은 조치할 때마다 모든 파일을 다시 읽는다 → 못 푼 파일로 같은 호출을 반복하지 않게 이 프로세스 동안 기억한다
_TRIED: dict = {}      # 파일 내용 → (배치표, 평가). 성공 기준 미달이라 디스크 캐시에는 안 남긴 결과
_DAY = {"date": "", "n": 0}


def _blocked(cfg) -> str | None:
    """하루 상한에 닿았으면 그 이유. 부를 거면 오늘 횟수를 1 올린다."""
    today = time.strftime("%Y-%m-%d")
    if _DAY["date"] != today:
        _DAY.update(date=today, n=0)
    if cfg.daily_files and _DAY["n"] >= cfg.daily_files:
        return f"오늘 AI 사용 상한({cfg.daily_files}개 파일)에 닿음 — 내일 다시 시도"
    _DAY["n"] += 1
    return None


def _file_key(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def _ok(ev):
    """성공 = 형식 통과 · 1명 이상 · 전원 검산 통과 · 금액 블록의 90% 이상을 직원·합계로 읽음."""
    return bool(ev and ev.get("ok") and ev.get("n") and not ev.get("unread_money_rows")
                and not ev.get("errors") and ev.get("sums_ok") == ev.get("n")
                and ev.get("coverage", 0) >= MIN_COVERAGE)


def _good(ev):
    """배치표로 쓸 만함 = 금액 줄의 90% 이상을 읽고, 3분의 2 이상의 직원이 검산까지 맞음.
    모든 직원이 같은 배치표를 쓰므로 대다수가 맞으면 배치는 맞은 것이고, 나머지는 원본 쪽 문제일 수 있다
    (팀원 시험 08: 일부러 틀린 합계·'190,000×14일'). 검산이 안 맞는 직원은 어차피 보류된다."""
    return bool(_ok(ev) or (ev and ev.get("ok") and not ev.get("unread_money_rows")
                            and not ev.get("errors") and ev.get("sums_ok", 0) >= 2
                            and 3 * ev["sums_ok"] >= 2 * ev["n"] and ev.get("coverage", 0) >= MIN_COVERAGE))


def _solve(path, year, transport, cfg, summary):
    """모드별 풀이. react: GPT ReAct / decisions: Decisions API 객관식 / cascade: decisions → 쓸 만한 배치표(_good)가 아니면 react.
    transport는 테스트용 각본 — dict면 {'responses': fn, 'decisions': fn}, 함수면 그 모드의 전송."""
    tr = transport if isinstance(transport, dict) else {"responses": transport, "decisions": transport}
    mode = cfg.mode if cfg.mode in ("react", "decisions", "cascade") else "react"
    summary["mode"] = mode
    parts, run = [], None
    if mode in ("decisions", "cascade"):
        from .decide import run_decisions
        run = run_decisions(path, year, transport=tr.get("decisions"), cfg=cfg)
        parts.append(("decisions", run))
    if mode == "react" or (mode == "cascade" and not _good(run.final_eval)):
        from .agent import run_agent
        run = run_agent(path, year, transport=tr.get("responses"), cfg=cfg)
        parts.append(("react", run))
    agg = {"turns": 0, "tool_calls": 0, "tokens_in": 0, "tokens_out": 0, "tokens_reasoning": 0, "images": 0, "tries": 0}
    for _, r in parts:
        s = r.summary()
        for k in agg:
            agg[k] += s.get(k) or 0
    from .agent import rank
    best = max(parts, key=lambda x: rank(x[1].final_eval))      # 같으면 먼저 푼 쪽. 뒤에 돌린 ReAct가 더 나쁠 수도 있다
    run = best[1]
    last = run.summary()
    summary.update(source="모델", **agg, stop=" → ".join(f"{n}: {r.stop}" for n, r in parts), reason=last.get("reason", ""),
                   seconds=round(sum(r.seconds for _, r in parts), 1), solved_by=best[0],
                   steps=[{"by": n, **{k: v for k, v in r.summary().items() if k not in ("file",)},
                           "cached_in": getattr(r, "cached_in", 0)} for n, r in parts])
    if len(parts) > 1:      # 기록에는 두 단계 모두 남긴다
        run.trace = [{"by": n, **t} for n, r in parts for t in r.trace]
        run.tries = [{"by": n, **t} for n, r in parts for t in r.tries]
    return run, run.final_spec, run.final_eval


def assist(path: str, res, year: int = 2026, transport=None, cfg=None, log_dir=None):
    cfg = cfg or config.load()
    why = trigger(res)
    if why is None:                  # 규칙 엔진이 문제없이 읽은 파일은 손대지 않는다
        return None
    views = V.views(path)
    if not views:
        return None
    fp = fingerprint(path)
    t0 = time.time()
    summary = {"file": os.path.basename(path), "fingerprint": fp, "model": cfg.model, "trigger": why,
               "rule_n": len(res.records), "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    spec, ev, run = None, None, None
    cached = _cache_get(fp) if cfg.cache else None
    if cached:
        spec = _remap_views(cached, views)
        ev = L.evaluate(spec, views, year)
        summary.update(source="캐시", turns=0, tool_calls=0, tokens_in=0, tokens_out=0)
        if not _ok(ev):
            spec, ev = None, None    # 캐시가 안 맞으면 새로 시도
    if spec is None:
        key = _file_key(path)
        if cfg.cache and key in _TRIED:
            spec, ev = _TRIED[key]
            summary.update(source="앞선 시도", turns=0, tool_calls=0, tokens_in=0, tokens_out=0, stop="앞서 시도한 결과")
        else:
            stop = _blocked(cfg)
            if stop:
                res.skipped.append(f"LLM 보조: {stop}")
                return None
            run, spec, ev = _solve(path, year, transport, cfg, summary)
            if cfg.cache and not _ok(ev) and "호출 실패" not in summary.get("stop", ""):   # 통신 오류는 다시 시도
                _TRIED[key] = (spec, ev)
    summary["seconds_total"] = round(time.time() - t0, 1)
    added = 0
    if spec and ev and ev.get("ok") and ev.get("n"):
        ap = L.apply(spec, views, year)
        if why == "구조 의심" and not _better(res.records, ev, ap.records):
            res.skipped.append("LLM 보조: 배치표 결과가 규칙 엔진보다 낫지 않아 규칙 결과 유지")
            summary["adopted"] = False
        else:
            for rec in ap.records:
                if not cfg.trust:
                    rec.questions.append(TRUST_Q)
            replaced = len(res.records)
            res.tables[:] = ap.tables
            seen = {f"'{t.sheet}':" for t in ap.tables}
            res.skipped[:] = [s for s in res.skipped if not (
                "직원 표 헤더" in s and any(s.startswith(prefix) for prefix in seen))]
            res.skipped.extend(ap.skipped)
            res.records[:] = ap.records          # 0명이면 덧붙임, 구조 의심이면 규칙 결과를 바꿔 끼움
            added = len(ap.records)
            summary["adopted"] = True
            res.skipped.append(f"LLM 보조({summary['source']}, {why}): 배치표로 {added}명 읽음"
                               + (f" — 규칙 엔진의 {replaced}명(구조 의심)을 대체" if replaced else "")
                               + f" — 보기 {', '.join(v for v, _ in ap.grids)}")
            if cfg.cache and summary["source"] == "모델" and _ok(ev):
                _cache_put(fp, spec)
    else:
        res.skipped.append(f"LLM 보조: 배치표를 찾지 못함 ({summary.get('stop', '')})")
    summary.update(added=added, n=(ev or {}).get("n", 0), sums_ok=(ev or {}).get("sums_ok", 0),
                   confirmed_in_eval=(ev or {}).get("confirmed", 0), score=(ev or {}).get("score", 0))
    res.llm = summary
    _log(summary, spec, ev, run, log_dir or LOG_DIR)
    return summary


def _log(summary, spec, ev, run, log_dir):
    os.makedirs(log_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = re.sub(r"[^\w가-힣.-]", "_", summary["file"])[:60]
    full = {"summary": summary, "spec": spec, "eval": ev,
            "tries": run.tries if run else [], "trace": run.trace if run else []}
    name = f"{stamp}_{base}.json"
    summary["log"] = name
    json.dump(full, open(os.path.join(log_dir, name), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    with open(os.path.join(log_dir, "runs.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({**summary, "log": name}, ensure_ascii=False) + "\n")
