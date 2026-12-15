"""처음 보는 지급 항목 → 표준 항목 후보와 이유.

사람이 고르는 것을 돕는 단계다. 여기서는 아무것도 확정하지 않는다.
이유는 종류별로 나눠 보여 준다.
- 숫자 근거 (코드): 이 표준 항목으로 보면 산식이 원본 금액과 정확히 맞는가
    · 그 항목 자체의 계산방법이 재현되는가 (예: 시급 × 주휴시간)
    · 그 항목을 기본급으로 보면 다른 수당의 계산방법이 새로 재현되는가 (예: 통상시급 × 연장시간 × 1.5)
- 글자 근거 (낱말): 원본 헤더에 표준 항목의 낱말이 들어 있는가 (std_items.keywords)

- AI 근거 (선택, 기본 꺼짐): header_ai.py — 헤더 글자와 같은 표의 다른 헤더 이름만 보내 표준 항목 후보를 받는다

순위: 숫자 근거(2) > 글자·AI 근거(각 1). 숫자 근거가 있는 후보만 미리 선택해 둔다 (자동화 편향을 줄이려고).
"""
from __future__ import annotations

import copy

from . import header_ai
from .headers import norm
from .schema import ItemKind, PayrollRecord
from .std_items import BY_CODE, items_of
from .verify import derive_calc_basis

INFER_MARK = "열 역할 추론"


def infer_prefix(raw: str) -> str:
    """그 열 자신의 추론 문장 앞부분. 짝 추론 문장에는 다른 열 이름도 들어 있어 '포함'으로 찾으면 섞인다."""
    return f"{INFER_MARK}: '{raw}' →"


def inferred_pay_items(rec: PayrollRecord):
    """산술로 지급 항목이라고만 알아낸 (표준명 없는) 항목들."""
    return [i for i in rec.pay_items() if i.name_std is None and not i.synthetic and i.amount.value
            and any(q.startswith(infer_prefix(i.name_raw)) for q in rec.questions)]


def _fresh(rec):
    """계산방법을 코드가 다시 만들도록, 담당자가 적은 것만 남기고 지운 사본."""
    c = copy.deepcopy(rec)
    for i in c.items:
        if not (i.basis_evidence or "").startswith("담당자"):
            i.calc_basis, i.basis_evidence = None, None
    c.questions, c.notes = [], []
    return c


def _with_basis(rec):
    return {k for k, i in enumerate(rec.items) if i.calc_basis}


def word_candidates(header: str) -> list[tuple[str, str]]:
    """헤더 글자만으로 낸 후보 [(표준 항목, 들어 있는 낱말)] — 긴 낱말 순. 평가(eval_headers)와 화면이 같이 쓴다."""
    head = norm(header)
    out = []
    for s in items_of(ItemKind.PAY.value):
        kw = max((k for k in s.keywords if norm(k) and norm(k) in head), key=len, default=None)
        if kw:
            out.append((s.code, kw))
    return sorted(out, key=lambda x: -len(x[1]))


def _table_context(rec, item) -> list[str]:
    """같은 표의 다른 헤더 이름 (AI 맥락용, 이름·금액 없음)."""
    return [i.name_raw for i in rec.items if i is not item] + list(rec.attendance)


def suggest(rec: PayrollRecord, item, *, allow_ai=True) -> list[dict]:
    idx = next(k for k, i in enumerate(rec.items) if i is item)
    suggestions = header_ai.suggest_headers([item.name_raw], _table_context(rec, item)) if allow_ai else {}
    ai = {c["code"]: c["reason"] for c in suggestions.get(item.name_raw, [])}
    base = _fresh(rec)
    derive_calc_basis(base)
    before = _with_basis(base)
    head = norm(item.name_raw)
    out = []
    for s in items_of(ItemKind.PAY.value):
        if s.code == "기타지급":
            continue
        reasons = []
        c = _fresh(rec)
        c.items[idx].name_std = s.code
        derive_calc_basis(c)
        own = c.items[idx].calc_basis
        if own:
            reasons.append(("숫자", own))
        gained = [c.items[k] for k in _with_basis(c) - before - {idx}]
        for g in gained:
            reasons.append(("숫자", f"‘{g.name_raw}’ 계산에 적용하면 원본 금액과 맞아요. {g.calc_basis}"))
        kw = max((k for k in s.keywords if norm(k) and norm(k) in head), key=len, default=None)
        if kw:
            reasons.append(("글자", f"‘{item.name_raw}’에 ‘{kw}’가 들어 있어요. {s.desc}"))
        if s.code in ai:
            reasons.append(("AI", f"항목명만 보고 제안했어요. {ai[s.code]}"))
        if not reasons:
            continue
        num = any(t == "숫자" for t, _ in reasons)
        out.append({"code": s.code, "desc": s.desc, "reasons": reasons, "number": num,
                    "score": (2 if num else 0) + (1 if kw else 0) + (1 if s.code in ai else 0) + len(kw or "") / 100,
                    "consequences": s.consequences(),
                    "calc_missing": s.calc_needed and not own})
    out.sort(key=lambda x: -x["score"])
    return out


def other_choice() -> dict:
    s = BY_CODE["기타지급"]
    return {"code": s.code, "desc": s.desc, "consequences": s.consequences()}


def candidates_for(rec: PayrollRecord, *, allow_ai=True) -> dict:
    """검토 화면용: {질문 문장: {item_key, raw, value, cands, other}}"""
    out = {}
    for i in inferred_pay_items(rec):
        q = next(q for q in rec.questions if q.startswith(infer_prefix(i.name_raw)))
        out[q] = {"item_key": f"{i.kind.value}:{i.name_raw}", "raw": i.name_raw, "value": i.amount.value,
                  "cands": suggest(rec, i, allow_ai=allow_ai), "other": other_choice()}
    return out
