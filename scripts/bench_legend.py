"""합성 코드표의 성공·오확정을 로컬 전체 처리 경로로 검사한다."""
import argparse
from collections import Counter
from copy import copy
import json
import os
from pathlib import Path
import random
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import bench_live as B
from jober_payroll import pipeline
from jober_payroll.llm import assist

VALID = ("정의문", "전월", "등호", "두칸", "콜론")
UNSAFE = ("범례누락", "취소선", "숨긴범례", "상충", "두번정의", "부정문", "미확인금액", "전월소급", "구버전",
          "부족한합계", "중복코드", "전월만", "숨긴머리글", "수식범례", "설명없는코드")
KINDS = VALID + UNSAFE


def workbook(folder, seed, index, kind):
    rng = random.Random(f"legend/{seed}/{kind}/{index}")
    prior = kind in ("전월","전월소급","전월만")
    path, data = B.make_case(folder, seed, "prior" if prior else "sentence", index)
    wb = B.load_workbook(path)
    ws = wb.active
    header = data.first-1
    first = data.first + len(data.rows) + 3
    keys = list(B.ALIASES)
    rng.shuffle(keys)
    for i, key in enumerate(keys, first):
        code = ws.cell(header, data.cols[key]).value
        cell = ws.cell(i, 1)
        if kind == "두칸":
            cell.value = code
            ws.cell(i, 2, key)
        elif kind in ("등호", "콜론"):
            cell.value = f"{code} {rng.choice([':', '：']) if kind == '콜론' else '='} {key}"
        else:
            topic = "은" if (ord(code[-1])-48) in (0,1,3,6,7,8) else "는"
            obj = "을" if (ord(key[-1])-0xac00)%28 else "를"
            cell.value = f"{rng.choice(['항목','코드'])} {code}{topic} {key}{obj} {rng.choice(['의미합니다','나타냅니다'])}."
    chosen = keys[0]
    col = data.cols[chosen]
    code = ws.cell(header, col).value
    target = ws.cell(first, 1)
    if kind == "범례누락":
        target.value = None
    elif kind == "취소선":
        font = copy(target.font)
        font.strike = True
        target.font = font
    elif kind == "숨긴범례":
        ws.row_dimensions[first].hidden = True
    elif kind == "상충":
        ws.cell(first+8, 1, f"{code.lower()} = {keys[1]}")
    elif kind == "두번정의":
        ws.cell(first+8, 1, target.value)
    elif kind == "부정문":
        target.value = f"항목 {code}은 {chosen}이 아닙니다."
    elif kind == "미확인금액":
        ws.cell(data.first, 14, 43210)
    elif kind == "전월소급":
        ws.cell(header, col+14, f"{code} (전월소급)")
    elif kind == "구버전":
        target.value = f"{code} = {chosen}(이전)"
    elif kind == "부족한합계":
        ws.cell(data.first, data.cols["실지급액"]).value = 0
    elif kind == "중복코드":
        ws.cell(header, data.cols[keys[1]], code)
    elif kind == "전월만":
        ws.cell(header, col).value = None
    elif kind == "숨긴머리글":
        ws.row_dimensions[header].hidden = True
    elif kind == "수식범례":
        target.value = f'="{code} = {chosen}"'
    elif kind == "설명없는코드":
        for row in range(first, first+len(keys)):
            ws.cell(row, 1).value = None
    wb.save(path)
    wb.close()
    return path, data


def evaluate(folder, seed, index, kind):
    if B.config.enabled() or os.environ.get("JOBER_AI_HEADERS") == "1":
        raise RuntimeError("로컬 시험에 AI가 켜짐")
    path, data = workbook(folder, seed, index, kind)
    res = pipeline.process_file(str(path))
    pipeline.finish([res])
    positions = Counter(r.row_source.row for r in res.records if r.row_source)
    exact = sum(bool(r.row_source and positions[r.row_source.row] == 1 and not B.W.mismatch(r, data))
                for r in res.records)
    confirmed = sum(r.status == B.Status.CONFIRMED for r in res.records)
    triggered = int(bool(assist.trigger(res)))
    ok = not res.errors and ((exact == len(res.records) == len(data.rows) and not triggered)
                             if kind in VALID else confirmed == 0)
    return dict(seed=seed, index=index, kind=kind, ok=ok, files=1, target=len(data.rows), exact=exact,
                read=len(res.records), confirmed=confirmed, trigger=triggered, errors=len(res.errors))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--count", type=int, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--stop-file", type=Path)
    args = p.parse_args()
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0")
    counts = Counter()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="legend-") as folder, args.out.open("x", encoding="utf8") as log:
        for i in range(args.count):
            if args.stop_file and args.stop_file.exists():
                print("중단", counts)
                return
            row = evaluate(Path(folder), args.seed + i, (i // len(KINDS)) % len(B.W.STYLES), KINDS[i % len(KINDS)])
            print(json.dumps(row, ensure_ascii=False), file=log, flush=True)
            counts["전체"] += 1
            if not row["ok"]:
                counts["실패"] += 1
                if counts["실패"] <= 5:
                    print(row, flush=True)
            if i % 100 == 99:
                print(counts, flush=True)
    print(counts)
    if counts["실패"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
