"""다단표의 구조 검토. 승인 어휘와 한 블록의 추상 배치만으로 후보를 만들고 로컬에서 검산한다."""
from __future__ import annotations

import json
from pathlib import Path
import time

from . import config, layout, titles, views
from .agent import Run, _output


def sketch(bundle):
    """빈 열과 원본 좌표를 없앤다. 실제 직원 수와 무관하게 블록은 하나만 보여 준다."""
    labels = [label for _, label in bundle.money]
    if not (bundle.starts and 2 <= bundle.height <= 5 and 5 <= len(labels) <= 16
            and len(set(labels)) == len(labels) and set(labels) <= titles.VOCAB):
        raise ValueError("허용된 다단표가 아님")
    cols = sorted({c for c, _ in bundle.money} | {f["c"] for f in bundle.identities})
    header = [[None]*len(cols) for _ in range(bundle.height)]
    body = [row[:] for row in header]
    for f in bundle.identities:
        role = {"성명": "NAME", "생년월일": "DATE"}[f["std"]]
        header[f["dr"]][cols.index(f["c"])] = role
        body[f["dr"]][cols.index(f["c"])] = role
    for i, (col, label) in enumerate(bundle.money):
        r, c = bundle.offsets[label], cols.index(col)
        if header[r][c] is not None:
            raise ValueError("중복 위치")
        header[r][c] = label
        body[r][c] = chr(65+i)
    return {"header": header, "employee": body}


def request(bundle, cfg, feedback=None):
    grid = sketch(bundle)
    labels = [label for _, label in bundle.money]
    fields = {chr(65+i): {
        "type": "object", "additionalProperties": False,
        "properties": {"header": {"type": "string", "enum": labels},
                       "role": {"type": "string", "enum": list(titles.OPTIONS)}},
        "required": ["header", "role"]} for i in range(len(labels))}
    if feedback:
        grid["check"] = feedback
    return dict(model=cfg.model, store=False, max_output_tokens=min(cfg.max_output_tokens, 2400),
                instructions=titles.TASK + " header는 여러 줄 머리글, employee는 같은 배치의 직원 한 명입니다. "
                "NAME, DATE와 빈칸은 제외하세요. 각 알파벳의 행과 열을 따라 원본 제목과 표준 항목을 "
                "한 번씩 연결하고 check_layout 도구로 제출하세요. 검산 지적이 있으면 그 부분을 수정하세요. "
                "선택지 뜻 " + json.dumps(titles.OPTIONS, ensure_ascii=False),
                input=json.dumps(grid, ensure_ascii=False), tool_choice="required", parallel_tool_calls=False,
                tools=[{"type": "function", "name": "check_layout", "strict": True,
                        "description": "제목의 위치·역할을 확인하고 로컬에서 모든 직원의 세 합계를 검산합니다.",
                        "parameters": {"type": "object", "additionalProperties": False,
                                       "properties": fields, "required": list(fields)}}])


def check(bundle, reply, grids, year):
    """반환된 문자열은 원본이나 다음 요청에 복사하지 않는다. 검증 결과도 고정 문구만 쓴다."""
    from .assist import _ok
    calls, _ = _output(reply)
    if len(calls) != 1 or calls[0]["name"] != "check_layout":
        return None, "배치표를 하나만 제출하세요."
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("중복된 답변")
        return dict(pairs)
    result = json.loads(calls[0]["arguments"], object_pairs_hook=unique)
    if not isinstance(result, dict) or set(result) != {chr(65+i) for i in range(len(bundle.money))}:
        return None, "모든 금액 칸을 한 번씩 선택하세요."
    picked = []
    for i, (_, label) in enumerate(bundle.money):
        pair = result[chr(65+i)]
        if not isinstance(pair, dict) or set(pair) != {"header", "role"} or pair["header"] != label:
            return None, "머리글 위치가 다릅니다. 같은 행, 같은 열의 제목을 선택하세요."
        picked.append(pair["role"])
    spec = titles.specification(bundle, picked)
    if not spec:
        return None, "총액 세 가지와 세부 항목이 모두 있고 중복이 없는지 확인하세요."
    ev = layout.evaluate(spec, grids, year)
    if not _ok(ev) or ev["n"] != len(bundle.starts):
        return None, "지급·공제의 항목 합 또는 실수령액이 맞지 않습니다. 공제와 지급을 구분하세요."
    return {"spec": spec, "eval": ev}, "원본 위치와 전원 검산 통과"


def run(path, year, transport, cfg):
    """검산에 실패하면 고정된 사유만 반영해 한 번 다시 요청한다. 원본 읽기 도구는 제공하지 않는다."""
    grids = views.views(path)
    bundle = titles.multiline(grids)
    state = Run(Path(path).name, cfg.model)
    state.stop = "구조 또는 호출 상한 확인"
    if not bundle:
        return state
    call = transport or config.transport(cfg)
    feedback = None
    for _ in range(min(2, cfg.max_tools, cfg.max_turns)):
        if state.tokens_in + state.tokens_out >= cfg.max_tokens:
            break
        try:
            reply = call(request(bundle, cfg, feedback))
            state.turns += 1
            state.count_usage(reply)
            if reply.get("model") != cfg.model or reply.get("status") != "completed":
                state.stop = "응답 미완료"
                break
            state.tool_calls += 1
            good, feedback = check(bundle, reply, grids, year)
            state.trace.append({"tool": "check_layout", "turn": state.turns, "result": feedback})
            state.stop = feedback
            if good:
                state.tries.append(good)
                state.final_spec, state.final_eval = good["spec"], good["eval"]
                break
        except config.ProviderBusy as exc:
            state.retry_after = exc.seconds
            state.stop = "일시 지연"
            break
        except (ValueError, RuntimeError, KeyError, TypeError, AttributeError, OSError, RecursionError, layout.SpecError):
            state.stop = "구조 응답 확인 필요"
            break
    state.seconds = time.time() - state.started
    return state
