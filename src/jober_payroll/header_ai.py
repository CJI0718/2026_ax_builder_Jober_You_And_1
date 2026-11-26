"""처음 보는 지급 헤더 → AI 표준 항목 후보 (선택 기능, 기본 꺼짐).

suggest.py의 '🤖 AI 근거' 자리에 들어간다. 이 결과만으로는 아무것도 확정하지 않는다.
- 미리 선택하지 않는다 (숫자 근거가 있을 때만 미리 선택하는 규칙은 그대로)
- 고를 수 있는 답은 std_items의 지급 표준 항목 코드로 제한한다 (JSON schema enum)

밖으로 보내는 것: 헤더 글자, 같은 표의 다른 헤더 이름, 표준 항목 이름·설명. **그것뿐이다.**
직원 이름·생년월일·금액·사업장명·파일명은 build_payload가 받지도 않는다 (tests/test_header_ai.py가 확인).

켜는 법: 환경변수 JOBER_AI_HEADERS=1 + Claude 자격 증명(ANTHROPIC_API_KEY 또는 `ant auth login`),
`pip install anthropic`. 켜지 않으면 모든 함수가 빈 결과를 돌려주고 네트워크를 쓰지 않는다.
"""
from __future__ import annotations

import json
import os

from .std_items import items_of

MODEL = os.environ.get("JOBER_AI_MODEL", "claude-opus-5-5")
EFFORT = os.environ.get("JOBER_AI_EFFORT", "low")   # 닫힌 선택지 분류라 low로 시작, 평가로 조정

_CACHE: dict[str, list[dict]] = {}


def enabled() -> bool:
    return os.environ.get("JOBER_AI_HEADERS") == "1"


def _codes() -> list[str]:
    return [s.code for s in items_of("지급")]


def build_payload(headers: list[str], context: list[str] | None = None) -> dict:
    """외부로 나가는 내용 전부. 인자로 받는 것이 글자 헤더뿐이라 개인 정보가 들어올 길이 없다."""
    return {
        "unknown_headers": [str(h) for h in headers],
        "other_headers_in_table": [str(h) for h in (context or [])],
        "standard_items": [{"code": s.code, "desc": s.desc} for s in items_of("지급")],
    }


_SYSTEM = (
    "너는 한국 급여대장의 지급 항목 헤더를 임금명세서 표준 항목에 연결하는 분류기다. "
    "각 unknown_headers 항목마다 standard_items의 code 중에서 가능성 높은 순서로 최대 3개를 고르고, "
    "각각 한 문장 이유를 한국어로 적는다. 이유는 헤더 낱말의 뜻과 표준 항목 설명의 관계만 말한다. "
    "확신이 없거나 어느 항목에도 맞지 않으면 '기타지급'을 넣는다. 금액이나 법적 결론을 지어내지 않는다."
)


def _schema() -> dict:
    cand = {"type": "object", "additionalProperties": False, "required": ["code", "reason"],
            "properties": {"code": {"type": "string", "enum": _codes()}, "reason": {"type": "string"}}}
    item = {"type": "object", "additionalProperties": False, "required": ["header", "candidates"],
            "properties": {"header": {"type": "string"}, "candidates": {"type": "array", "items": cand}}}
    return {"type": "object", "additionalProperties": False, "required": ["results"],
            "properties": {"results": {"type": "array", "items": item}}}


def _call_claude(payload: dict) -> dict:
    import anthropic  # 선택 의존성: 켰을 때만 필요

    client = anthropic.Anthropic()  # ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN / ant 프로필에서 자격 증명
    response = client.beta.messages.create(
        model=MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",                       # 안전 분류기 거절 시 서버가 다른 모델로 다시 시도
        system=_SYSTEM,
        output_config={"effort": EFFORT, "format": {"type": "json_schema", "schema": _schema()}},
        messages=[{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
    )
    if response.stop_reason == "refusal":
        return {"results": []}
    text = next((b.text for b in response.content if b.type == "text"), "")
    return json.loads(text) if text else {"results": []}


def suggest_headers(headers: list[str], context: list[str] | None = None, call=None) -> dict[str, list[dict]]:
    """{헤더: [{code, reason}, ...]} — 꺼져 있거나 실패하면 빈 dict (화면은 기존 후보만 보여 줌)."""
    if not headers or (call is None and not enabled()):
        return {}
    todo = [h for h in headers if h not in _CACHE]
    if todo:
        payload = build_payload(todo, context)
        try:
            data = (call or _call_claude)(payload)
        except Exception as e:  # noqa: BLE001 — AI 후보는 보조라서 실패해도 흐름을 멈추지 않는다
            print(f"[header_ai] AI 후보를 받지 못함: {type(e).__name__}")
            data = {"results": []}
        valid = set(_codes())
        for r in data.get("results", []):
            if r.get("header") in todo:
                _CACHE[r["header"]] = [c for c in r.get("candidates", []) if c.get("code") in valid][:3]
        for h in todo:
            _CACHE.setdefault(h, [])
    return {h: _CACHE.get(h, []) for h in headers}


def clear_cache():
    _CACHE.clear()
