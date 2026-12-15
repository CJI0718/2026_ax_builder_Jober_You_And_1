"""GPT ReAct 하네스 — 처음 보는 급여대장 표의 '배치표'를 찾는다 (docs/22).

모델은 도구로 보기를 훑고(show_view·render_page), 헤더 사전·표준 항목·법적 근거를 조회하고,
배치표를 try_layout으로 실제 적용해 검산 결과를 받아 고친 뒤 submit_layout으로 낸다.
금액은 모델이 쓰지 않는다 — 배치표가 가리키는 원본 셀을 규칙 엔진이 읽는다.

상한: 모델 호출 횟수(max_turns)·도구 호출 수(max_tools)·누적 토큰(max_tokens). 넘으면 그때까지 가장 좋은 배치표로 끝낸다.
전송: 표의 글자(직원 이름·금액 포함 — 이 과제는 가상 데이터)와 요청 시 페이지 이미지. 실데이터에 쓰려면 docs/22 §개인정보 먼저.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from .. import headers as H
from ..std_items import BY_CODE, ITEMS
from . import config, layout as L, views as V

TOOLS = [
    {"name": "list_views", "description": "이 파일을 읽은 보기(격자) 목록과 미리보기. 처음에 한 번.",
     "parameters": {"type": "object", "properties": {}, "required": [], "additionalProperties": False}},
    {"name": "show_view", "description": "보기의 셀을 '행: (열)값' 형식으로 본다. 최대 60행.",
     "parameters": {"type": "object", "properties": {
         "view": {"type": "string"}, "r0": {"type": "integer"}, "r1": {"type": "integer"},
         "c0": {"type": "integer"}, "c1": {"type": "integer"}},
         "required": ["view", "r0", "r1", "c0", "c1"], "additionalProperties": False}},
    {"name": "render_page", "description": "PDF 한 쪽을 이미지로 본다 (구조 파악용, 비쌈). 금액을 이미지에서 읽어 쓰지 말 것.",
     "parameters": {"type": "object", "properties": {"page": {"type": "integer"}},
                    "required": ["page"], "additionalProperties": False}},
    {"name": "lookup_header", "description": "헤더 글자들을 기존 헤더 사전으로 조회 → 역할·표준명 (모르면 null).",
     "parameters": {"type": "object", "properties": {"texts": {"type": "array", "items": {"type": "string"}}},
                    "required": ["texts"], "additionalProperties": False}},
    {"name": "legal_basis", "description": "표준 항목 코드의 설명·법적 근거·성격(계산방법 필요 등).",
     "parameters": {"type": "object", "properties": {"codes": {"type": "array", "items": {"type": "string"}}},
                    "required": ["codes"], "additionalProperties": False}},
    {"name": "try_layout", "description": "배치표(JSON 문자열)를 적용해 직원별 검산·판정 결과를 받는다. 형식 오류면 오류 목록.",
     "parameters": {"type": "object", "properties": {"spec_json": {"type": "string"}},
                    "required": ["spec_json"], "additionalProperties": False}},
    {"name": "submit_layout", "description": "최종 배치표를 낸다. 이 파일에 직원 표가 없다고 판단하면 spec_json에 \"null\".",
     "parameters": {"type": "object", "properties": {"spec_json": {"type": "string"}, "reason": {"type": "string"}},
                    "required": ["spec_json", "reason"], "additionalProperties": False}},
]
TOOL_NAMES = frozenset(t["name"] for t in TOOLS)


def _system() -> str:
    pay = ", ".join(s.code for s in ITEMS if s.kind == "지급")
    ded = ", ".join(s.code for s in ITEMS if s.kind == "공제")
    return f"""너는 한국 급여대장(급여·상여대장) 표 구조를 해석하는 도우미다. 기존 규칙 엔진이 이 파일의 직원 표를 읽지 못했거나, 읽었지만 표 구조(한 사람이 몇 줄인지 등)를 의심했다.
네 일은 금액을 읽는 것이 아니라 '배치표'를 만드는 것이다: 직원 한 명이 보기(격자)에서 몇 행 블록을 차지하고, 블록 안 (dr, c) 칸이 어떤 항목인지.
배치표를 적용하면 원본 셀이 한 줄 1인 표로 옮겨지고, 규칙 엔진이 금액·출처·검산(지급항목합=지급총액, 공제항목합=공제총액, 지급총액-공제총액=실지급액)·법정 기재사항 판정을 한다.

규칙
- 숫자를 직접 쓰거나 계산해 넣지 않는다. 배치표는 칸 위치와 항목 이름만 가진다.
- 이미지(render_page)는 구조를 볼 때만 쓴다. 칸 번호는 반드시 show_view로 본 보기 기준이다.
- 가능하면 칸 하나에 값 하나인 보기를 고른다 (PDF면 pdftable:* 보기가 보통 더 정확).
- 여러 쪽이 같은 양식이면 views에 모두 넣는다. 합계 블록은 따로 표시하지 않아도 된다 (성명 칸이 비면 건너뜀).
- label에는 원본 헤더 글자를 그대로(공백은 지워도 됨) 적는다. 표준명이 확실하지 않으면 std를 null로 둔다 — 틀린 표준명보다 낫다.
- '정산' 열(예: 건강보험(정산))은 본 항목과 다른 열이다. 건강보험정산·장기요양정산 외의 정산 열은 std=null.
- 번호·순번 같은 열은 role=ignore. 비과세 합계·과세소득 같은 표시용 열은 role=info.
- try_layout 결과의 failed_checks가 0이 될 때까지 고치되, 검산이 맞지 않는 원인이 원본 자체(합계 불일치)라고 판단되면 그대로 제출한다.
- 호출 횟수에 상한이 있다. 보기 목록 → 필요한 부분만 보기 → 배치표 시도 → 제출 순으로 짧게.

배치표 JSON 형식
{{"views": ["보기id", ...], "first_data_row": 첫 직원 블록 시작 행, "block_height": 블록 행 수(1~{L.MAX_BLOCK}),
 "start_rows": {{"보기id": [직원 시작 행, ...]}}  (선택: 소계·구분 줄이 끼어 간격이 일정하지 않을 때. 모든 보기를 적고, 숨긴 시험용 줄·소계는 뺀다),
 "fields": [{{"dr": 블록 안 행(0부터), "c": 열 번호, "part": (선택) 한 칸에 값이 여러 개일 때 몇 번째인지(0부터), "label": "원본 헤더", "role": "id|att|pay|ded|gross|dedtot|net|info|ignore", "std": "표준명 또는 null"}}, ...],
 "context": ["(선택) 귀속월·사업장명이 적힌 표 바깥 글자"]}}
- role=id의 std: 성명(정확히 1개 필수)·사번·부서·직위·생년월일·입사일·퇴사일·급여형태·메모
- role=pay의 std: {pay}
- role=ded의 std: {ded}
- part: 칸을 '/'와 줄바꿈(⏎으로 보임)으로 나눈 조각 번호. 예) "195,750 / 154,210"은 part 0=국민연금, 1=건강보험.
  "B-101⏎류승룡⏎물류본부 / 상무"는 성명이 part 1. "기본급 5,200,000"처럼 이름이 붙은 값은 금액만 읽히므로 그대로 쓴다.
- 이 형식에 없는 키는 거절된다. 결과의 unread_money_rows는 금액이 있는데 어느 직원에도 안 들어간 행이다.
- gross=지급총액, dedtot=공제총액, net=실지급액(실수령액) — std 생략 가능

예시 (직원 1명 = 2행, 1행: 성명·기본급·지급총액 / 2행: 국민연금·공제총액·실지급액):
{{"views": ["grid:Sheet1"], "first_data_row": 4, "block_height": 2, "fields": [
 {{"dr": 0, "c": 1, "label": "성명", "role": "id", "std": "성명"}},
 {{"dr": 0, "c": 2, "label": "기본급", "role": "pay", "std": "기본급"}},
 {{"dr": 0, "c": 3, "label": "지급총액", "role": "gross", "std": null}},
 {{"dr": 1, "c": 2, "label": "국민연금", "role": "ded", "std": "국민연금"}},
 {{"dr": 1, "c": 3, "label": "공제총액", "role": "dedtot", "std": null}},
 {{"dr": 1, "c": 4, "label": "실지급액", "role": "net", "std": null}}]}}
"""


def rank(ev) -> tuple:
    """배치표끼리 비교: 검산까지 맞은 직원 수 → 금액 줄을 덮은 비율 → 읽은 직원 수. (비율만 보면 1명만 읽은 배치표가 이긴다)"""
    if not ev or not ev.get("ok"):
        return (0, 0, 0)
    return (ev.get("sums_ok", 0), ev.get("coverage", 0), ev.get("n", 0))


@dataclass
class Run:
    file: str
    model: str
    started: float = field(default_factory=time.time)
    turns: int = 0
    tool_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_reasoning: int = 0
    cached_in: int = 0
    cache_write_in: int = 0
    retry_after: int = 0
    images: int = 0
    trace: list = field(default_factory=list)
    tries: list = field(default_factory=list)       # [{spec, eval}]
    final_spec: dict | None = None
    final_eval: dict | None = None
    recovered: bool = False          # 정식 제출 없이 이전 검산 결과를 채택했다
    stop: str = ""
    reason: str = ""
    seconds: float = 0.0

    def best(self):
        ok = [t for t in self.tries if t["eval"].get("ok")]
        return max(ok, key=lambda t: rank(t["eval"]), default=None)

    def count_usage(self, resp):
        """사용량 수치가 잘못됐으면 상한을 확인할 수 없어 현재 시도를 중단한다."""
        if not isinstance(resp, dict):
            raise ValueError("응답 객체 누락")

        def number(obj, key):
            n = obj.get(key, 0) if isinstance(obj, dict) else None
            if type(n) is not int or n < 0:
                raise ValueError(f"사용량 형식 오류 ({key})")
            return n

        u = resp.get("usage") or {}
        incoming = number(u, "input_tokens")
        outgoing = number(u, "output_tokens")
        reasoning = number(u.get("output_tokens_details") or {}, "reasoning_tokens")
        details = u.get("input_tokens_details") or {}
        cached = number(details, "cached_tokens")
        written = number(details, "cache_write_tokens")
        if cached + written > incoming or reasoning > outgoing:
            raise ValueError("사용량 형식 오류 (세부 내역이 합계 초과)")
        self.tokens_in += incoming
        self.tokens_out += outgoing
        self.tokens_reasoning += reasoning
        self.cached_in += cached
        self.cache_write_in += written

    def summary(self) -> dict:
        return {"file": self.file, "model": self.model, "turns": self.turns, "tool_calls": self.tool_calls,
                "tokens_in": self.tokens_in, "tokens_out": self.tokens_out, "tokens_reasoning": self.tokens_reasoning,
                "cached_in": self.cached_in, "cache_write_in": self.cache_write_in,
                "images": self.images, "tries": len(self.tries), "stop": self.stop, "reason": self.reason,
                "seconds": round(self.seconds, 1),
                "n": (self.final_eval or {}).get("n", 0), "sums_ok": (self.final_eval or {}).get("sums_ok", 0),
                "confirmed": (self.final_eval or {}).get("confirmed", 0), "score": (self.final_eval or {}).get("score", 0)}


class Tools:
    def __init__(self, path: str, run: Run, year: int):
        self.path, self.run, self.year = path, run, year
        self.views = V.views(path)

    def list_views(self):
        return json.dumps(V.describe(self.path), ensure_ascii=False)

    def show_view(self, view, r0, r1, c0, c1):
        return V.show(self.path, view, r0, r1, c0, c1)

    def lookup_header(self, texts):
        return json.dumps({t: (lambda h: {"role": h[0], "std": h[1]} if h else None)(H.lookup(t)) for t in texts[:60]},
                          ensure_ascii=False)

    def legal_basis(self, codes):
        out = {}
        for c in codes[:30]:
            s = BY_CODE.get(c)
            out[c] = None if s is None else {"kind": s.kind, "desc": s.desc, "basis": s.basis,
                                             "consequences": s.consequences()}
        return json.dumps(out, ensure_ascii=False)

    def try_layout(self, spec_json):
        spec, error = _parse_spec(spec_json)
        if error:
            return json.dumps({"ok": False, "spec_errors": error}, ensure_ascii=False)
        ev = L.evaluate(spec, self.views, self.year)
        self.run.tries.append({"spec": spec, "eval": ev})
        return json.dumps(ev, ensure_ascii=False)[:12000]


def _parse_spec(s):
    if not isinstance(s, str):
        return None, "spec_json에 배치표 JSON 문자열이 필요"
    try:
        v = json.loads(s)
    except (ValueError, RecursionError):
        return None, "JSON 파싱 실패"
    return v, None


def _output(resp):
    items = resp.get("output")
    if not isinstance(items, list) or not all(isinstance(o, dict) for o in items):
        raise ValueError("응답의 output 목록이 불완전함")
    calls, texts = [], []
    for o in items:
        if o.get("type") == "function_call":
            if not all(isinstance(o.get(k), str) and o[k].strip() for k in ("name", "call_id")):
                raise ValueError("도구 이름 또는 호출 ID 누락")
            calls.append(o)
        elif o.get("type") == "message":
            content = o.get("content")
            if isinstance(content, list):
                texts.extend(c["text"] for c in content if isinstance(c, dict)
                             and c.get("type") == "output_text" and isinstance(c.get("text"), str))
    if len({c["call_id"] for c in calls}) != len(calls):
        raise ValueError("도구 호출 ID 중복")
    if sum(c["name"] == "submit_layout" for c in calls) > 1:
        raise ValueError("한 응답에서 배치표를 여러 번 제출함")
    return calls, texts


def run_agent(path: str, year: int = 2026, transport=None, cfg=None) -> Run:
    """ReAct 루프. transport(body) → 응답 dict (테스트·재생용으로 바꿔 끼울 수 있다)."""
    import os
    cfg = cfg or config.load()
    transport = transport or config.transport(cfg)
    run = Run(os.path.basename(path), cfg.model)
    tools = Tools(path, run, year)
    tdefs = [{"type": "function", "strict": True, **t} for t in TOOLS]
    pending = [{"role": "user", "content": f"파일 '{run.file}'의 직원 표 배치표를 찾아 submit_layout으로 내 줘."}]
    prev = None
    t0 = time.time()
    while True:
        if run.turns >= cfg.max_turns:
            run.stop = "상한: 모델 호출 횟수"
            break
        if run.tokens_in + run.tokens_out >= cfg.max_tokens:
            run.stop = "상한: 누적 토큰"
            break
        body = {"model": cfg.model, "input": pending, "tools": tdefs, "reasoning": {"effort": cfg.effort},
                "max_output_tokens": cfg.max_output_tokens}
        if prev:
            body["previous_response_id"] = prev
        else:
            body["instructions"] = _system()
        try:
            resp = transport(body)
        except Exception as e:
            if isinstance(e, config.ProviderBusy):
                run.retry_after = e.seconds
            run.stop = f"호출 실패: {type(e).__name__}: {str(e)[:200]}"
            break
        run.turns += 1
        try:
            run.count_usage(resp)
            calls, texts = _output(resp)
        except ValueError as e:
            run.stop = f"호출 실패: {e}"
            break
        prev = resp.get("id")
        if texts:
            run.trace.append({"turn": run.turns, "say": " ".join(texts)[:2000]})
        if not calls:
            run.stop = "모델이 도구 없이 끝냄"
            break
        pending = []
        submitted = False
        for fc in calls:
            run.tool_calls += 1
            name = fc.get("name")
            args, error = _parse_spec(fc.get("arguments"))
            if error or not isinstance(args, dict):
                args = {}
                out = "도구 인자는 JSON 객체여야 한다. 형식을 고쳐서 다시 호출하라."
            elif run.tool_calls > cfg.max_tools and name != "submit_layout":
                out = "도구 호출 상한에 닿았다. 지금까지의 최선 배치표를 submit_layout으로 내라."
            elif name == "render_page":
                if type(args.get("page")) is not int or args["page"] < 1:
                    out = "쪽 번호는 1 이상 정수로 지정하라."
                elif run.images >= cfg.max_images:
                    out = "이미지 상한에 닿았다. show_view를 써라."
                else:
                    try:
                        b64 = V.render_page(path, args["page"])
                    except (ValueError, OSError, RuntimeError):
                        b64 = None
                    if b64 is None:
                        out = "이 파일은 PDF가 아니거나 없는 쪽이다."
                    else:
                        run.images += 1
                        out = f"{args.get('page')}쪽 이미지를 다음 메시지로 붙였다."
                        pending.append({"type": "function_call_output", "call_id": fc["call_id"], "output": out})
                        pending.append({"role": "user", "content": [
                            {"type": "input_text", "text": f"{args.get('page')}쪽 이미지 (구조 참고용)"},
                            {"type": "input_image", "image_url": f"data:image/png;base64,{b64}"}]})
                        run.trace.append({"turn": run.turns, "tool": name, "args": args, "out": out})
                        continue
            elif name == "submit_layout":
                spec, err = _parse_spec(args.get("spec_json"))
                run.reason = str(args.get("reason", ""))[:500]
                ev = None if err or spec is None else L.evaluate(spec, tools.views, year)
                if err:
                    out = err
                elif spec is not None and (not ev.get("ok") or not ev.get("n")):
                    # 형식 오류·0명 배치표는 받지 않는다 (6차 실측: 검사 실패한 배치표를 그대로 제출 → 0명)
                    out = "제출 거절 — 고쳐서 다시 내라: " + (ev.get("spec_errors") or "적용하면 직원 0명")
                    run.tries.append({"spec": spec, "eval": ev})
                else:
                    submitted = True
                    run.final_spec = spec
                    out = "받음"
            elif name in TOOL_NAMES:
                try:
                    out = getattr(tools, name)(**args)
                except Exception as e:
                    out = f"도구 오류: {type(e).__name__}: {e}"
            else:
                out = f"없는 도구: {name}"
            run.trace.append({"turn": run.turns, "tool": name, "args": args, "out": str(out)[:3000]})
            pending.append({"type": "function_call_output", "call_id": fc["call_id"], "output": str(out)})
        if submitted:
            run.stop = "제출"
            break
        if not isinstance(prev, str) or not prev.strip():
            run.stop = "호출 실패: 응답 ID 누락"
            break
    # 최종: 제출한 배치표를 다시 평가 (제출이 없으면 시도 중 최선)
    if run.final_spec is None and run.stop != "제출":
        b = run.best()
        if b:
            run.final_spec = b["spec"]
            run.recovered = True
            run.stop += " → 시도 중 최선 사용"
    if run.final_spec:
        run.final_eval = L.evaluate(run.final_spec, tools.views, year)
        # 제출 직전 열을 잃거나 시작 행을 잘못 옮긴 경우, 이미 시험한 더 온전한 후보를 보존한다.
        # 동점이면 모델이 항목명 등을 수정한 최종안을 존중한다.
        best = run.best()
        if (best and rank(best["eval"]) > rank(run.final_eval)
                and not best["eval"].get("errors") and not best["eval"].get("unread_money_rows")):
            run.final_spec, run.final_eval = best["spec"], best["eval"]
            run.stop += " → 검산이 더 나은 시도 사용"
    run.seconds = time.time() - t0
    return run
