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
import tempfile
import time
import uuid
from collections import Counter
from dataclasses import replace
from pathlib import Path

from . import config, layout as L, views as V
from ..page_blocks import PARTIAL

LOG_DIR = os.path.join(config.ROOT, "loop", "llm", "runs")
CACHE_DIR = os.path.join(config.ROOT, "outputs", "llm_cache")
TRUST_Q = ("LLM 배치표로 읽은 표 — 원본 헤더가 표준 항목에 맞게 연결됐는지 한 번 확인 "
           "(금액은 원본 셀 그대로, 검산은 규칙 엔진이 함)")


def fingerprint(path: str) -> str:
    """양식 지문. 열 이동과 P01/P02 같은 코드 변경은 구분하고 날짜 숫자는 무시한다."""
    parts = []
    for vid, g in sorted(V.views(path).items()):
        words = []
        for r in range(1, g.nrows + 1):
            row = g.row_values(r)
            # 긴 상단 안내문 뒤의 코드·여러 줄 헤더도 대조한다. 숫자만 쓴 열 코드도 순서를 보존한다.
            if g.kind in ("xlsx", "csv", "xls") and len(row) >= 2 and all(isinstance(v, str) for _, v in row):
                words.append(f"row:{r}:" + json.dumps(row, ensure_ascii=False))
            if r > 8:
                continue
            for c, v in row:
                if isinstance(v, str) and not re.fullmatch(r"[\d,.\-\s/:()]+", v):
                    label = v if re.fullmatch(r"[a-zA-Z]+[\w.-]*\d[\w.-]*", v.strip()) else re.sub(r"\d", "", v)
                    words.append(f"{r},{c}:" + " ".join(label.split()))
        # ERP 양식은 같은 코드라도 아래 범례가 바뀌면 전혀 다른 항목이다.
        if g.kind in ("xlsx", "csv", "xls"):
            from ..patterns import legend
            words.extend(f"{k}={v}" for k, v in sorted(legend(g).items()))
        parts.append(g.kind + "|" + vid.split(":")[0] + "|" + "|".join(words))
    return hashlib.sha1("\n".join(parts).encode("utf-8")).hexdigest()[:16]


def _cache_get(fp):
    try:
        spec = json.loads((Path(CACHE_DIR) / (fp + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    ids = spec.get("views") if isinstance(spec, dict) else None
    if isinstance(ids, list) and ids and all(isinstance(v, str) for v in ids) and len(set(ids)) == len(ids):
        return spec
    return None


def _write_json(path, obj):
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
            tmp = Path(f.name)
            json.dump(obj, f, ensure_ascii=False, indent=1, allow_nan=False)
        os.replace(tmp, path)
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)


def _cache_put(fp, spec):
    _write_json(Path(CACHE_DIR) / (fp + ".json"), spec)


def _remap_views(spec, views):
    """보기 이름이 바뀐 다중 시트에는 이전 시트의 배치표를 임의로 다시 연결하지 않는다."""
    vs = [v for v in spec.get("views", []) if v in views]
    if len(vs) == len(spec.get("views", [])) and not spec.get("start_rows"):
        return spec
    kind = (spec.get("views") or ["pdftable:"])[0].split(":")[0]
    if kind == "grid" and len(vs) != len(spec["views"]) and (len(views) > 1 or len(spec["views"]) > 1):
        return spec       # validate에서 없는 보기로 거절 → 새로 시도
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
    if all(any(q.startswith(PARTIAL) for q in r.questions) for r in res.records):
        return "다단 제목"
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
_TRIED: dict = {}      # 파일·실행 조건 → (배치표, 평가, 중단 복구 여부). 디스크에 저장하지 않은 결과
_COOLING: dict = {}    # 같은 내용의 파일을 다시 읽을 때만 적용하는 일시적 503 대기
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


def _file_key(path, cfg, year):
    with open(path, "rb") as f:
        return (os.path.abspath(path), hashlib.file_digest(f, "sha256").digest(), year, cfg.mode,
                cfg.model, cfg.decision_model, cfg.effort, cfg.dec_tries, cfg.replay, _review_enabled(cfg), cfg.titles_only)


def _review_enabled(cfg):
    return cfg.review_labels and cfg.mode == "cascade" and not cfg.trust


def _needs_labels(run):
    """코드의 뜻을 추측하지 않는다. 검산이 끝난 한 줄 표의 자연어 제목만 추가 검토한다."""
    if (not _ok(run.final_eval) or not run.final_spec or run.recovered
            or not any(t.get("tool") == "구조 확인" for t in run.trace)):
        return False
    gaps = [f for f in run.final_spec["fields"] if f["role"] in ("pay", "ded") and not f.get("std")]
    return bool(gaps) and all(re.search(r"[가-힣]{2,}|[A-Za-z]{2,}\s+[A-Za-z]{2,}", f.get("label", ""))
                              and not re.search(r"정산|소급|증감|누계|전월", f["label"]) for f in gaps)


def _complete_labels(original, proposal):
    """두 배치가 같은 사람과 같은 원본 열을 가리킬 때만 빈 표준명을 보충한다."""
    if (not proposal or len(original["views"]) != 1 or original["block_height"] != 1
            or any(original.get(k) != proposal.get(k) for k in ("views", "block_height", "first_data_row"))):
        return
    for layout in (original, proposal):
        if (layout.get("start_rows") or any(f.get("part") is not None or f["dr"] != 0 for f in layout["fields"])):
            return
        if len({f["c"] for f in layout["fields"]}) != len(layout["fields"]):
            return
    def relevant(spec):
        return {f["c"]: f for f in spec["fields"] if f["role"] in ("id", "pay", "ded", "gross", "dedtot", "net")}
    left, right = relevant(original), relevant(proposal)
    if left.keys() != right.keys():
        return
    for col, f in left.items():
        g = right[col]
        if f["role"] != g["role"]:
            return
        if f["role"] in ("id", "pay", "ded") and (
                not g.get("std") or (f.get("std") and f["std"] != g["std"])):
            return
    # 모든 좌표와 원문, 맥락 정보는 첫 배치를 유지한다. 두 번째 응답에서 표준명만 받는다.
    fields = [{**f, "std": right[f["c"]]["std"]} if f["role"] in ("pay", "ded") and not f.get("std")
              else f for f in original["fields"]]
    keys = [(f["role"], f["std"]) for f in fields if f["role"] in ("pay","ded")]
    if len(keys) == len(set(keys)):
        return {**original, "fields": fields}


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
    mode = cfg.mode if cfg.mode in ("react", "decisions", "cascade", "masked") else "react"
    summary["mode"] = mode
    parts, run = [], None
    if mode == "masked":
        from .masked import run as run_masked
        run = run_masked(path, year, tr.get("responses"), cfg)
        parts.append(("masked", run))
    if mode in ("decisions", "cascade"):
        from .decide import run_decisions
        run = run_decisions(path, year, transport=tr.get("decisions"), cfg=cfg)
        parts.append(("decisions", run))
    checking = _review_enabled(cfg) and _needs_labels(run)
    if mode == "cascade" and cfg.titles_only:
        if (not _ok(run.final_eval) and 0 < run.turns < cfg.max_turns and not run.retry_after
                and run.tokens_in + run.tokens_out < cfg.max_tokens):
            from .titles import retry_titles
            run = retry_titles(path, year, cfg, tr.get("responses"))
            parts.append(("titles", run))
    elif mode == "react" or (mode == "cascade" and (checking or not _good(run.final_eval))):
        from .agent import run_agent
        run = run_agent(path, year, transport=tr.get("responses"), cfg=cfg)
        parts.append(("react", run))
    agg = dict(turns=0, tool_calls=0, tokens_in=0, tokens_out=0, tokens_reasoning=0,
               cached_in=0, cache_write_in=0, images=0, tries=0)
    for _, r in parts:
        s = r.summary()
        for k in agg:
            agg[k] += s.get(k) or 0
    from .agent import rank
    # 마지막에 명시적으로 직원 표가 없다고 제출하면 앞선 미완성 후보도 채택하지 않는다.
    opt_out = parts[-1][0] == "react" and run.stop == "제출" and run.final_spec is None
    best = parts[-1] if opt_out else max(parts, key=lambda x: rank(x[1].final_eval))
    if checking:
        # 추가 확인만 요청한 경우, 대조 실패나 응답 장애가 이미 읽은 직원을 지우지 않게 한다.
        best = parts[0]
        prior, other = parts[0][1], parts[1][1]
        summary["label_review"] = "원래 배치 유지"
        if _ok(other.final_eval) and not other.recovered:
            completed = _complete_labels(prior.final_spec, other.final_spec)
            if completed:
                ev = L.evaluate(completed, V.views(path), year)
                if _ok(ev) and ev["n"] == prior.final_eval["n"]:
                    other.final_spec, other.final_eval = completed, ev
                    best = parts[1]
                    summary["label_review"] = "같은 원본 열의 빈 항목명 보완"
    run = best[1]
    last = run.summary()
    summary.update(source="모델", **agg, stop=" → ".join(f"{n}: {r.stop}" for n, r in parts), reason=last.get("reason", ""),
                   seconds=round(sum(r.seconds for _, r in parts), 1), solved_by=best[0],
                   steps=[{"by": n, **{k: v for k, v in r.summary().items() if k != "file"}} for n, r in parts])
    if len(parts) > 1:      # 기록에는 두 단계 모두 남긴다
        run.trace = [{"by": n, **t} for n, r in parts for t in r.trace]
        run.tries = [{"by": n, **t} for n, r in parts for t in r.tries]
    if not (run.final_eval or {}).get("n") and (delay := max(r.retry_after for _, r in parts)):
        summary["retry_after"] = delay
    return run, run.final_spec, run.final_eval


def assist(path: str, res, year: int = 2026, transport=None, cfg=None, log_dir=None):
    cfg = cfg or config.load()
    why = trigger(res)
    if why is None:                  # 규칙 엔진이 문제없이 읽은 파일은 손대지 않는다
        return None
    if cfg.provider != "openai":
        if cfg.provider in config.GATEWAY_MODELS:
            from .titles import assist_titles
            return assist_titles(path, res, year, cfg, why)
        return None
    views = V.views(path)
    if not views:
        return None
    if cfg.mode in ("decisions", "cascade", "react"):
        from . import titles
        if why == "다단 제목" or titles.multiline(views):
            # 검증된 다단표는 실패해도 원본으로 전환하지 않는다. ReAct에는 추상 배치 한 블록만 준다.
            if cfg.mode == "react":
                cfg = replace(cfg, mode="masked", trust=False)
            else:
                cfg = replace(cfg, trust=False, titles_only=True)
    fp = fingerprint(path)
    if cfg.mode == "masked":
        fp += "-masked-v1"
    if cfg.titles_only:
        fp += "-multi-titles"
    if _review_enabled(cfg):
        fp += "-label-review"
    t0 = time.time()
    summary = {"file": os.path.basename(path), "fingerprint": fp, "model": cfg.model, "trigger": why,
               "rule_n": len(res.records), "at": time.strftime("%Y-%m-%d %H:%M:%S")}
    spec, ev, run = None, None, None
    interrupted = False
    cached = _cache_get(fp) if cfg.cache else None
    if cached:
        spec = _remap_views(cached, views)
        ev = L.evaluate(spec, views, year)
        summary.update(source="캐시", turns=0, tool_calls=0, tokens_in=0, tokens_out=0)
        if not _ok(ev):
            spec, ev = None, None    # 캐시가 안 맞으면 새로 시도
    if spec is None:
        key = _file_key(path, cfg, year)
        cooldown = key[1:]  # 같은 파일을 이름만 바꿔 올린 경우에도 중복 호출 방지
        if cfg.cache and not cfg.replay and _COOLING:
            import math
            now = time.monotonic()
            for previous, until in list(_COOLING.items()):
                if until <= now:
                    _COOLING.pop(previous, None)
            wait = math.ceil(_COOLING.get(cooldown, now) - now)
            if wait > 0:
                summary.update(source="재시도 대기", turns=0, tool_calls=0, tokens_in=0, tokens_out=0,
                               retry_after=wait, added=0, adopted=False)
                res.llm = summary
                res.skipped.append("AI 서비스 일시 지연으로 같은 파일의 자동 재요청을 잠시 멈췄어요.")
                return summary
        if cfg.cache and key in _TRIED:
            spec, ev, interrupted = _TRIED[key]
            summary.update(source="앞선 시도", turns=0, tool_calls=0, tokens_in=0, tokens_out=0, stop="앞서 시도한 결과")
        elif cfg.cache_only:
            res.skipped.append("LLM 보조: 설정이 바뀌어 이전 파일의 외부 재요청을 생략했어요.")
            return None
        else:
            stop = _blocked(cfg)
            if stop:
                res.skipped.append(f"LLM 보조: {stop}")
                return None
            run, spec, ev = _solve(path, year, transport, cfg, summary)
            if cfg.cache and not cfg.replay and summary.get("retry_after"):
                _COOLING[cooldown] = time.monotonic() + summary["retry_after"]
            interrupted = run.recovered
            if cfg.cache and (interrupted or (not _ok(ev) and "호출 실패" not in summary.get("stop", ""))):
                _TRIED[key] = (spec, ev, interrupted)
    summary["seconds_total"] = round(time.time() - t0, 1)
    added = 0
    if spec and ev and ev.get("ok") and ev.get("n"):
        ap = L.apply(spec, views, year)
        summary["unclassified"] = sum(f["role"] in ("pay", "ded") and not f.get("std")
                                      for f in spec["fields"])
        if res.records and not _better(res.records, ev, ap.records):
            res.skipped.append("LLM 보조: 배치표 결과가 규칙 엔진보다 낫지 않아 규칙 결과 유지")
            summary["adopted"] = False
        else:
            for rec in ap.records:
                if not cfg.trust or interrupted:
                    rec.questions.append(TRUST_Q)
            if interrupted:
                summary["recovered"] = True
                res.skipped.append("LLM 보조: 최종 제출 전에 중단되어 이전 검산 후보를 표시합니다. 원본과 대조해 주세요.")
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
            if cfg.cache and summary["source"] == "모델" and _ok(ev) and not interrupted:
                try:
                    _cache_put(fp, spec)
                except (OSError, ValueError, RecursionError):
                    res.skipped.append("LLM 보조: 배치표 캐시를 저장하지 못했습니다. 이번 검토 결과는 유지합니다.")
    else:
        res.skipped.append(f"LLM 보조: 배치표를 찾지 못함 ({summary.get('stop', '')})")
    summary.update(added=added, n=(ev or {}).get("n", 0), sums_ok=(ev or {}).get("sums_ok", 0),
                   confirmed_in_eval=(ev or {}).get("confirmed", 0), score=(ev or {}).get("score", 0))
    res.llm = summary
    try:
        _log(summary, spec, ev, run, log_dir or LOG_DIR)
    except (OSError, ValueError, RecursionError):
        res.skipped.append("LLM 보조: 실행 기록을 모두 저장하지 못했습니다. 저장 폴더와 남은 용량을 확인해 주세요.")
    return summary


def _log(summary, spec, ev, run, log_dir):
    os.makedirs(log_dir, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    base = re.sub(r"[^\w가-힣.-]", "_", summary["file"])[:60]
    full = {"summary": summary, "spec": spec, "eval": ev,
            "tries": run.tries if run else [], "trace": run.trace if run else []}
    name = f"{stamp}_{uuid.uuid4().hex[:10]}_{base}.json"
    _write_json(Path(log_dir) / name, {**full, "summary": {**summary, "log": name}})
    summary["log"] = name
    with open(os.path.join(log_dir, "runs.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({**summary, "log": name}, ensure_ascii=False) + "\n")
