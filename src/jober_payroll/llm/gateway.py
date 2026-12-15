"""고정 호스트로만 전송하며 요청 전후 시오닉 단독 경로를 확인한다."""
from __future__ import annotations

import json
from pathlib import Path
import re
import urllib.error
import urllib.request

from . import config

HOST = "https://apis.opengateway.ai/v1/"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def exchange(endpoint, key=None, body=None, *, timeout=105):
    if endpoint not in ("models", "credits", "decisions", "responses"):
        raise ValueError("미지원 경로")
    if (endpoint in ("decisions", "responses")) != (body is not None):
        raise ValueError("전송 방식 불일치")
    if endpoint != "models" and not key:
        raise ValueError("전용 키 필요")
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if key and endpoint != "models":
        headers["Authorization"] = "Bearer " + key
    data = json.dumps(body, ensure_ascii=False, allow_nan=False).encode() if body is not None else None
    req = urllib.request.Request(HOST+endpoint, data=data, headers=headers)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=timeout) as res:
            return json.load(res)
    except urllib.error.HTTPError as e:
        e.close()
        raise RuntimeError(f"Gateway HTTP {e.code}") from None
    except Exception as e:
        raise RuntimeError(f"Gateway {type(e).__name__}") from None


def read_key(path):
    s = path.read_text(encoding="utf-8-sig").strip()
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{20,}", s):
        raise ValueError("전용 키 파일 형식 확인 필요")
    return s


def api_key():
    """전용 환경변수 또는 운영자가 지정한 파일에서만 읽는다. 예외에 값·경로를 남기지 않는다."""
    key = (config._env("OPENGATEWAY_API_KEY") or "").strip()
    if not key and (path := config._env("OPENGATEWAY_API_KEY_FILE")):
        try:
            key = read_key(Path(path))
        except (ValueError, OSError):
            pass
    if not re.fullmatch(r"[A-Za-z0-9_.-]{20,}", key):
        raise RuntimeError("OpenGateway 전용 키 설정 필요")
    return key


def route(resp):
    seq = resp.get("debug", {}).get("routing") or []
    if (not seq or seq[-1].get("status") != "succeeded" or any(
            r.get("provider") != "sionic-ai" or r.get("region") not in ("global", "kr", "ap-seoul-1")
            for r in seq)):
        raise ValueError("예상한 공급 경로인지 확인 필요")
    return seq[-1]["region"]


def serving_model(catalog, model, ep):
    matches = [m for m in catalog if m["id"] == model]
    if len(matches) != 1 or matches[0].get("status") != "active":
        raise ValueError("활성 모델 확인 필요")
    m = matches[0]
    if (ep not in m["endpoints"] or "text" not in m["modalities"]["input"]
            or not m["providers"] or not all(p.get("id") == "sionic-ai"
            and p.get("region") in ("global", "kr", "ap-seoul-1") for p in m["providers"])):
        raise ValueError("단일 제공자·지역·경로 확인 필요")
    return m


def classify(provider, labels):
    """앱 전용 진입점. 외부 입력으로 요청 본문·주소·대체 경로를 지정할 수 없다."""
    from . import titles
    model = config.GATEWAY_MODELS[provider]
    request = titles.request(model, labels)
    key = api_key()
    serving_model(exchange("models", timeout=8)["data"], model, "responses")
    request["extra"] = {"debug": ["routing"]}
    response = exchange("responses", key, request, timeout=35)
    route(response)
    if response.get("model") != model or response.get("status") != "completed":
        raise ValueError("선택한 모델의 완료된 응답이 아닙니다.")
    return titles.decode(response), response.get("usage") or {}
