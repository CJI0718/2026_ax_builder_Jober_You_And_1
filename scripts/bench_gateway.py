"""OpenGateway 전용 합성 급여표 실험. 실제 앱 설정·경로·OpenAI 키를 쓰지 않는다."""
from __future__ import annotations

import argparse
from decimal import Decimal, ROUND_CEILING
import json
import math
from pathlib import Path
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import bench_live as B
from jober_payroll.llm.usage import Usage

OUT = B.OUT.parent / "gateway"
HOST = "https://apis.opengateway.ai/v1/"
DECISIONS = {"decider": "sionic-ai/decider-4b", "jev": "sionic-ai/jev-omni"}
RESPONSES = {"eco": "deepseek/deepseek-v4.1-flash-eco", "fast": "deepseek/deepseek-v4.1-flash-ultrafast",
             "mimo": "xiaomi/mimo-v2.6-flash-ultrafast", "ergo": "amazon/ergo-1.0-ultrafast"}
NANO = 10**9


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def exchange(endpoint, key=None, body=None):
    if endpoint not in ("models", "credits", "decisions", "responses"):
        raise ValueError("미지원 경로")
    if (endpoint in ("decisions", "responses")) != (body is not None):
        raise ValueError("전송 방식 불일치")
    if endpoint != "models" and not key:
        raise ValueError("전용 키 필요")
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if key and endpoint != "models":
        headers["Authorization"] = "Bearer " + key
    data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode() if body is not None else None
    req = urllib.request.Request(HOST+endpoint, data=data, headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=105) as res:
            return json.load(res)
    except urllib.error.HTTPError as e:
        e.close()
        raise RuntimeError(f"Gateway HTTP {e.code}") from None
    except Exception as e:
        raise RuntimeError(f"Gateway {type(e).__name__}") from None


def decimal(value):
    price = Decimal(str(value))
    if not price.is_finite() or price < 0:
        raise ValueError("금액 확인 필요")
    return price


def nano(value):
    return int((decimal(value)*NANO).to_integral_value(rounding=ROUND_CEILING))


def credits(folder, key, stage):
    result = exchange("credits", key)
    balance = decimal(result["balance"])
    B.append_line(folder/"balance.jsonl", stage=stage, balance=str(balance),
                  specific=bool(result.get("model_credits")))
    print(f"Gateway {stage} USD {balance} (모델별 잔액 존재 {bool(result.get('model_credits'))})", flush=True)
    return balance


def candidate(catalog, model, ep):
    """공개 목록의 global 표기는 합성 시험만 허용한다. 정책·계약 검토를 대신하지 않는다."""
    if model not in {"decisions": DECISIONS.values(), "responses": RESPONSES.values()}[ep]:
        raise ValueError("검토하지 않은 모델")
    matches = [m for m in catalog if m["id"] == model]
    if len(matches) != 1 or matches[0].get("status") != "active":
        raise ValueError("활성 모델 확인 필요")
    m = matches[0]
    if (ep not in m["endpoints"] or "text" not in m["modalities"]["input"]
            or not m["providers"] or not all(p.get("id") == "sionic-ai"
            and p.get("region") in ("global", "kr", "ap-seoul-1") for p in m["providers"])):
        raise ValueError("단일 제공자·지역·경로 확인 필요")
    p = m["pricing"]
    for kind in ("prompt", "completion"):
        if decimal(p[kind]) > decimal(p["list"][kind]):
            raise ValueError("정가 상한 초과")
    if decimal(p["prompt"]) <= 0 or (ep == "responses" and decimal(p["completion"]) <= 0):
        raise ValueError("단가 확인 필요")
    return m


def choices(body):
    if not 1 <= len(body["questions"]) <= 64:
        raise ValueError("객관식 질문 수 초과")
    qs = {}
    for q in body["questions"]:
        opts = {x["value"]: x.get("description") for x in q["choices"]}
        if (q["type"] != "choice" or not q["name"] or q["name"] in qs
                or len(opts) < 2 or len(opts) != len(q["choices"])):
            raise ValueError("중복 질문 또는 선택지 확인 필요")
        qs[q["name"]] = dict(type="choice", instructions=q["instructions"], criteria=opts)
    return {"model": body["model"], "state": body["input"], "questions": qs}


def answers(response, request):
    result = []
    raw = response["answers"]
    if not isinstance(raw, dict) or raw.keys() != request["questions"].keys():
        raise ValueError("답변과 질문 불일치")
    for name, q in request["questions"].items():
        a = raw[name]
        probs = a["probabilities"]
        if (a["type"] != "choice" or a["choice"] not in q["criteria"] or not isinstance(probs, dict)
                or probs.keys() != q["criteria"].keys() or any(type(p) not in (int, float) or not 0 <= p <= 1
                for p in probs.values()) or not math.isclose(sum(probs.values()), 1, abs_tol=0.01)
                or probs[a["choice"]] != max(probs.values())):
            raise ValueError("객관식 응답 검증 실패")
        result.append(dict(name=name, type="choice", choice=a["choice"], confidence=a.get("confidence"),
                           probabilities=[dict(value=k, probability=v) for k, v in probs.items()]))
    return {**response, "answers": result}


def read_key(path):
    s = path.read_text(encoding="utf-8-sig").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{20,}", s):
        raise ValueError("전용 키 파일 형식 확인 필요")
    return s


def route(resp):
    seq = resp.get("debug", {}).get("routing") or []
    if (not seq or seq[-1].get("status") != "succeeded" or any(
            r.get("provider") != "sionic-ai" or r.get("region") not in ("global", "kr", "ap-seoul-1")
            for r in seq)):
        raise ValueError("예상한 공급 경로인지 확인 필요")
    return seq[-1]["region"]


def charge(usage, pricing, actual):
    if actual is not None:
        return nano(actual), "usage.cost"
    # 일부 Decisions 응답은 토큰만 제공. 소수점 9자리에서 보수적으로 올림.
    return nano((usage.tokens_in-usage.cached)*decimal(pricing["prompt"])
                + usage.cached*decimal(pricing.get("input_cache_read", pricing["prompt"]))
                + usage.tokens_out*decimal(pricing["completion"])), "catalog"


class Trial:
    def __init__(self, key, cap, limit, d, r, folder=OUT):
        self.key, self.cap, self.limit = key, cap, limit
        self.folder, self.log = folder, folder/"requests.jsonl"
        self.stopped = False
        self.ids = {"decisions": DECISIONS[d], "responses": RESPONSES[r]}

    def call(self, body, ep, group):
        if self.stopped or (self.folder/"STOP").exists():
            raise RuntimeError("중단 요청")
        model = self.ids[ep]
        if body["model"] != model or "extra" in body:
            raise ValueError("다른 모델·추가 경로 금지")
        m = candidate(exchange("models")["data"], model, ep)
        body = {**body, "extra": {"debug": ["routing"]}}
        price = m["pricing"]["list"]
        encoded = json.dumps(body, ensure_ascii=False).encode()
        est_in = len(encoded)*2 + 4096
        est_out = body["max_output_tokens"] if ep == "responses" else 0
        if not 0 <= est_out <= 3500 or (ep == "responses" and not est_out):
            raise ValueError("출력 상한 확인 필요")
        reserve = nano(decimal(price["prompt"])*est_in + decimal(price["completion"])*est_out)
        if not B.available(self.folder, self.cap, self.limit, reserve) or (self.folder/"STOP").exists():
            self.stopped = True
            raise RuntimeError("예산·건수 상한 또는 미완료 요청")
        common = dict(request=uuid4().hex, group=group, endpoint=ep, model=model)
        B.append_line(self.log, event="start", reserve=reserve, **common,
                      digest=B.hashlib.sha256(encoded).hexdigest())
        t = time.monotonic()
        try:
            resp = exchange(ep, self.key, body)
            u = Usage.parse(resp.get("usage"), ep)
            amount, source = charge(u, m["pricing"], resp["usage"].get("cost"))
        except Exception as e:
            self.stopped = True
            status = str(e) if re.fullmatch(r"Gateway HTTP \d{3}", str(e)) else type(e).__name__
            B.append_line(self.log, **common, event="error", error=status)
            print(f"{ep} {status} — 잔액 확인 전 추가 요청 중단", flush=True)
            raise
        try:
            region = route(resp)
            if resp.get("model") != model or amount > reserve:
                raise ValueError("반환 모델 또는 단가 확인 필요")
        except (ValueError, TypeError, AttributeError):
            self.stopped = True
            region = "check"
        B.append_line(self.log, **common, event="done", **B.asdict(u), nano=amount, source=source,
                      region=region, provider="sionic-ai" if region != "check" else "check",
                      seconds=round(time.monotonic()-t, 3))
        print(f"{ep} {model} {region} {u.tokens_in}+{u.tokens_out} USD {amount/NANO:.9f} {source}", flush=True)
        if self.stopped:
            raise ValueError("경로·응답·금액 확인 필요")
        return resp

    def backend(self, cfg, group):
        cfg.decision_model = self.ids["decisions"]
        cfg.model = self.ids["responses"]
        history = []
        instructions = ""

        def decide(body):
            qs = body["questions"]
            if not qs or len(qs) > 390 or len({q["name"] for q in qs}) != len(qs):
                raise ValueError("질문 수 또는 중복 확인 필요")
            # 64문항 제한보다 먼저 긴 급여 항목 사전의 문맥 한도에 걸릴 수 있다.
            combined = []
            usage = dict(input_tokens=0, output_tokens=0)
            for first in range(0, len(qs), 16):
                request = choices({**body, "questions": qs[first:first+16]})
                res = answers(self.call(request, "decisions", group), request)
                combined.extend(res["answers"])
                for k in usage:
                    usage[k] += res["usage"].get(k, 0)
            return {"model": cfg.decision_model, "answers": combined, "usage": usage}

        def react(body):
            # 저장된 이전 응답 ID에 의존하지 않는다. 동일 실험 내 로컬 도구 이력만 붙인다.
            nonlocal instructions
            if not history:
                instructions = body["instructions"]
            history.extend(body["input"])
            req = dict(model=cfg.model, input=list(history), instructions=instructions,
                       tools=body["tools"], store=False, max_output_tokens=body["max_output_tokens"])
            resp = self.call(req, "responses", group)
            for item in resp.get("output", []):
                if item.get("type") == "function_call":
                    history.append({k: item[k] for k in ("type", "name", "arguments", "call_id")})
            return resp
        return {"decisions": decide, "responses": react}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--key-file", type=Path, required=True)
    p.add_argument("--live", action="store_true")
    p.add_argument("--usd", type=Decimal, required=True)
    p.add_argument("--requests", type=int, default=60)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--index", type=int, choices=range(len(B.W.STYLES)), default=0)
    p.add_argument("--kinds", nargs="+", choices=B.TYPES, default=["sentence"])
    p.add_argument("--modes", nargs="+", choices=["decisions", "cascade", "react", "titles", "title_choices"],
                   required=True)
    p.add_argument("--decision", choices=DECISIONS, default="decider")
    p.add_argument("--response", choices=RESPONSES, default="eco")
    p.add_argument("--turns", type=int, choices=range(1, 13), default=7)
    p.add_argument("--label", default="pilot")
    args = p.parse_args()
    if not args.live or not args.usd.is_finite() or not 0 < args.usd <= 2:
        p.error("--live 및 누적 한도 --usd (0 초과 2 이하) 필요")
    key = read_key(args.key_file)
    OUT.mkdir(parents=True, exist_ok=True)
    meter = Trial(key, int(args.usd*NANO), args.requests, args.decision, args.response)
    with B.exclusive(OUT), tempfile.TemporaryDirectory(prefix="gateway-dummy-") as tmp:
        before = credits(OUT, key, "before")
        if before < args.usd-B.totals(OUT)["nano"]/Decimal(NANO):
            raise SystemExit("잔액 부족")
        try:
            for kind in args.kinds:
                path, data = B.make_case(Path(tmp), args.seed, kind, args.index)
                for mode in args.modes:
                    if meter.stopped or (OUT/"STOP").exists():
                        raise SystemExit("비용 또는 중단 조건 확인")
                    group = f"{args.label}.{args.decision}.{args.response}.{args.seed}.{args.index}.{kind}.{mode}.{uuid4().hex[:10]}"
                    probe = None
                    if mode in ("titles", "title_choices"):
                        from scripts.title_probe import solve
                        probe = solve
                    result = B.run_case(OUT, meter, path, data, mode, group, args.turns,
                                        backend=meter.backend, probe=probe)
                    B.append_line(OUT/"results.jsonl", group=group, seed=args.seed, kind=kind, index=args.index,
                                  label=args.label, stopped=meter.stopped, models=meter.ids, **result)
                    print(kind, result, flush=True)
                    if meter.stopped:
                        raise SystemExit("응답과 잔액, 중단 조건 확인")
        finally:
            after = credits(OUT, key, "after")
            print("잔액 변동 USD", before-after, B.totals(OUT))


if __name__ == "__main__":
    main()
