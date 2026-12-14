"""코드형 엑셀에서 검산 후 응답 단절·잘못된 도구 호출을 재현한다. 네트워크는 쓰지 않는다."""
from __future__ import annotations

import argparse
import json
import random
import tempfile
from collections import Counter
from pathlib import Path

from .extract import extract_file
from .llm import assist, config
from .schema import Status
from .verify import verify_all
from .workbook_trials import case, mismatch, workbook

FAULTS = ("연결끊김", "빈응답", "출력누락", "메시지혼합", "내용오류", "사용량오류", "도구명누락", "호출ID누락",
          "인자배열", "인자객체", "빈제출", "잘린제출", "형식오류", "도구없는종료")
CONTROLS = ("명시적철회", "후보없음")


def stream(spec, fault):
    def call(tool, args):
        return dict(type="function_call", name=tool, arguments=json.dumps(args), call_id="c2")

    def message(*items, **extra):
        return dict(id="r2", output=list(items), **extra)

    candidate = {"spec_json": json.dumps(spec)}
    if fault != "후보없음":
        yield dict(id="r1", output=[dict(call("try_layout", candidate), call_id="c1")])
    if fault == "연결끊김":
        raise TimeoutError("시험용 중단")
    if fault == "명시적철회":
        yield message(call("submit_layout", {"spec_json": "null", "reason": "직원 표가 아님"}))
        return
    if fault == "후보없음":
        yield None
        return
    submit = call("submit_layout", dict(candidate, reason="제출"))
    bad = dict(spec, fields=[dict(spec["fields"][0], label=["잘못된 형식"]), *spec["fields"][1:]])
    yield {
        "빈응답": None, "출력누락": {"output": None}, "메시지혼합": message(None, "x"),
        "내용오류": message({"type": "message", "content": [{"type": "output_text", "text": None}]}),
        "사용량오류": message(usage={"input_tokens": "x", "output_tokens_details": 1}),
        "도구명누락": message(dict(submit, name=None)),
        "호출ID누락": message({k: v for k, v in submit.items() if k != "call_id"}),
        "인자배열": message(call("submit_layout", [])),
        "인자객체": message(dict(submit, arguments=candidate)),
        "빈제출": message(call("submit_layout", {})),
        "잘린제출": message(dict(submit, arguments='{"spec_json":')),
        "형식오류": message(call("submit_layout", {"spec_json": json.dumps(bad)})),
        "도구없는종료": message(),
    }[fault]
    yield dict(id="r3", output=[dict(submit, call_id="c3")])


def run(folder, seed, repeats):
    rng = random.Random(seed)
    names = FAULTS + CONTROLS
    for i in range(repeats * len(names)):
        fault = names[i % len(names)]
        data = case(rng, i)
        path, spec = workbook(folder, data, i, coded=True)
        for mode in ("cascade", "react"):
            res = extract_file(str(path))
            script = stream(spec, fault)
            tr = {"decisions": lambda _: {"answers": None}, "responses": lambda _: next(script)}
            err = ""
            try:
                assist.assist(str(path), res, transport=tr, cfg=config.Config(mode=mode, cache=False),
                              log_dir=str(folder / mode))
                verify_all(res.records)
            except Exception as exc:
                err = type(exc).__name__
            unique = Counter(r.row_source.row for r in res.records if r.row_source)
            exact = sum(not mismatch(r, data) and unique[r.row_source.row] == 1 for r in res.records)
            yield dict(mode=mode, fault=fault, error=err, target=0 if fault in CONTROLS else len(data.rows),
                       read=len(res.records), exact=exact, confirmed=sum(r.status == Status.CONFIRMED for r in res.records))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=60321)
    parser.add_argument("--repeats", type=int, default=4)
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("repeats는 1 이상")
    print(f"seed={args.seed}, 반복 {args.repeats}회, 각본 응답")
    totals, misses = {}, {}
    with tempfile.TemporaryDirectory() as tmp:
        for r in run(Path(tmp), args.seed, args.repeats):
            key = (r["mode"], "대조군" if r["fault"] in CONTROLS else "검산 후 장애")
            sums = totals.setdefault(key, Counter())
            sums.update(files=1, exceptions=int(bool(r["error"])), **{k: r[k] for k in ("target", "read", "exact", "confirmed")})
            if r["error"] or not r["target"] == r["read"] == r["exact"] or r["confirmed"]:
                misses.setdefault(key, Counter())[r["fault"]] += 1
    for key, total in totals.items():
        print(*key, dict(total), "실패 파일", dict(misses.get(key, {})))
    raise SystemExit(int(bool(misses)))


if __name__ == "__main__":
    main()
