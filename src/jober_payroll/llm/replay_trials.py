"""과거 C1~4 실행의 최종 배치표를 원본 네 양식에 적용한다. API 요청과 디스크 캐시는 쓰지 않는다.

기록 수는 서로 다른 양식 수가 아니다. 표준 항목과 금액은 카페소라결 원본과 대조한다.
"""
from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path
import re
import tempfile

from . import challenge, config, layout, views
from ..pipeline import process_file, finish
from ..stress import _key
from ..verify import verify_all


def _result(tag, source, result, truth):
    score = challenge.score(result, truth)
    keys = Counter(_key(r) for r in result.records)
    all_staff = keys == Counter(truth.keys())
    return dict(case=tag, source=source, n=score["n"],
                amounts=all_staff and score["금액일치"] == len(truth),
                labels=all_staff and score["항목명일치"] == len(truth),
                wrong=score["틀린확정"], confirmed=score["확정"], valid=True)


def run(folder):
    if config.enabled() or os.environ.get("JOBER_AI_HEADERS") == "1":
        raise RuntimeError("오프라인 검사에는 JOBER_LLM=0, JOBER_AI_HEADERS=0 설정이 필요합니다.")
    files = {desc[:2]: path for path, desc in challenge.make(str(folder)) if desc[:2] != "C5"}
    truth = challenge.truth()
    for tag, path in files.items():
        res = process_file(path)
        finish([res])
        yield _result(tag, "규칙", res, truth)
    for path in sorted((Path(config.ROOT) / "loop" / "llm" / "runs").glob("*.json")):
        match = re.match(r"202612(?:10|14)-\d{6}_.+_(C[1-4])_.+\.xlsx\.json$", path.name)
        if not match:
            continue
        tag = match[1]
        spec = json.loads(path.read_text(encoding="utf-8"))["spec"]
        try:
            result = layout.apply(spec, views.views(files[tag]))
        except layout.SpecError:
            yield dict(case=tag, source="저장 배치", n=0, amounts=False, labels=False, wrong=0, confirmed=0, valid=False)
            continue
        verify_all(result.records)
        yield _result(tag, "저장 배치", result, truth)


def main():
    with tempfile.TemporaryDirectory() as folder:
        rows = list(run(folder))
    for group in ("규칙", "저장 배치"):
        part = [r for r in rows if r["source"] == group]
        print(group, len(part), "건", dict(Counter(r["case"] for r in part)))
        print("형식 통과", sum(r["valid"] for r in part), "전원 금액 일치", sum(r["amounts"] for r in part),
              "전원 금액과 항목명 일치", sum(r["amounts"] and r["labels"] for r in part),
              "확정 중 금액 오류", sum(r["wrong"] for r in part))


if __name__ == "__main__":
    main()
