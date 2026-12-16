"""합성 시험의 파일별 JSONL을 실행·시드·형식·배치·조건별 CSV로 집계한다."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re

COLUMNS = ("실행", "시드", "형식", "배치", "조건", "파일", "기대 내역", "읽은 내역", "값 일치", "값과 위치 일치",
           "전원 일치 파일", "자동 확정", "불일치 확정", "검토 대상 자동 확정 포함", "오류 수", "OCR 안내 내역",
           "쪽 누락 안내 내역", "확정 포함 불완전 파일", "취소선 안내 내역", "편집 표시 기준 충족 파일")
OPTIONAL = ("warned", "incomplete", "partial_confirmed", "flagged", "expected")


def name(value):
    if not re.fullmatch("[a-zA-Z0-9_-]+", value) or value.startswith("-"):
        raise ValueError("집계용 실행·조건 이름을 확인하세요.")
    return value


def aggregate(path):
    totals = defaultdict(Counter)
    seen = set()
    with path.open(encoding="utf-8-sig") as f:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            xlsx = "exact" in r
            kind = name(r["kind"])
            fmt = name(r.get("fmt", "xlsx" if xlsx else "ocr"))
            group = (name(path.stem), int(r["seed"]), fmt, kind, name(r.get("fault", "default")))
            key = group, int(r["index"])
            if key in seen:
                raise ValueError("중복된 시험 결과입니다.")
            seen.add(key)
            t = totals[group]
            t.update(files=1, target=r["target"], read=r["read"],
                     located=r["exact" if xlsx else "located"], complete=int(r["all_exact" if xlsx else "all_sources"]),
                     confirmed=r["confirmed"], wrong=r["wrong_confirmed" if xlsx else "wrong"],
                     unsafe=r["unsafe"], errors=r["errors"])
            for k in ("correct", *OPTIONAL):
                if k in r:
                    t[k] += r[k]
    if not totals:
        raise ValueError("집계할 행이 없습니다.")
    return [(*group, t["files"], t["target"], t["read"], t.get("correct", ""),
             *(t[k] for k in ("located", "complete", "confirmed", "wrong", "unsafe", "errors")),
             *(t.get(k, "") for k in OPTIONAL))
            for group, t in sorted(totals.items())]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("logs", type=Path, nargs="+")
    cli.add_argument("--out", type=Path, required=True)
    args = cli.parse_args()
    if len(set(p.stem for p in args.logs)) != len(args.logs):
        cli.error("같은 이름의 실행이 있습니다.")
    data = [line for log in args.logs for line in aggregate(log)]
    with args.out.open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(data)


if __name__ == "__main__":
    main()
