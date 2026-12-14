"""가상 급여대장 반복 처리 시간과 결과의 동일성 확인. 변경 전후 동일한 PC에서 비교한다."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--src", type=Path, default=ROOT / "src", help="비교할 버전의 src 폴더")
    parser.add_argument("--repeat", type=int, default=5)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat 값은 1 이상이어야 합니다.")
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0")
    sys.path.insert(0, str(args.src.resolve()))
    from jober_payroll.pipeline import process_folder, record_to_dict
    elapsed, hashes = [], set()
    for _ in range(args.repeat + 1):
        t = perf_counter()
        results = process_folder(str(ROOT / "data" / "raw"))
        elapsed.append(perf_counter() - t)
        records = [record_to_dict(r) for file in results for r in file.records]
        body = json.dumps(records, ensure_ascii=False, sort_keys=True, default=str)
        hashes.add(hashlib.sha256(body.encode()).hexdigest()[:16])
    if len(hashes) != 1 or len(records) != 91 or len(results) != 15:
        raise RuntimeError("반복 중 결과가 바뀌었거나 배포 가상 자료를 전부 읽지 못했습니다.")
    print(f"파일 {len(results)}개 · 내역 {len(records)}건 · 결과 지문 {hashes.pop()}")
    print(f"첫 처리 {elapsed[0]:.3f}초 · 반복 {args.repeat}회 중앙값 {median(elapsed[1:]):.3f}초")
    print("반복별 초", [round(t, 3) for t in elapsed[1:]])


if __name__ == "__main__":
    main()
