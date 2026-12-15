"""합성 파일만 새로 만들어 판독한다. --live 및 명시적 누적 예산 없이는 외부 요청이 없다."""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import random
import sys
import tempfile
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from openpyxl import load_workbook
from jober_payroll import workbook_trials as W
from jober_payroll import patterns
from jober_payroll.llm import assist, config
from jober_payroll.llm.usage import Usage, RATES
from jober_payroll.schema import Status
from jober_payroll.verify import verify_all

OUT = ROOT / "outputs" / "overnight_1215" / "live"
FRESH = ("fresh_ko", "fresh_en", "fresh_mix")
TYPES = ("sentence", "english", "coded", "prior", "korean", "parallel", "partial", "mixed", *FRESH)
ALIASES = {"기본급": "계약 월보수", "식대": "중식 보조비", "지급총액": "세전 합산분",
           "공제총액": "원천 차감분 합계", "소득세": "국세(급여)", "지방소득세": "지방 원천분",
           "실지급액": "본인계좌 이체분"}
EN = {"기본급": "Contract Pay", "식대": "Lunch support", "지급총액": "All earnings",
      "공제총액": "Withholdings combined", "소득세": "Korean payroll tax", "지방소득세": "City tax withheld",
      "실지급액": "Take home transfer"}
KO = {"기본급": "본봉 지급분", "식대": "중식 지원분", "지급총액": "세전 총보수",
      "공제총액": "원천 차감 총액", "소득세": "근로 원천세(국세)", "지방소득세": "근로 원천세(지방세)",
      "실지급액": "차감 후 계좌 입금분"}
# 첫 비교에 쓰지 않은 표현. 제목별 언어와 어순을 섞되 한 파일의 원본 열 및 정답은 고정한다.
FRESH_KO = {
    "기본급": ("약정 기본 월급", "매월 정해진 본급", "월 기본 보수액"),
    "식대": ("점심 식비 지원금", "급식 보조 수당", "중식비 지급액"),
    "지급총액": ("공제 전 보수 총계", "받을 금액 합계(세전)", "수당 포함 총 지급분"),
    "공제총액": ("떼는 금액 합계", "전체 차감액", "원천 공제액 계"),
    "소득세": ("국세 원천징수분", "근로 소득 원천징수(국세)", "급여분 소득세액"),
    "지방소득세": ("지방세 특별징수분", "급여분 지방 소득세액", "근로 소득 원천징수(지방)"),
    "실지급액": ("차감 뒤 받는 돈", "급여통장 송금액", "공제 후 입금 합계"),
}
FRESH_EN = {
    "기본급": ("Monthly base compensation", "Fixed base wage", "Regular basic salary"),
    "식대": ("Lunch stipend", "Monthly meal subsidy", "Allowance for meals"),
    "지급총액": ("Total before deductions", "Gross remuneration", "Earnings before withholding"),
    "공제총액": ("Sum of all deductions", "Total withheld", "Combined deductions"),
    "소득세": ("National wage income tax", "Income tax withheld (national)", "National tax on earnings"),
    "지방소득세": ("Local income levy", "Income tax withheld (local)", "Municipal income tax"),
    "실지급액": ("Net deposited", "Pay after deductions", "Take-home amount"),
}


def make_case(folder, seed, kind, index):
    rng = random.Random(f"v1/{seed}/{kind}/{index}")
    data = W.case(rng, index)
    path, _ = W.workbook(folder, data, index, coded=False)
    wb = load_workbook(path)
    ws = wb.active
    keys = list(ALIASES)
    rng.shuffle(keys)
    mapping = {k: f"F{n:02d}" for k, n in zip(keys, rng.sample(range(11, 91), len(keys)))}
    if kind == "english":
        mapping = EN
    elif kind == "korean":
        mapping = ALIASES
    elif kind == "parallel":
        mapping = KO
    elif kind == "mixed":
        mapping = {k: (EN if i % 2 else KO)[k] for i, k in enumerate(keys)}
    elif kind in FRESH:
        mapping = {}
        for i, k in enumerate(keys):
            english = kind == "fresh_en" or (kind == "fresh_mix" and i % 2)
            mapping[k] = rng.choice((FRESH_EN if english else FRESH_KO)[k])
    for k, label in mapping.items():
        ws.cell(data.first-1, data.cols[k]).value = label
    if kind in ("sentence", "prior", "partial"):
        # 급여대장에 인쇄된 설명문. 숫자 정답이나 코드와 무관한 지시는 보내지 않는다.
        for n, k in enumerate(keys, data.first + len(data.rows) + 3):
            if kind == "partial" and k in ("식대", "기본급"):
                continue
            ws.cell(n, 1, f"항목 {mapping[k]}은 {k}을 나타냅니다.")
    if kind in ("prior", "parallel"):
        for k in keys:
            c = data.cols[k]
            ws.cell(data.first-1, c+14, mapping[k] + (" (전월)" if kind == "prior" else " (누계)"))
            for r, row in enumerate(data.rows, data.first):
                ws.cell(r, c+14, W._value(k, 2 * row[k], data.style))
    wb.save(path)
    wb.close()
    return path, data


def append_line(path, **fields):
    with path.open("a", encoding="utf8") as out:
        print(json.dumps(dict(at=datetime.now(timezone.utc).isoformat(), **fields), ensure_ascii=False,
                         allow_nan=False), file=out, flush=True)


def read_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()] if path.exists() else []


def totals(folder):
    rows = read_rows(folder/"requests.jsonl")
    opened = {r["request"] for r in rows if r["event"] == "start"}
    closed = [r for r in rows if r["event"] in ("done", "error")]
    missing = opened - {r["request"] for r in closed}
    return {"requests": len(opened), "unresolved": len(missing),
            "errors": sum(r["event"] == "error" for r in closed),
            "nano": sum(r["nano"] for r in closed if r["event"] == "done")}


def available(folder, cap, limit, reserve):
    """운영자가 별도로 대조한 일시 장애도 사전 예약액을 계속 차감한다."""
    used = totals(folder)
    if used["unresolved"] or used["requests"] >= limit:
        return False
    pending = 0
    if used["errors"]:
        rows = read_rows(folder/"requests.jsonl")
        checked = {r["request"] for r in read_rows(folder/"reviewed.jsonl")
                   if r.get("reason") in ("HTTP 503", "HTTP 502", "HTTP 429")}
        failed = {r["request"] for r in rows if r["event"] == "error"}
        if failed - checked:
            return False
        pending = sum(r["reserve"] for r in rows if r["event"] == "start" and r["request"] in failed)
    return used["nano"] + pending + reserve <= cap


@contextmanager
def exclusive(folder):
    """장부 예약을 직렬화한다. 비정상 종료 시 잔여 잠금과 장부를 사람이 확인한다."""
    lock = folder / "run.lock"
    try:
        handle = lock.open("x", encoding="ascii")
    except FileExistsError:
        raise SystemExit("다른 실험 실행 중 또는 이전 실험의 잠금과 장부 확인 필요") from None
    try:
        with handle:
            print(os.getpid(), file=handle)
        yield
    finally:
        lock.unlink()


class Meter:
    """순차 실행용. 각 요청 전에 예약하고 응답 직후 실측한다. 사용량 불명은 수동 대조 전까지 멈춘다."""
    def __init__(self, folder, cap, limit):
        self.folder = folder
        self.log = folder / "requests.jsonl"
        self.cap = cap
        self.limit = limit
        self.stopped = False

    def bind(self, call, endpoint, group):
        context = 0

        def measured(body):
            nonlocal context
            if self.stopped or (self.folder/"STOP").exists():
                raise RuntimeError("중단 요청")
            model = body["model"]
            rates = RATES[endpoint, model]
            if endpoint == "responses" and not (type(body.get("max_output_tokens")) is int
                                                 and 0 < body["max_output_tokens"] <= 3500):
                raise ValueError("출력 상한 확인 필요")
            encoded = json.dumps(body, ensure_ascii=False, sort_keys=True).encode()
            # 실제 사용량을 받기 전에는 요청 본문 바이트와 직전 문맥을 넉넉히 잡는다.
            reserve = (len(encoded)*2 + context + 4096) * max(rates[:3]) + body.get("max_output_tokens", 0)*rates[3]
            if not available(self.folder, self.cap, self.limit, reserve):
                self.stopped = True
                raise RuntimeError("예산·건수 한도 또는 미확인 요청")
            common = dict(request=uuid4().hex, group=group, endpoint=endpoint, model=model)
            append_line(self.log, **common, event="start", reserve=reserve,
                        digest=hashlib.sha256(encoded).hexdigest())
            start = time.monotonic()
            try:
                resp = call(body)
                if resp.get("model") != model:
                    raise ValueError("응답 모델의 단가 확인 필요")
                usage = Usage.parse(resp.get("usage"), endpoint)
                tier = resp.get("service_tier")
                if tier not in (None, "default", "auto", "standard"):
                    raise ValueError("별도 요금제")
                nano = usage.nanodollars(endpoint, model)
            except Exception as exc:
                self.stopped = True
                append_line(self.log, **common, event="error", error=type(exc).__name__)
                raise
            context = (usage.tokens_in + usage.tokens_out) if endpoint == "responses" else 0
            append_line(self.log, **common, event="done", **asdict(usage), nano=nano,
                        returned_model=resp.get("model"), service_tier=tier,
                        seconds=round(time.monotonic()-start, 3))
            if nano > reserve:
                self.stopped = True
            print(f"{endpoint} in={usage.tokens_in} cache={usage.cached} write={usage.written} "
                  f"out={usage.tokens_out} USD {nano / 1e9:.7f}", flush=True)
            return resp
        return measured

    @property
    def ids(self):
        return {"responses": config.Config().model}

    def call(self, body, endpoint, group):
        """제목 전용 단발 요청도 동일한 장부와 과금 제한을 거친다."""
        if endpoint != "responses" or body["model"] != self.ids[endpoint] or body.get("store") is not False:
            raise ValueError("제목 시험의 모델·저장 설정 확인 필요")
        return self.bind(config.transport(config.Config(), endpoint), endpoint, group)(body)


def run_case(folder, meter, path, data, mode, name, turns=7, *, backend=None, probe=None):
    if os.environ.get("JOBER_AI_HEADERS") == "1":
        raise RuntimeError("헤더 전송은 별도 과금 경로이므로 비활성화 필요")
    res = W.extract_file(str(path), join_attendance=False)
    patterns.recover(str(path), res)
    trigger = assist.trigger(res)
    info = {}
    if probe is not None:
        # 제목 시험은 모델별로 같은 합성 표 전체를 대조한다. 불완전한 규칙 결과를 모델 성과에 합산하지 않는다.
        res.records.clear()
        info = probe(path, res, mode, meter, name)
    elif mode != "rule" and trigger:
        review = mode == "cascade_review"
        cfg = config.Config(mode="cascade" if review else mode, review_labels=review,
                            cache=False, trust=False, max_images=0, max_turns=turns,
                            max_output_tokens=3500, max_tokens=105000)
        if backend is None:
            tr = {ep: meter.bind(config.transport(cfg, ep), ep, name) for ep in ("decisions", "responses")}
        else:
            tr = backend(cfg, name)
            if any(not callable(tr.get(ep)) for ep in ("decisions", "responses")):
                raise RuntimeError("기본 전송으로 우회할 수 없음")
        info = assist.assist(str(path), res, cfg=cfg, transport=tr, log_dir=str(folder / "layouts")) or {}
    verify_all(res.records)
    counts = Counter(r.row_source.row for r in res.records if r.row_source)
    errors, correct, bad = Counter(), 0, 0
    for r in res.records:
        errs = W.mismatch(r, data)
        if r.row_source and counts[r.row_source.row] > 1:
            errs.append("중복")
        correct += not errs
        bad += bool(errs) and r.status == Status.CONFIRMED
        errors.update(errs)
    return dict(mode=mode, turn_limit=turns, target=len(data.rows), read=len(res.records), exact=correct, wrong_confirmed=bad,
                confirmed=sum(r.status == Status.CONFIRMED for r in res.records), errors=dict(errors),
                trigger=trigger, selected=info.get("solved_by", "rule"), layout=info.get("log"),
                turns=info.get("turns", 0), reason=info.get("stop", ""), label_review=info.get("label_review"),
                style=data.style)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--index", type=int, default=0, choices=range(len(W.STYLES)))
    p.add_argument("--kinds", nargs="+", choices=TYPES, default=["sentence"])
    p.add_argument("--modes", nargs="+", choices=("rule", "cascade", "cascade_review", "react", "decisions", "titles"),
                   default=["rule"])
    p.add_argument("--live", action="store_true")
    p.add_argument("--usd", type=Decimal, help="기존 장부를 포함한 이번 실험 누적 상한(USD)")
    p.add_argument("--requests", type=int, default=160)
    p.add_argument("--turns", type=int, default=7, choices=range(1, 13))
    p.add_argument("--label", default="base")
    args = p.parse_args()
    if args.usd is not None and not (args.usd.is_finite() and 0 < args.usd <= 30):
        p.error("누적 상한을 확인해 주세요.")
    if set(args.modes) - {"rule"} and not (args.live and args.usd):
        p.error("외부 호출은 --live 와 누적 한도 --usd (0 초과 30 이하)가 필요합니다.")
    if set(args.modes) - {"rule"}:
        config._key()
    OUT.mkdir(parents=True, exist_ok=True)
    meter = Meter(OUT, int((args.usd or 0)*10**9), args.requests)
    with exclusive(OUT), tempfile.TemporaryDirectory(prefix="synthetic-") as tmp:
        for kind in args.kinds:
            path, data = make_case(Path(tmp), args.seed, kind, args.index)
            for mode in args.modes:
                if meter.stopped or (OUT/"STOP").exists():
                    raise SystemExit("비용 또는 중단 조건 확인")
                key = f"{args.label}.{args.seed}.{args.index}.{kind}.{mode}"
                name = key + "." + uuid4().hex[:10]
                print(key, flush=True)
                probe = None
                if mode == "titles":
                    from scripts.title_probe import solve
                    probe = solve
                result = run_case(OUT, meter, path, data, mode, name, args.turns, probe=probe)
                append_line(OUT/"results.jsonl", group=name, seed=args.seed, kind=kind, index=args.index,
                            label=args.label, stopped=meter.stopped, **result)
                print(result, flush=True)
                if meter.stopped:
                    raise SystemExit("비용 또는 중단 조건 확인")
    print(totals(OUT))


if __name__ == "__main__":
    main()
