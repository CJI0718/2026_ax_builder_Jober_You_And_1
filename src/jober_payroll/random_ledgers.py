"""정답부터 만든 무작위 가상 급여대장 실험. 네트워크·API 키·기존 업로드 불필요.

python -m jober_payroll.random_ledgers --seed 1215 --count 24
AI는 일부러 빠진 칸이 있는 응답과 정상 응답을 넣어 배치표 선택·원본 추출을 비교한다.
실제 모델의 양식 추론 정확도를 재는 실험이 아니다.
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import tempfile
from collections import Counter
from pathlib import Path

from .extract import extract_file
from .llm import assist, config, views
from .schema import Status
from .verify import verify_all

FIELDS = {
    "성명": "id", "생년월일": "id", "기본급": "pay", "식대": "pay", "지급총액": "gross",
    "소득세": "ded", "지방소득세": "ded", "공제총액": "dedtot", "실지급액": "net",
}
NAMES = "박소담 김라윤 장하람 이서후 류지유 허가온 신수빈 정여름 왕예진 오가람".split()
STYLES = ("원화", "전각", "붙여넣기", "영문통화", "자릿수", "단위헤더", "열외공백", "기본")
FAULTS = ("정상", "실지급 누락", "첫 직원 누락", "공제만 인식")


def _money(n, style):
    s = f"{n:,}"
    if style == "전각":
        return "".join(chr(ord(c) + 0xfee0) for c in s) + "원"
    if style == "붙여넣기":
        return "\u200b" + s.replace(",", ",\u200b") + "원"
    if style == "영문통화":
        return f"KRW {s}"
    if style == "자릿수":
        return s.replace(",", "\u202f")
    if style == "원화":
        return f"₩ {s} 원"
    return s


def make_case(folder, rng, index, *, coded):
    """열 순서, 귀속월, 인원, 지급·공제, 표시 방식과 오답 유형을 바꾼다."""
    style = STYLES[index % len(STYLES)]
    period = f"2026-{rng.randint(1, 12):02}"
    truth = {}
    for i, name in enumerate(rng.sample(NAMES, rng.randint(3, len(NAMES)))):
        base = rng.randrange(1500000, 5500000, 10)
        meal = rng.choice([50000, 100000, 150000, 200000])
        tax = rng.randrange(12000, 250000, 10)
        local = tax // 100 * 10
        truth[name] = dict(성명=name, 생년월일=f"{81+i}.04.12", 기본급=base, 식대=meal, 지급총액=base+meal,
                           소득세=tax, 지방소득세=local, 공제총액=tax+local, 실지급액=base+meal-tax-local)
    keys = list(FIELDS)
    rng.shuffle(keys)
    headers = keys.copy()
    if coded:
        headers = [f"X{rng.randrange(10, 99)}_{i}" for i in range(len(keys))]
    elif style == "단위헤더":
        headers = [k if FIELDS[k] == "id" else k + " [원]" for k in keys]
    elif style == "열외공백":
        headers = [k[:1] + "\u200b" + k[1:] for k in keys]
    path = folder / f"가상카페_급여대장_{period}_{index}_{'code' if coded else '표'}.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow([f"가상카페 급여대장 (귀속 {period}, 지급일 {period}-25)"])
        writer.writerow(headers)
        for data in truth.values():
            writer.writerow([data[k] if FIELDS[k] == "id" else _money(data[k], style) for k in keys])
    spec = {"views": list(views.views(str(path))), "block_height": 1, "first_data_row": 3,
            "fields": [{"dr": 0, "c": i, "role": FIELDS[k], "label": label,
                        "std": k if FIELDS[k] in ("pay", "ded", "id") else None}
                       for i, (k, label) in enumerate(zip(keys, headers), 1)]}
    return path, truth, period, spec, style


def _script(spec, fault):
    missing = {"실지급 누락": {"net"}, "공제만 인식": {"pay", "gross", "net"}}.get(fault, set())
    flawed = {**spec, "first_data_row": spec["first_data_row"] + (1 if fault == "첫 직원 누락" else 0),
              "fields": [f for f in spec["fields"] if f["role"] not in missing]}
    want = {f["c"]: f["role"] + (":" + f["std"] if f["std"] else "") for f in flawed["fields"]}

    def decisions(body):
        answers = []
        for q in body["questions"]:
            name = q["name"]
            if name == "view":
                choice = spec["views"][0]
            elif name.startswith("h__"):
                choice = "1"
            elif name.startswith("r__"):
                choice = str(flawed["first_data_row"])
            else:
                choice = want.get(int(name.split("_")[2]), "ignore")
            answers.append({"type": "choice", "name": name, "choice": choice, "confidence": 0.95})
        return {"answers": answers, "usage": {}}

    # ReAct가 완전한 후보를 시험한 뒤 더 나쁜 후보를 제출해도 기존 결과를 보존하는지 확인
    steps = iter([("try_layout", spec), ("submit_layout", flawed), ("submit_layout", None)])

    def responses(body):
        name, candidate = next(steps)
        args = {"spec_json": json.dumps(candidate, ensure_ascii=False)}
        if name == "submit_layout":
            args["reason"] = "테스트용 제출"
        return {"id": name, "usage": {}, "output": [{"type": "function_call", "name": name,
                "call_id": name, "arguments": json.dumps(args)}]}

    return {"decisions": decisions, "responses": responses}


def measure(case, mode, fault, folder):
    path, truth, period, spec, style = case
    res = extract_file(str(path))
    summary = None
    if mode != "rule":
        summary = assist.assist(str(path), res, transport=_script(spec, fault),
                                cfg=config.Config(mode=mode, cache=False), log_dir=str(folder / mode))
    verify_all(res.records)
    counts = Counter(r.employee.name for r in res.records)
    labels = {"net": "실지급액", "gross": "지급총액", "dedtot": "공제총액"}
    columns = {f["std"] or labels[f["role"]]: f["c"] for f in spec["fields"] if f["role"] != "id"}
    rows = {name: i for i, name in enumerate(truth, 3)}
    exact = wrong = 0
    for rec in res.records:
        name = rec.employee.name
        ref = truth.get(name)
        amounts = {"지급총액": rec.gross, "공제총액": rec.deduction_total, "실지급액": rec.net}
        amounts.update((i.name_std, i.amount) for i in rec.items)
        ok = bool(ref and counts[name] == 1 and rec.period == period and rec.workplace == "가상카페"
                  and rec.employee.birth == "19" + ref["생년월일"].replace(".", "-")
                  and len(rec.items) == 4 and all(
                      amounts.get(k) and amounts[k].value == ref[k]
                      and amounts[k].source.col == col and amounts[k].source.row == rows[name]
                      for k, col in columns.items()))
        exact += ok
        wrong += not ok and rec.status == Status.CONFIRMED
    return {"mode": mode, "style": style, "fault": fault if mode != "rule" else "-",
            "target": len(truth), "read": len(res.records), "exact": exact, "wrong_confirmed": wrong,
            "confirmed": sum(r.status == Status.CONFIRMED for r in res.records), "exceptions": res.errors,
            "source": (summary or {}).get("solved_by", "rule"), "file": path.name}


def run(folder, seed, count):
    rng = random.Random(seed)
    for index in range(count):
        for coded in (False, True):
            case = make_case(folder, rng, index, coded=coded)
            for mode in (("cascade", "react") if coded else ("rule",)):
                fault = FAULTS[(index + index // len(STYLES)) % len(FAULTS)]
                yield measure(case, mode, fault, folder)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=1215)
    parser.add_argument("--count", type=int, default=32)
    parser.add_argument("--out", type=Path, help="생성 파일과 실행 기록을 남길 새 폴더")
    args = parser.parse_args()
    if args.count < 1:
        parser.error("count는 1 이상")
    with tempfile.TemporaryDirectory() as tmp:
        folder = args.out or Path(tmp)
        if args.out:
            folder.mkdir(parents=True)
        totals = {}
        with (folder / "results.jsonl").open("w", encoding="utf-8") as fp:
            for row in run(folder, args.seed, args.count):
                print(json.dumps(row, ensure_ascii=False), file=fp, flush=True)
                total = totals.setdefault(row["mode"], Counter())
                total.update({k: row[k] for k in ("target", "read", "exact", "wrong_confirmed")})
                if row["exact"] != row["target"]:
                    total[f"{row['style']}·{row['fault']}"] += 1
        print(f"seed={args.seed}, 모드별 {args.count}파일, 모델 응답은 각본")
        for mode, total in totals.items():
            print(mode, dict(total))


if __name__ == "__main__":
    main()
