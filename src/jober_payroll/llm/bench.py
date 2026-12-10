"""LLM 보조 측정: 같은 파일을 끔/켬으로 돌려 비교하고 매 시도를 장부에 남긴다 (docs/22).

사용: python -m jober_payroll.llm.bench 파일... [--label 메모] [--no-cache]
- 끔: 기존 규칙 엔진만 (pipeline.process_file + finish)
- 켬: JOBER_LLM=1 (0명 파일에만 배치표 시도)
남는 것: loop/llm/bench.jsonl (1줄 = 1파일 1시도), loop/llm/RUNS.md (사람이 보는 표), loop/llm/runs/ (시도 전체 기록)
"""
from __future__ import annotations

import json
import os
import sys
import time

from . import config

BENCH = os.path.join(config.ROOT, "loop", "llm", "bench.jsonl")
LEDGER = os.path.join(config.ROOT, "loop", "llm", "RUNS.md")


def _stats(results):
    from ..schema import Status
    recs = [r for res in results for r in res.records]
    sums_ok = sum(1 for r in recs if r.checks and not any(c.ok is False for c in r.checks))
    return {"n": len(recs), "확정": sum(r.status == Status.CONFIRMED for r in recs),
            "보류": sum(r.status == Status.REVIEW for r in recs), "검산통과": sums_ok}


def run_once(path, on: bool):
    from ..pipeline import finish, process_file
    old = os.environ.get("JOBER_LLM")
    os.environ["JOBER_LLM"] = "1" if on else "0"
    try:
        t = time.time()
        res = process_file(path)
        finish([res])
        return res, _stats([res]), round(time.time() - t, 1)
    finally:
        if old is None:
            os.environ.pop("JOBER_LLM", None)
        else:
            os.environ["JOBER_LLM"] = old


def bench(paths, label=""):
    os.makedirs(os.path.dirname(BENCH), exist_ok=True)
    rows = []
    for p in paths:
        _, off, t_off = run_once(p, False)
        res, on, t_on = run_once(p, True)
        llm = res.llm or {}
        row = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "label": label, "file": os.path.basename(p),
               "off": off, "on": on, "sec_off": t_off, "sec_on": t_on,
               "llm": {k: llm.get(k) for k in ("source", "mode", "solved_by", "model", "turns", "tool_calls", "tokens_in", "tokens_out",
                                               "tokens_reasoning", "images", "tries", "stop", "score", "added")},
               "log": (llm.get("log") if llm else None)}
        rows.append(row)
        with open(BENCH, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        _ledger(row)
        print(json.dumps(row, ensure_ascii=False))
    return rows


def _ledger(row):
    new = not os.path.isfile(LEDGER)
    with open(LEDGER, "a", encoding="utf-8") as f:
        if new:
            f.write("# LLM 보조 시도 장부 (자동 기록 — llm/bench.py)\n\n"
                    "끔 = 기존 규칙 엔진만, 켬 = JOBER_LLM=1. n/확정/보류/검산통과는 직원 수. 토큰은 입력/출력(추론).\n\n"
                    "| 시각 | 메모 | 파일 | 끔 n·확정·보류 | 켬 n·확정·보류·검산통과 | 출처 | 호출·도구·이미지 | 토큰 | 초 | 멈춘 이유 |\n"
                    "|---|---|---|---|---|---|---|---|---|---|\n")
        o, n, l = row["off"], row["on"], row["llm"]
        tok = f"{l.get('tokens_in') or 0:,}/{l.get('tokens_out') or 0:,}({l.get('tokens_reasoning') or 0:,})"
        f.write(f"| {row['at']} | {row['label']} | {row['file']} | {o['n']}·{o['확정']}·{o['보류']} | "
                f"{n['n']}·{n['확정']}·{n['보류']}·{n['검산통과']} | {l.get('source') or '-'} | "
                f"{l.get('turns') or 0}·{l.get('tool_calls') or 0}·{l.get('images') or 0} | {tok} | {row['sec_on']} | "
                f"{(l.get('stop') or '-')[:40]} |\n")


if __name__ == "__main__":
    args = sys.argv[1:]
    label = ""
    if "--label" in args:
        i = args.index("--label"); label = args[i + 1]; del args[i:i + 2]
    if "--no-cache" in args:
        args.remove("--no-cache"); os.environ["JOBER_LLM_CACHE"] = "0"
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    bench(args, label)
