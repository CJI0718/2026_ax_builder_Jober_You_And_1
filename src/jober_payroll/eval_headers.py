"""처음 보는 지급 헤더 후보 평가: top-1 · top-3 적중률.

사용: python -m jober_payroll.eval_headers            # 낱말 방식만 (네트워크 없음)
      JOBER_AI_HEADERS=1 python -m jober_payroll.eval_headers --ai   # + AI 후보 (Claude, 과금 발생)

평가 세트: tests/data/header_eval.json (헤더 → 정답 표준 항목). 숫자 근거는 직원 기록이 있어야 나오므로 여기서는 재지 않는다.
- 구체 항목(정답 ≠ 기타지급): 정답이 1순위 / 3순위 안에 있는 비율, 후보 없음 비율
- 기타지급 정답: 엉뚱한 구체 항목을 1순위로 내지 않은 비율 (모르면 모른다고 하는가)
결과는 outputs/eval/에 저장 (git 제외).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys

from . import header_ai
from .suggest import word_candidates

ROOT = os.path.join(os.path.dirname(__file__), "..", "..")
SET = os.path.join(ROOT, "tests", "data", "header_eval.json")


def load_set(path=SET):
    with open(path, encoding="utf-8") as f:
        return json.load(f)["items"]


def score(items, ranked: dict[str, list[str]]) -> dict:
    spec = [x for x in items if x["std"] != "기타지급"]
    other = [x for x in items if x["std"] == "기타지급"]
    top1 = sum(1 for x in spec if ranked[x["header"]][:1] == [x["std"]])
    top3 = sum(1 for x in spec if x["std"] in ranked[x["header"]][:3])
    none = sum(1 for x in spec if not ranked[x["header"]])
    safe = sum(1 for x in other if not ranked[x["header"]] or ranked[x["header"]][0] == "기타지급")
    misses = [{"header": x["header"], "정답": x["std"], "후보": ranked[x["header"]][:3]}
              for x in spec if x["std"] not in ranked[x["header"]][:3]]
    return {"구체 항목 수": len(spec), "top1": top1, "top3": top3, "후보 없음": none,
            "기타지급 수": len(other), "기타지급에서 엉뚱한 1순위 안 냄": safe, "놓친 것": misses}


def rank_words(items):
    return {x["header"]: [c for c, _ in word_candidates(x["header"])] for x in items}


def rank_ai(items, call=None):
    got = header_ai.suggest_headers([x["header"] for x in items], call=call)
    return {x["header"]: [c["code"] for c in got.get(x["header"], [])] for x in items}


def rank_combined(words, ai):
    """화면과 같은 합치기: 글자·AI 각 1점, 둘 다면 2점. 같은 점수면 낱말 순서 → AI 순서."""
    out = {}
    for h in words:
        pts = {}
        for k, c in enumerate(words[h]):
            pts[c] = pts.get(c, 0) + 1 - k / 100
        for k, c in enumerate(ai.get(h, [])):
            pts[c] = pts.get(c, 0) + 1 - k / 1000
        out[h] = sorted(pts, key=lambda c: -pts[c])
    return out


def _pct(a, b):
    return f"{a}/{b} ({a / b:.0%})" if b else "-"


def report(name, s):
    print(f"[{name}] top1 {_pct(s['top1'], s['구체 항목 수'])} · top3 {_pct(s['top3'], s['구체 항목 수'])} · "
          f"후보 없음 {s['후보 없음']} · 기타지급 안전 {_pct(s['기타지급에서 엉뚱한 1순위 안 냄'], s['기타지급 수'])}")


def main(argv):
    sys.stdout.reconfigure(encoding="utf-8")
    items = load_set()
    results = {}
    words = rank_words(items)
    results["낱말"] = score(items, words)
    if "--ai" in argv:
        if not header_ai.enabled():
            print("AI 평가는 JOBER_AI_HEADERS=1 과 Claude 자격 증명이 있어야 해요.")
        else:
            ai = rank_ai(items)
            results["AI"] = score(items, ai)
            results["낱말+AI"] = score(items, rank_combined(words, ai))
    for k, s in results.items():
        report(k, s)
    out = os.path.join(ROOT, "outputs", "eval")
    os.makedirs(out, exist_ok=True)
    p = os.path.join(out, f"header_eval_{dt.datetime.now():%Y%m%d_%H%M%S}.json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"model": header_ai.MODEL if "AI" in results else None, "results": results}, f, ensure_ascii=False, indent=1)
    print("저장:", os.path.relpath(p, ROOT))


if __name__ == "__main__":
    main(sys.argv[1:])
