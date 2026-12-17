"""외부 모델에는 사전 승인한 항목 제목만 전달한다. 원본 데이터와 열 위치는 로컬에서 대조한다."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import time
from typing import NamedTuple

from .. import headers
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
EXACT = {k.split(":", 1)[1]: k for k in OPTIONS if ":" in k and not k.endswith(":?")}
EXACT.update({"지급총액": "gross", "공제총액": "dedtot", "실지급액": "net"})
TASK = ("한국 급여대장의 열 제목을 표준 항목으로 분류하세요. 열 제목의 문맥을 함께 보세요. "
        "세부 지급·공제 외에 세전 합계 gross, 공제 합계 dedtot, 차감 후 이체액 net은 각 하나입니다. "
        "급여에서 원천징수하는 국세는 소득세, 지방세는 지방소득세입니다. "
        "같은 항목을 중복 선택하지 마세요. 의미가 불분명하면 unknown을 고르세요.")


class Bundle(NamedTuple):
    view: str
    first: int
    identities: list
    money: list
    height: int = 1
    starts: list | None = None
    offsets: dict | None = None


def multiline(grids):
    """직원 수와 행·열 위치는 로컬에서만 사용한다. 모델은 기존과 같은 제목 배열을 받는다."""
    from ..page_blocks import title_structure
    if len(grids) != 1:
        return
    vid, grid = next(iter(grids.items()))
    parts = title_structure(grid, IDS, VOCAB)
    if not parts:
        return
    height, starts, positions = parts
    identities = [dict(label=v, std=IDS[v], c=c, dr=dr, role="id")
                  for v, (dr, c) in positions.items() if v in IDS]
    money = [(c, v) for v, (dr, c) in positions.items() if v not in IDS]
    return Bundle(vid, starts[0], identities, money, height, starts,
                  {v: dr for v, (dr, _) in positions.items()})


def prepare(grids):
    known = decide.row_structure(grids)
    if not known:
        return multiline(grids)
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
    return Bundle(vid, first, ids, money)


def request(model, titles):
    if not 5 <= len(titles) <= 16 or len(set(titles)) != len(titles) or not set(titles) <= VOCAB:
        raise ValueError("검토된 제목만 허용")
    prompt = (TASK + " 주어진 각 열마다 선택지 키 하나씩 같은 순서로 담은 JSON 문자열 배열만 반환하세요. "
              "설명이나 마크다운은 붙이지 마세요. 선택지 " + json.dumps(OPTIONS,ensure_ascii=False))
    # 일부 긴 추론이 제목 배열을 내기 전에 끝나는 경우를 줄인다. 추가 요청은 하지 않는다.
    limit = 3200 if model == config.GATEWAY_MODELS["deepseek"] else 1800
    return dict(model=model, instructions=prompt, store=False, max_output_tokens=limit,
                input=json.dumps(titles,ensure_ascii=False))


def questions(model, bundle):
    """검증된 제목 외의 값을 넣지 않고 Decisions 객관식 입력으로 바꾼다."""
    labels = [label for _, label in bundle.money]
    text = request(model, labels)["input"]
    choices = [dict(value=k, description=v) for k, v in OPTIONS.items()]
    return dict(model=model, input=text, questions=[
        dict(type="choice", name=f"item{i}", instructions=f"{TASK} 분류 대상은 '{label}'입니다.", choices=choices)
        for i, label in enumerate(labels)])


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
    money = bundle.money
    if (not isinstance(picked, list) or not all(isinstance(v, str) and v in OPTIONS for v in picked)
            or len(money) != len(picked) or len(set(picked)) != len(picked)):
        return
    if (not {"net", "gross", "dedtot"} <= set(picked)
            or {"pay:?", "ded:?", "unknown"} & set(picked)):
        return
    mapped = list(bundle.identities)
    for (c, label), choice in zip(money, picked):
        role, _, std = choice.partition(":")
        # 같은 쪽의 항목을 맞바꾸면 합계는 그대로다. 표준 제목과 충돌하면 쓰지 않는다.
        known = headers.lookup(label)
        expected = EXACT.get(label) or (EXACT.get(known[1]) if known else None)
        if headers.conflict(label) or (expected and choice != expected):
            return
        dr = (bundle.offsets or {}).get(label, 0)
        mapped.append(dict(label=label, c=c, dr=dr, role=role, std=std or None))
    if not {"pay", "ded"} <= {f["role"] for f in mapped}:
        return
    spec = dict(views=[bundle.view], first_data_row=bundle.first, block_height=bundle.height, fields=mapped)
    if bundle.starts:
        spec["start_rows"] = bundle.starts
    return spec


def retry_titles(path, year, cfg, transport):
    """다단 표의 객관식 분류 실패 후에도 같은 허용 어휘만으로 한 번 더 분류한다."""
    from .agent import Run
    from .assist import _ok
    run = Run(Path(path).name, cfg.model)
    run.stop = "다단 제목 분류 보류"
    grids = views.views(path)
    bundle = multiline(grids)
    if not bundle or not cfg.titles_only:
        return run
    body = request(cfg.model, [label for _, label in bundle.money])
    body["max_output_tokens"] = min(body["max_output_tokens"], cfg.max_output_tokens)
    try:
        call = transport or config.transport(cfg, "responses")
        response = call(body)
        run.turns += 1
        run.count_usage(response)
        if response.get("model") != cfg.model or response.get("status") != "completed":
            raise ValueError("모델·완료 여부 확인 필요")
        spec = specification(bundle, decode(response))
        if spec:
            ev = layout.evaluate(spec, grids, year)
            if _ok(ev) and ev["n"] == len(bundle.starts):
                run.tries.append({"spec": spec, "eval": ev})
                run.final_spec, run.final_eval = spec, ev
                run.stop = "다단 제목 재분류와 전원 검산 통과"
    except config.ProviderBusy as exc:
        run.retry_after = exc.seconds
        run.stop = "제목 재분류 서비스 일시 지연"
    except (ValueError, KeyError, TypeError, AttributeError, RuntimeError, OSError, RecursionError, layout.SpecError):
        run.stop = "제목 응답 확인 필요"
    run.seconds = time.time() - run.started
    return run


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
    labels = [label for _, label in bundle.money]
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
    if not assist._ok(ev) or (bundle.starts and ev["n"] != len(bundle.starts)):
        if info["turns"]:
            _PAUSED[digest] = time.monotonic() + 60
        return hold("항목 구분이나 합계가 불분명해요. 원본을 확인해 주세요.")
    applied = layout.apply(spec, grids, year)
    if res.records and not assist._better(res.records, ev, applied.records):
        return hold("판독한 직원이 원본과 달라 기존 결과를 유지했어요.")
    for rec in applied.records:
        rec.questions.append(assist.TRUST_Q)  # JOBER_LLM_TRUST도 이 경로의 검토를 생략할 수 없다.
        if bundle.starts:
            rec.notes.append(f"직원당 {bundle.height}행씩 {len(bundle.starts)}명으로 구분해 원본 금액을 대조했어요.")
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
