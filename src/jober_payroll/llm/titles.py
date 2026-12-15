"""외부 모델에는 사전 승인한 항목 제목만 전달한다. 원본 데이터와 열 위치는 로컬에서 대조한다."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import time

from ..std_items import ITEMS
from . import config, decide, gateway, layout, views
from .title_words import ALIASES, EN, FRESH_EN, FRESH_KO, KO

# 허용 어휘만 고정한다. 입출력에 이름, 파일명, 시트명, 좌표, 날짜나 숫자 예시를 넣지 않는다.
VOCAB = frozenset([*(item.code for item in ITEMS), *ALIASES, *ALIASES.values(), *EN.values(), *KO.values(),
                   *(label for titles in (FRESH_EN, FRESH_KO) for choices in titles.values() for label in choices)])
IDS = {"성명": "성명", "이름": "성명", "사원명": "성명", "직원명": "성명", "생년월일": "생년월일", "생일": "생년월일"}
OPTIONS = {c["value"]: c["description"] for c in decide._choices()
           if c["value"].startswith(("pay:", "ded:")) or c["value"] in ("gross", "dedtot", "net")}
OPTIONS["unknown"] = "근거 부족, 선택 불가"
TASK = ("한국 급여대장의 열 제목을 표준 항목으로 분류하세요. 열 제목의 문맥을 함께 보세요. "
        "세부 지급과 공제를 합계나 실수령액과 구분하세요. 의미가 불분명하면 unknown을 고르세요.")


def prepare(grids):
    known = decide.row_structure(grids)
    if not known:
        return
    vid, first = known
    grid = grids[vid]
    pairs = [(col, value) for col, value in grid.row_values(first-1)]
    if not all(isinstance(label, str) for _, label in pairs):
        return
    labels = Counter(label for _, label in pairs)
    if any(n != 1 for n in labels.values()):
        return
    money, ids = [], []
    for c, label in pairs:
        cell = grid.cell(first-1, c)
        if cell.strike or cell.formula:
            return
        if label in IDS:
            ids.append(dict(label=label, std=IDS[label], c=c, dr=0, role="id"))
        elif label in VOCAB:
            money.append((c, label))
        else:
            m = re.fullmatch(r"(.+) \((누계|전월)\)", label)
            if not m or m[1] not in VOCAB or m[1] not in labels:
                return
    if not 5 <= len(money) <= 16 or {f["std"] for f in ids} != {"성명", "생년월일"}:
        return
    return vid, first, ids, money


def request(model, titles):
    if not 5 <= len(titles) <= 16 or len(set(titles)) != len(titles) or not set(titles) <= VOCAB:
        raise ValueError("검토된 제목만 허용")
    prompt = (TASK + " 주어진 각 열마다 선택지 키 하나씩 같은 순서로 담은 JSON 문자열 배열만 반환하세요. "
              "설명이나 마크다운은 붙이지 마세요. 선택지 " + json.dumps(OPTIONS,ensure_ascii=False))
    return dict(model=model, instructions=prompt, store=False, max_output_tokens=1800,
                input=json.dumps(titles,ensure_ascii=False))


def decode(resp):
    texts = [part["text"] for item in resp.get("output", []) if item["type"] == "message"
             for part in item["content"] if part["type"] == "output_text"]
    if len(texts) != 1:
        raise ValueError("응답 누락")
    values = json.loads(texts[0])
    if not isinstance(values, list) or not all(isinstance(v, str) and v in OPTIONS for v in values):
        raise ValueError("잘못된 선택지")
    return values


def specification(bundle, picked):
    vid, first, ids, money = bundle
    if (not isinstance(picked, list) or not all(isinstance(v, str) and v in OPTIONS for v in picked)
            or len(money) != len(picked) or len(set(picked)) != len(picked)):
        return
    if (not {"net", "gross", "dedtot"} <= set(picked)
            or {"pay:?", "ded:?", "unknown"} & set(picked)):
        return
    mapped = list(ids)
    for (c, label), choice in zip(money, picked):
        role, _, std = choice.partition(":")
        mapped.append(dict(label=label, c=c, dr=0, role=role, std=std or None))
    if not {"pay", "ded"} <= {f["role"] for f in mapped}:
        return
    return dict(views=[vid], first_data_row=first, block_height=1, fields=mapped)


_PAUSED = {}


def assist_titles(path, res, year, cfg, why):
    """파일·시트·인적 사항은 모델 요청과 캐시에 넣지 않는다. 매번 현재 원본으로 다시 검산한다."""
    from . import assist
    model = config.GATEWAY_MODELS[cfg.provider]
    info = res.llm = dict(model=model, mode="titles", trigger=why, adopted=False, turns=0)

    def hold(message):
        info["notice"] = message
        res.skipped.append("LLM 보조: " + message)
        return info

    grids = views.views(path)
    bundle = prepare(grids)
    if not bundle:
        return hold("제목만으로 구분할 수 없는 양식이라 외부에 보내지 않았어요. 원본 열을 확인해 주세요.")
    labels = [label for _, label in bundle[3]]
    digest = hashlib.sha256(json.dumps(request(model, labels), sort_keys=True).encode()).hexdigest()
    cache = Path(assist.CACHE_DIR) / "titles" / (digest + ".json")
    picked = None
    if cfg.cache:
        try:
            picked = json.loads(cache.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            pass
    info["source"] = "캐시" if picked is not None else "모델"
    if picked is None:
        if cfg.cache_only or cfg.replay:
            return hold("외부 재요청을 생략했어요. 기존 판독 설정과 원본을 확인해 주세요.")
        if _PAUSED.get(digest, 0) > time.monotonic():
            return hold("같은 제목의 자동 재요청을 잠시 멈췄어요. 1분 후 다시 읽어 주세요.")
        try:
            gateway.api_key()
        except RuntimeError:
            return hold("OpenGateway 전용 키를 확인해 주세요. 다른 모델에는 보내지 않았어요.")
        if stop := assist._blocked(cfg):
            return hold(stop)
        try:
            picked, usage = gateway.classify(cfg.provider, labels)
            info["turns"] = 1
            for field in ("input_tokens", "output_tokens", "cost"):
                if type(usage.get(field)) in (int, float):
                    info[field] = usage[field]
        except (ValueError, KeyError, TypeError, AttributeError, RuntimeError, OSError, RecursionError):
            _PAUSED[digest] = time.monotonic() + 60
            return hold("OpenGateway 응답을 확인하지 못했어요. 키와 모델 상태를 확인하고 1분 후 다시 읽어 주세요.")
    spec = specification(bundle, picked)
    ev = layout.evaluate(spec, grids, year) if spec else None
    if not assist._ok(ev):
        if info["turns"]:
            _PAUSED[digest] = time.monotonic() + 60
        return hold("항목 구분이나 합계가 불분명해요. 원본을 확인해 주세요.")
    applied = layout.apply(spec, grids, year)
    if why == "구조 의심" and not assist._better(res.records, ev, applied.records):
        return hold("판독한 직원이 원본과 달라 기존 결과를 유지했어요.")
    for rec in applied.records:
        rec.questions.append(assist.TRUST_Q)  # JOBER_LLM_TRUST도 이 경로의 검토를 생략할 수 없다.
    res.tables[:] = applied.tables
    res.records[:] = applied.records
    res.skipped[:] = [s for s in res.skipped if "직원 표 헤더" not in s]
    res.skipped.extend(applied.skipped)
    info.update(adopted=True, added=len(applied.records), n=ev["n"], sums_ok=ev["sums_ok"])
    if info["turns"] and cfg.cache:
        try:
            assist._write_json(cache, picked)
        except OSError:
            res.skipped.append("항목 분류를 저장하지 못했어요. 이번 검토 결과는 유지해요.")
    return info
