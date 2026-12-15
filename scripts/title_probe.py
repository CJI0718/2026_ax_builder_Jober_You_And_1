"""급여 데이터를 넣지 않고 사전 검토한 열 제목만으로 판독하는 합성 자료 실험."""

from collections import Counter
import json
import re

from jober_payroll.llm import assist, decide, layout, views
from scripts.bench_live import ALIASES, EN, FRESH_EN, FRESH_KO, KO

# 허용 어휘만 고정한다. 입출력에 이름, 파일명, 시트명, 좌표, 날짜나 숫자 예시를 넣지 않는다.
VOCAB = frozenset([*ALIASES.values(), *EN.values(), *KO.values(),
                   *(label for titles in (FRESH_EN, FRESH_KO) for choices in titles.values() for label in choices)])
IDS = {"성명", "생년월일"}
OPTIONS = {c["value"]:c["description"] for c in decide._choices()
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
    if any(n != 1 for n in labels.values()) or not IDS <= labels.keys():
        return
    money, ids = [], []
    for c, label in pairs:
        cell = grid.cell(first-1, c)
        if cell.strike or cell.formula:
            return
        if label in IDS:
            ids.append(dict(label=label, std=label, c=c, dr=0, role="id"))
        elif label in VOCAB:
            money.append((c, label))
        else:
            m = re.fullmatch(r"(.+) \((누계|전월)\)", label)
            if not m or m[1] not in VOCAB or m[1] not in labels:
                return
    if not 5 <= len(money) <= 16:
        return
    return vid, first, ids, money


def body(mode, model, titles):
    if not 5 <= len(titles) <= 16 or len(set(titles)) != len(titles) or not set(titles) <= VOCAB:
        raise ValueError("검토된 합성 제목만 허용")
    if mode == "title_choices":
        return dict(model=model, state={"titles": titles}, questions={
            f"q{i}":dict(type="choice", instructions=f"{TASK} 분류할 열은 {label}", criteria=OPTIONS)
            for i,label in enumerate(titles)})
    if mode != "titles":
        raise ValueError("알 수 없는 시험")
    prompt = (TASK + " 주어진 각 열마다 선택지 키 하나씩 같은 순서로 담은 JSON 문자열 배열만 반환하세요. "
              "설명이나 마크다운은 붙이지 마세요. 선택지 " + json.dumps(OPTIONS,ensure_ascii=False))
    return dict(model=model, instructions=prompt, store=False, max_output_tokens=1800,
                input=json.dumps(titles,ensure_ascii=False))


def decode(resp, req, mode):
    if mode == "title_choices":
        from scripts.bench_gateway import answers
        items = answers(resp,req)["answers"]
        values = [a["choice"] for a in items]
    else:
        texts = [part["text"] for item in resp.get("output", []) if item["type"] == "message"
                 for part in item["content"] if part["type"] == "output_text"]
        if len(texts) != 1:
            raise ValueError("응답 누락")
        values = json.loads(texts[0])
    if not isinstance(values, list) or not all(isinstance(v, str) and v in OPTIONS for v in values):
        raise ValueError("잘못된 선택지")
    return values


def verified(fields, picked, vid, first, grids):
    if len(fields["money"]) != len(picked) or len(set(picked)) != len(picked):
        return
    if (not {"net", "gross", "dedtot"} <= set(picked)
            or {"pay:?", "ded:?", "unknown"} & set(picked)):
        return
    ids, money = fields["ids"], fields["money"]
    mapped = list(ids)
    for (c,label), choice in zip(money, picked):
        role, _, std = choice.partition(":")
        mapped.append(dict(label=label, c=c, dr=0, role=role, std=std or None))
    if not {"pay","ded"} <= {f["role"] for f in mapped}:
        return
    spec = dict(views=[vid], first_data_row=first, block_height=1, fields=mapped)
    if not assist._ok(layout.evaluate(spec, grids)):
        return
    records = layout.apply(spec, grids).records
    for r in records:
        r.questions.append(assist.TRUST_Q)
    return records


def solve(path, res, mode, trial, group):
    grids = views.views(str(path))
    bundle = prepare(grids)
    if not bundle:
        return dict(solved_by="local", turns=0, stop="허용 제목·구조 부족, 전송 생략")
    vid, first, ids, money = bundle
    ep = "decisions" if mode == "title_choices" else "responses"
    titles = [label for _, label in money]
    req = body(mode, trial.ids[ep], titles)
    resp = trial.call(req, ep, group)
    try:
        picked = decode(resp, req, mode)
        records = verified(dict(ids=ids, money=money), picked, vid, first, grids)
    except (ValueError, KeyError, TypeError, layout.SpecError):
        records = None
    if records:
        res.records[:] = records
    return dict(solved_by=ep, turns=1, stop="원본 검토 대기" if records else "응답·항목·합계 확인 필요")
