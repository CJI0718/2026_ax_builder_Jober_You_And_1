"""LLM 보조 설정 — 전부 환경변수(또는 저장소 루트 .env, git 제외)로. 기본은 꺼짐 (docs/22).

JOBER_LLM=1                켜기 (없으면 아무 것도 import·호출하지 않음)
JOBER_LLM_PROVIDER         openai(기본) · ergo · deepseek · off
OPENGATEWAY_API_KEY        OpenGateway 전용 키. 또는 OPENGATEWAY_API_KEY_FILE에 키 파일 경로
JOBER_LLM_MODE             cascade(기본, 2026-12-10 잠정: decisions → 실패 시 react) · react(GPT ReAct만) · decisions(Decisions API 객관식만)
JOBER_LLM_MODEL            기본 gpt-6.2-sol (react)
JOBER_LLM_DECISION_MODEL   기본 gpt-6-luna (decisions)
JOBER_LLM_EFFORT           reasoning effort (기본 medium)
JOBER_LLM_MAX_TURNS        모델 호출 상한 (기본 12)
JOBER_LLM_MAX_TOOLS        도구 호출 상한 (기본 24)
JOBER_LLM_MAX_TOKENS       누적 입력+출력 토큰 상한 (기본 400000)
JOBER_LLM_MAX_IMAGES       페이지 이미지 상한 (기본 2)
JOBER_LLM_TRUST=1          검산 통과 시 규칙 엔진 판정대로 확정 허용 (기본: LLM 배치 표는 한 번 사람 확인 → 보류)
JOBER_LLM_REVIEW_LABELS=1  단일 가로표에서 미분류 열 제목이 있으면 ReAct로 추가 검토 (기본 꺼짐, 신뢰 모드 제외)
JOBER_LLM_DAILY_FILES      하루에 AI로 풀 파일 수 상한 (기본 0 = 제한 없음, 프로세스가 다시 뜨면 0부터)
JOBER_LLM_CACHE=0          배치표 캐시 끄기 (기본 켜짐: outputs/llm_cache)
JOBER_LLM_REPLAY=경로      녹화된 응답(jsonl)으로 재생 — 네트워크 없음 (테스트용)
JOBER_LLM_RECORD=경로      실제 호출 응답을 jsonl로 녹화
API 키: OPENAI_API_KEY 환경변수, 없으면 JOBER_LLM_ENV_FILE이 가리키는 .env 파일의 OPENAI_API_KEY.
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
GATEWAY_MODELS = {"ergo": "amazon/ergo-1.0-ultrafast", "deepseek": "deepseek/deepseek-v4.1-flash-ultrafast"}
PROVIDERS = {"openai": "OpenAI", "ergo": "Ergo 1.0 UltraFast", "deepseek": "DeepSeek V4.1 Flash UltraFast",
             "off": "규칙만 사용"}


def _dotenv(path):
    out = {}
    if path and os.path.isfile(path):
        for line in open(path, encoding="utf-8"):
            m = re.match(r"\s*([A-Z0-9_]+)\s*=\s*['\"]?([^'\"\r\n#]*)", line)
            if m:
                out[m.group(1)] = m.group(2).strip()
    return out


def _env(name, default=None):
    if name in os.environ:
        return os.environ[name]
    return _dotenv(os.path.join(ROOT, ".env")).get(name, default)


def enabled() -> bool:
    return _env("JOBER_LLM") == "1" and default_provider() != "off"


def default_provider():
    name = _env("JOBER_LLM_PROVIDER", "openai")
    return name if name in PROVIDERS else "off"


@dataclass
class Config:
    model: str = "gpt-6.2-sol"
    mode: str = "cascade"      # 2026-12-10 잠정 결정 (docs/05·23)
    decision_model: str = "gpt-6-luna"
    dec_tries: int = 3          # decisions: 구조 후보를 몇 개까지 칸 질문으로 시험할지 (칸 요청 = 후보 수)
    effort: str = "medium"
    max_turns: int = 12
    max_tools: int = 24
    max_tokens: int = 400_000
    max_images: int = 2
    max_output_tokens: int = 16_000
    trust: bool = False
    daily_files: int = 0
    cache: bool = True
    replay: str | None = None
    record: str | None = None
    review_labels: bool = False
    provider: str = "openai"
    cache_only: bool = False
    titles_only: bool = False   # 부분 판독을 보완할 때 원본으로 재시도하지 않는다 (내부 전용).


def load(provider=None, *, cache_only=False) -> Config:
    provider = default_provider() if provider is None else provider
    return Config(provider=provider, cache_only=cache_only,
                  model=GATEWAY_MODELS.get(provider, _env("JOBER_LLM_MODEL", "gpt-6.2-sol")),
                  mode=_env("JOBER_LLM_MODE", "cascade"),
                  decision_model=_env("JOBER_LLM_DECISION_MODEL", "gpt-6-luna"),
                  dec_tries=int(_env("JOBER_LLM_DEC_TRIES", 3)), effort=_env("JOBER_LLM_EFFORT", "medium"),
                  max_turns=int(_env("JOBER_LLM_MAX_TURNS", 12)), max_tools=int(_env("JOBER_LLM_MAX_TOOLS", 24)),
                  max_tokens=int(_env("JOBER_LLM_MAX_TOKENS", 400_000)),
                  max_images=int(_env("JOBER_LLM_MAX_IMAGES", 2)),
                  trust=_env("JOBER_LLM_TRUST") == "1", daily_files=int(_env("JOBER_LLM_DAILY_FILES", 0)), cache=_env("JOBER_LLM_CACHE", "1") != "0",
                  replay=_env("JOBER_LLM_REPLAY"), record=_env("JOBER_LLM_RECORD"),
                  review_labels=_env("JOBER_LLM_REVIEW_LABELS") == "1")


def _key():
    k = os.environ.get("OPENAI_API_KEY") or _dotenv(os.path.join(ROOT, ".env")).get("OPENAI_API_KEY")
    if not k:
        k = _dotenv(_env("JOBER_LLM_ENV_FILE")).get("OPENAI_API_KEY")
    if not k:
        raise RuntimeError("OPENAI_API_KEY 없음 (환경변수 또는 JOBER_LLM_ENV_FILE)")
    # 배포 화면에 붙여 넣을 때 섞이는 줄바꿈·공백·따옴표·보이지 않는 글자·'이름=' 을 뗀다 (docs/24)
    k = re.sub(r"[\s\u200b-\u200f\u2060\ufeff'\"]", "", k).removeprefix("OPENAI_API_KEY=")
    if not re.fullmatch(r"[A-Za-z0-9_\-]{20,}", k):
        raise RuntimeError("OPENAI_API_KEY 형식 오류 (영문·숫자·-·_ 만 있어야 함)")     # 값은 절대 적지 않는다
    return k


def _safe_error(e: Exception, key: str) -> str:
    """기록·화면에 남겨도 되는 오류 설명. 원문에는 키가 섞일 수 있어 종류와 코드만 남긴다."""
    import urllib.error
    if isinstance(e, urllib.error.HTTPError):
        try:
            err = json.loads(e.read()).get("error") or {}
            detail = " ".join(str(err.get(x)) for x in ("code", "type", "param") if err.get(x))
        except Exception:
            detail = ""
        return f"HTTP {e.code} {detail}".strip().replace(key, "<키>")[:150]
    if isinstance(e, urllib.error.URLError):
        return f"연결 오류 {type(e.reason).__name__}"
    return f"{type(e).__name__}"


class ProviderBusy(RuntimeError):
    """잠시 처리할 수 없는 경우. 오류 본문이나 자격증명을 보관하지 않는다."""

    def __init__(self, retry_after=None):
        from datetime import datetime, timezone
        from email.utils import parsedate_to_datetime
        import math
        self.seconds = 60
        value = str(retry_after or "").strip()
        if re.fullmatch(r"[0-9]{1,8}", value):
            self.seconds = max(1, int(value))
        elif value:
            try:
                delta = parsedate_to_datetime(value) - datetime.now(timezone.utc)
                if delta.total_seconds() > 0:
                    self.seconds = math.ceil(delta.total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
        super().__init__("HTTP 503 - AI 서비스 일시 지연")


def transport(cfg: Config, endpoint: str = "responses"):
    """body → 응답 dict. 재생 모드면 녹화본을 순서대로 돌려준다. endpoint: responses / decisions"""
    if cfg.provider != "openai" or cfg.cache_only:
        raise RuntimeError("현재 판독 방식에서는 OpenAI를 호출하지 않습니다.")
    if cfg.replay:
        lines = [json.loads(x) for x in open(cfg.replay, encoding="utf-8") if x.strip()]
        it = iter(lines)
        return lambda body: next(it)["response"]

    def call(body):
        import urllib.error
        import urllib.request
        key = _key()
        req = urllib.request.Request(f"https://api.openai.com/v1/{endpoint}", data=json.dumps(body).encode(),
                                     headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=300) as response:
                resp = json.load(response)
        except Exception as e:
            if isinstance(e, urllib.error.HTTPError) and e.code == 503:
                retry = (e.headers or {}).get("Retry-After")
                e.close()
                raise ProviderBusy(retry) from None
            why = _safe_error(e, key)
            print(f"[AI 호출 실패] {endpoint} {body.get('model')}: {why}", file=sys.stderr, flush=True)    # 서버 로그용
            raise RuntimeError(why) from None
        if cfg.record:
            with open(cfg.record, "a", encoding="utf-8") as f:
                slim = {k: v for k, v in body.items() if k != "instructions"}
                f.write(json.dumps({"endpoint": endpoint, "request": _strip_images(slim), "response": resp}, ensure_ascii=False) + "\n")
        return resp
    return call


def _strip_images(body):
    s = json.dumps(body, ensure_ascii=False)
    return json.loads(re.sub(r"data:image/png;base64,[A-Za-z0-9+/=]+", "data:image/png;base64,<생략>", s))
