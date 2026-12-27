"""급여 데이터를 넣지 않고 사전 검토한 열 제목만으로 판독하는 합성 자료 실험."""

from jober_payroll.llm import assist, layout, titles as T, views
from jober_payroll.llm.titles import OPTIONS, TASK, VOCAB


def body(mode, model, titles):
    request = T.request(model, titles)
    if mode == "title_choices":
        return dict(model=model, state={"titles": titles}, questions={
            f"q{i}":dict(type="choice", instructions=f"{TASK} 분류할 열은 {label}", criteria=OPTIONS)
            for i,label in enumerate(titles)})
    if mode != "titles":
        raise ValueError("알 수 없는 시험")
    return request


def decode(resp, req, mode):
    if mode == "title_choices":
        from scripts.bench_gateway import answers
        result = [a["choice"] for a in answers(resp, req)["answers"]]
        if any(value not in OPTIONS for value in result):
            raise ValueError("잘못된 선택지")
        return result
    return T.decode(resp)


def solve(path, res, mode, trial, group):
    grids = views.views(str(path))
    bundle = T.prepare(grids)
    if not bundle:
        return dict(solved_by="local", turns=0, stop="허용 제목·구조 부족, 전송 생략")
    money = bundle[3]
    ep = "decisions" if mode == "title_choices" else "responses"
    titles = [label for _, label in money]
    req = body(mode, trial.ids[ep], titles)
    resp = trial.call(req, ep, group)
    try:
        picked = decode(resp, req, mode)
        spec = T.specification(bundle, picked)
        records = None
        if spec and assist._ok(layout.evaluate(spec, grids)):
            records = layout.apply(spec, grids).records
            for r in records:
                r.questions.append(assist.TRUST_Q)
    except (ValueError, KeyError, TypeError, layout.SpecError):
        records = None
    if records:
        res.records[:] = records
    return dict(solved_by=ep, turns=1, stop="원본 검토 대기" if records else "응답·항목·합계 확인 필요")
