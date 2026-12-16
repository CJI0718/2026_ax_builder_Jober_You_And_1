"""야간 실험의 채점 결과와 요청 원장을 결합한다. 파일명·직원·요청 본문은 집계에 넣지 않는다."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from decimal import Decimal
import json
from pathlib import Path
from statistics import median


def rows(path):
    if path.is_file():
        with path.open(encoding="utf-8-sig") as fp:
            for line in fp:
                if line.strip():
                    yield json.loads(line)


def money(nano):
    return f"{Decimal(nano) / 10**9:.9f}"


def usage(events):
    opened = {e["request"]: e["reserve"] for e in events if e["event"] == "start"}
    closed = [e for e in events if e["event"] == "done"]
    failures = [e for e in events if e["event"] == "error"]
    ids = [e["request"] for e in closed + failures]
    if len(set(ids)) != len(ids) or not set(ids) <= opened.keys():
        raise ValueError("요청·결과 원장 불일치")
    pending = opened.keys() - {e["request"] for e in closed}
    charged = sum(e["nano"] for e in closed)
    reserved = sum(opened[i] for i in pending)
    return dict(requests=len(opened), completed=len(closed), errors=len(failures), unsettled=len(pending),
                usd=money(charged), reserved_usd=money(reserved), upper_usd=money(charged + reserved),
                models=dict(Counter(e["model"] for e in closed)), sources=dict(Counter(e.get("source", "rate") for e in closed)),
                endpoints=dict(Counter(e["endpoint"] for e in closed)), regions=dict(Counter(
                    e["region"] for e in closed if "region" in e)),
                **{k: sum(e.get(k, 0) for e in closed) for k in ("tokens_in", "cached", "written", "tokens_out")})


def score(items):
    return dict(files=len(items), **{k: sum(r.get(k, 0) for r in items) for k in (
        "all_exact", "target", "read", "exact", "confirmed", "wrong_confirmed", "unsafe", "errors")})


def live(folder):
    events = list(rows(folder / "requests.jsonl"))
    groups, trials = defaultdict(list), defaultdict(list)
    seen = set()
    by_model = defaultdict(list)
    for e in events:
        groups[e["group"]].append(e)
        by_model[e["model"]].append(e)
    for r in rows(folder / "complex.jsonl"):
        key = r["group"]
        if key in seen:
            raise ValueError("중복 집계")
        seen.add(key)
        trials[(r.get("phase", "initial"), r["model"], r["mode"])].append(r)
    results = {}
    for labels, batch in trials.items():
        meters = [e for r in batch for e in groups[r["group"]]]
        times = [r["elapsed"] for r in batch if groups[r["group"]]]
        results["/".join(labels)] = dict(
            score=score(batch), calls=usage(meters), requested_files=len(times),
            selected=dict(Counter(r["selected"] for r in batch)),
            median_seconds=round(median(times), 3) if times else None,
            failures=[r["index"] for r in batch if not r["all_exact"]])
    balance = list(rows(folder / "balance.jsonl"))
    diff = Decimal(balance[0]["balance"]) - Decimal(balance[-1]["balance"]) if balance else None
    return dict(total=usage(events), models={m: usage(e) for m, e in by_model.items()}, by_mode=results,
                balance_delta=str(diff) if diff is not None else None,
                ungrouped=usage([e for e in events if e["group"] not in seen]))


def offline(path):
    groups = defaultdict(list)
    keys = set()
    for row in rows(path):
        key = (row["seed"], row["index"], row["kind"], row["fault"])
        if key in keys:
            raise ValueError("중복된 합성 표")
        keys.add(key)
        groups[row["kind"]+"/"+row["fault"]].append(row)
    return {label: score(batch) for label, batch in groups.items()}


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--root", type=Path, required=True)
    cli.add_argument("--offline", nargs="*", type=Path, default=[])
    cli.add_argument("--out", type=Path)
    args = cli.parse_args()
    report = {p: live(args.root / p) for p in ("openai", "gateway")}
    report["offline"] = {path.stem: offline(path) for path in args.offline}
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        with args.out.open("x", encoding="utf8") as fp:
            print(text, file=fp)
    else:
        print(text)


if __name__ == "__main__":
    main()
