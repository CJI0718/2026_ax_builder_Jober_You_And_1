"""다단 합성 급여표 전용 유료 시험. 기본은 오프라인. 외부 파일과 운영 설정은 받지 않는다."""
from __future__ import annotations

from argparse import ArgumentParser
from decimal import Decimal
import os
from pathlib import Path
import random
import sys
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import bench_gateway as G, bench_live as B, bench_complex as C, title_probe
from jober_payroll.llm import assist, config, gateway, titles

OUT = B.ROOT / "outputs" / "night_1217"
CEILING = {"openai": 30, "gateway": 6}
MODELS = ("openai", "ergo", "fast")
MODES = ("rule", "titles", "decisions", "cascade", "react", "app", "masked")


class OutputTrial(G.Trial):
    """같은 제목·선택지에서 DeepSeek의 출력 한도만 바꾸는 대조군."""
    output_limit = 3200

    def call(self, body, ep, group):
        if self.ids[ep] != G.RESPONSES["fast"] or ep != "responses":
            raise ValueError("DeepSeek 제목 실험 전용")
        return super().call(dict(body, max_output_tokens=self.output_limit), ep, group)


def aliases(seed, i):
    rng = random.Random(f"headings_{seed}_{i}")
    if i % 6 < 3:
        return (titles.KO, titles.EN, titles.ALIASES)[i % 6]
    pool = (titles.FRESH_KO, titles.FRESH_EN)
    return {k: rng.choice((rng.choice(pool) if i % 6 == 5 else pool[i % 6 - 3])[k])
            for k in titles.KO}


def run(folder, meter, sample, mode, group):
    path = str(sample.path)
    res = B.W.extract_file(path, join_attendance=False)
    B.patterns.recover(path, res)
    why = assist.trigger(res)
    info = {}
    if mode == "masked" and why:
        from jober_payroll.llm import layout, masked, views
        cfg = config.Config(mode="react", cache=False, trust=False, max_output_tokens=2400, max_tokens=40000)
        call = meter.bind(config.transport(cfg), "responses", group)
        attempt = masked.run(path, 2026, call, cfg)
        info = dict(solved_by="masked", turns=attempt.turns, stop=attempt.stop, adopted=False)
        if attempt.final_spec:
            parsed = layout.apply(attempt.final_spec, views.views(path))
            if not res.records or assist._better(res.records, attempt.final_eval, parsed.records):
                res.records[:] = parsed.records
                for rec in res.records:
                    rec.questions.append(assist.TRUST_Q)
                info.update(adopted=True)
    elif mode == "app" and why:
        # 앱의 분류·검산·채택을 모두 실행한다. 외부 전송 지점만 동일한 예산 장부에 연결한다.
        model = meter.ids["responses"]
        provider = next(key for key, name in config.GATEWAY_MODELS.items() if name == model)
        def classify(key, labels):
            if key != provider:
                raise ValueError("선택 모델 불일치")
            response = meter.call(titles.request(model, labels), "responses", group)
            if response.get("status") != "completed":
                raise ValueError("출력 미완료")
            return titles.decode(response), response["usage"]

        cfg = config.Config(provider=provider, cache=False)
        with patch.object(gateway, "classify", classify):
            info = assist.assist(path, res, cfg=cfg) or {}
        info.update(solved_by=provider, stop=info.get("notice", "원본 검토 대기"))
    elif mode == "titles" and why:
        info = title_probe.solve(sample.path, res, mode, meter, group)
    elif mode != "rule" and why:
        cfg = config.Config(mode=mode, cache=False, trust=False, max_images=0, max_turns=7,
                            max_output_tokens=3500, max_tokens=105000)
        transport = {ep: meter.bind(config.transport(cfg, ep), ep, group) for ep in ("decisions", "responses")}
        info = assist.assist(path, res, cfg=cfg, transport=transport, log_dir=str(folder / "layouts")) or {}
    B.verify_all(res.records)
    return dict(C.inspect(res, sample), selected=info.get("solved_by", "rule"), reason=info.get("stop", ""),
                turns=info.get("turns", 0), trigger=why, adopted=info.get("adopted"), layout=info.get("log"))


def main():
    cli = ArgumentParser()
    cli.add_argument("--model", choices=MODELS, required=True)
    cli.add_argument("--modes", choices=MODES, nargs="+", default=["rule"])
    cli.add_argument("--seed", type=int, required=True)
    cli.add_argument("--phase", choices=("initial", "revision", "blind", "output", "final", "appcheck"),
                     default="revision")
    cli.add_argument("--start", type=int, default=0)
    cli.add_argument("--count", type=int, default=1)
    cli.add_argument("--live", action="store_true")
    cli.add_argument("--cap-usd", type=Decimal, default=Decimal(0))
    args = cli.parse_args()
    os.environ.update(JOBER_AI_HEADERS="0", JOBER_LLM="0")
    provider = "openai" if args.model == "openai" else "gateway"
    if args.phase == "output" and (args.model != "fast" or args.modes != ["titles"]):
        cli.error("출력 대조군은 fast titles만 허용")
    if set(args.modes) - {"rule"}:
        if not args.live or not 0 < args.cap_usd <= CEILING[provider]:
            cli.error("유료 실험은 --live와 공급자별 누적 상한 필요")
        if provider == "gateway" and not set(args.modes) <= {"app", "titles", "rule"}:
            cli.error("Gateway의 원본 전송 모드는 지원하지 않음")
        if provider == "openai" and "app" in args.modes:
            cli.error("OpenAI 앱 경로는 cascade를 지정")
    folder = OUT / provider
    folder.mkdir(parents=True, exist_ok=True)
    results = folder / "complex.jsonl"
    with B.exclusive(folder), TemporaryDirectory() as temp:
        cap = int(args.cap_usd * G.NANO)
        if provider == "gateway" and args.live:
            key = gateway.api_key()
            balance = G.credits(folder, key, "before")
            cap = min(cap, B.totals(folder)["nano"] + int(max(0, balance - Decimal("0.05")) * G.NANO))
            trial = OutputTrial if args.phase in {"output", "blind"} and args.model == "fast" else G.Trial
            meter = trial(key, cap, 1000, "decider", args.model, folder)
            if isinstance(meter, OutputTrial) and args.phase == "blind":
                meter.output_limit = 1800
        else:
            meter = B.Meter(folder, cap, 1000)
        done = {x["group"] for x in B.read_rows(results)}
        try:
            for i in range(args.start, args.start+args.count):
                sample = C.generate(temp, args.seed, i, "pages", labels=aliases(args.seed, i))
                for mode in args.modes:
                    if (OUT/"STOP").exists() or (folder/"STOP").exists() or meter.stopped:
                        return
                    group = f"{args.model}-{mode}-{args.seed}-{i}"
                    if args.phase != "initial":
                        group = f"{args.phase}-{group}"
                    if group in done:
                        continue
                    start = time.monotonic()
                    row = run(folder, meter, sample, mode, group)
                    B.append_line(results, group=group, phase=args.phase, seed=args.seed, index=i, mode=mode, model=args.model,
                                  elapsed=round(time.monotonic()-start, 3), **row)
                    done.add(group)
                    print(group, row["exact"], "/", row["target"], row["selected"], row["reason"], flush=True)
                sample.path.unlink()
        finally:
            if provider == "gateway" and args.live:
                G.credits(folder, key, "after")
            print(B.totals(folder), flush=True)


if __name__ == "__main__":
    main()
