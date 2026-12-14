"""탈부착 LLM 보조 (docs/22) — 네트워크 없이 도는 테스트.

1. 끔: 파이프라인이 llm.assist를 import하지 않는다.
2. 켬 + 규칙 엔진이 읽은 파일: 모델을 한 번도 부르지 않고 결과가 끔과 똑같다 (개선만, 회귀 없음).
3. 배치표 실행기: 회사A(4행 1인 PDF) 9명, 금액은 전부 원본 셀 출처, 헤더 덮어쓰기는 끝나면 비워짐.
4. 형식 검사: 정산 열·같은 표준명 중복을 되돌려 줌.
5. 에이전트: 각본 응답(가짜 전송)으로 루프·상한·기록·캐시.
"""
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from jober_payroll import headers as H
from jober_payroll.llm import assist as A, config as C, layout as L, views as V

HERE = os.path.dirname(__file__)
ROOT = os.path.join(HERE, "..")
RAW = os.path.join(ROOT, "data", "raw")
CASE_A = os.environ.get("JOBER_TEST_CASE_A") or os.path.join(ROOT, "data", "llm_cases", "회사A_2026-11_급상여대장.pdf")
SPEC_A = os.path.join(HERE, "data", "llm", "caseA_spec.json")
need_a = pytest.mark.skipif(not os.path.isfile(CASE_A), reason="회사A 없음")


def _spec():
    return json.load(open(SPEC_A, encoding="utf-8"))


def test_parallel_layouts_and_nested_failure_do_not_change_other_headers():
    entered, release = Event(), Event()

    def parse():
        with L.header_overrides({"Z31": (H.DED, "소득세")}):
            entered.set()
            assert release.wait(5)
            return H.lookup("Z31")

    with ThreadPoolExecutor(max_workers=1) as pool:
        with L.header_overrides({"Z31": (H.PAY, "식대")}):
            other = pool.submit(parse)
            try:
                assert entered.wait(5)
                before = H.lookup("Z31")
                with pytest.raises(ValueError), L.header_overrides({"Z31": (H.PAY, "기본급")}):
                    assert H.lookup("Z31") == (H.PAY, "기본급")
                    raise ValueError
                after = H.lookup("Z31")
            finally:
                release.set()
            assert other.result() == (H.DED, "소득세")
    assert before == after == (H.PAY, "식대")
    assert H.lookup("Z31") is None


def _sig(results):
    from jober_payroll.pipeline import record_to_dict
    return [json.dumps(record_to_dict(r), ensure_ascii=False, sort_keys=True, default=str)
            for res in results for r in res.records]


def test_off_does_not_import_assist(monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.delitem(sys.modules, "jober_payroll.llm.assist", raising=False)
    from jober_payroll.pipeline import process_file
    f = sorted(os.listdir(RAW))[0]
    process_file(os.path.join(RAW, f))
    assert "jober_payroll.llm.assist" not in sys.modules


@pytest.mark.skipif(not os.path.isdir(RAW), reason="data/raw 없음")
def test_on_is_identical_for_files_rules_already_read(monkeypatch):
    from jober_payroll.pipeline import process_folder
    monkeypatch.setenv("JOBER_LLM", "0")
    off = _sig(process_folder(RAW))
    calls = []
    monkeypatch.setenv("JOBER_LLM", "1")
    monkeypatch.setattr(C, "transport", lambda cfg: (lambda body: calls.append(body) or (_ for _ in ()).throw(AssertionError("호출됨"))))
    on = _sig(process_folder(RAW))
    assert calls == []
    assert on == off


@need_a
def test_rules_alone_read_zero_on_case_a():
    from jober_payroll.extract import extract_file
    assert extract_file(CASE_A).records == []


@need_a
def test_layout_spec_reads_case_a_from_source_cells():
    from jober_payroll.verify import verify_all
    from jober_payroll.review import original_window
    views = V.views(CASE_A)
    ap = L.apply(_spec(), views)
    verify_all(ap.records)
    assert len(ap.records) == 9
    assert all(r.checks and all(c.ok for c in r.checks) for r in ap.records)
    assert H._OVERRIDE.get() is None              # 덮어쓰기는 블록 밖으로 새지 않는다
    for r in ap.records:
        window = original_window(CASE_A, r, ap.tables)
        assert window and window["sheet"] == r.row_source.sheet
        for it in r.items:
            src = it.amount.source
            cell = views[f"pdftable:p{src.page}:t0"].cell(src.row, src.col)
            assert cell is not None and cell.value == src.raw_text   # 금액은 원본 칸 글자에서
            assert window["positions"][src] == f"cell-{src.row}-{src.col}"
    kim = next(r for r in ap.records if r.employee.name == "김가타")
    assert kim.employee.emp_no == "9000009" and kim.period == "2026-11"
    std = {i.name_raw: i.name_std for i in kim.items}
    assert std.get("건강보험(정산)") in (None, "건강보험정산")


@need_a
def test_validate_rejects_settlement_and_duplicate_std():
    views = V.views(CASE_A)
    bad = _spec()
    for f in bad["fields"]:
        if f["label"] == "건강보험(정산)":
            f["std"] = "건강보험"
    errs = L.validate(bad, views)
    assert any("정산 열" in e for e in errs)
    assert any("여러 칸" in e for e in errs)
    assert L.validate(_spec(), views) == []
    assert any("성명" in e for e in L.validate({**_spec(), "fields": [f for f in _spec()["fields"] if f.get("std") != "성명"]}, views))


def _fc(name, args, i):
    return {"type": "function_call", "name": name, "arguments": json.dumps(args, ensure_ascii=False), "call_id": f"c{i}"}


def _resp(i, *calls):
    return {"id": f"r{i}", "output": list(calls), "usage": {"input_tokens": 100, "output_tokens": 10}}


@need_a
def test_agent_scripted_run_adds_records_logs_and_caches(tmp_path, monkeypatch):
    from jober_payroll.extract import extract_file
    spec = json.dumps(_spec(), ensure_ascii=False)
    script = iter([
        _resp(1, _fc("list_views", {}, 1)),
        _resp(2, _fc("show_view", {"view": "pdftable:p1:t0", "r0": 1, "r1": 10, "c0": 1, "c1": 13}, 2)),
        _resp(3, _fc("try_layout", {"spec_json": spec}, 3)),
        _resp(4, _fc("submit_layout", {"spec_json": spec, "reason": "검산 통과"}, 4)),
    ])
    sent = []
    monkeypatch.setattr(A, "CACHE_DIR", str(tmp_path / "cache"))
    cfg = C.Config(cache=True, mode="react")
    res = extract_file(CASE_A)
    s = A.assist(CASE_A, res, transport=lambda b: sent.append(b) or next(script), cfg=cfg, log_dir=str(tmp_path / "runs"))
    assert s["source"] == "모델" and s["added"] == 9 and s["turns"] == 4 and s["stop"] == "react: 제출" and s["mode"] == "react"
    assert len(res.records) == 9 and all(A.TRUST_Q in r.questions for r in res.records)   # 기본: 사람 한 번 확인
    assert "instructions" in sent[0] and sent[1]["previous_response_id"] == "r1"
    assert os.path.isfile(tmp_path / "runs" / "runs.jsonl")
    assert len(os.listdir(tmp_path / "cache")) == 1
    # 같은 양식 두 번째: 캐시 → 모델 호출 0
    res2 = extract_file(CASE_A)
    s2 = A.assist(CASE_A, res2, transport=lambda b: (_ for _ in ()).throw(AssertionError("호출됨")), cfg=cfg,
                  log_dir=str(tmp_path / "runs"))
    assert s2["source"] == "캐시" and s2["added"] == 9


@need_a
def test_agent_stops_at_turn_cap(tmp_path):
    from jober_payroll.llm.agent import run_agent
    n = iter(range(100))
    loop = lambda b: (lambda i: _resp(i, _fc("list_views", {}, i)))(next(n))
    run = run_agent(CASE_A, transport=loop, cfg=C.Config(max_turns=3))
    assert run.turns == 3 and run.stop.startswith("상한")
    assert run.final_spec is None


@need_a
def test_trust_flag_lets_rules_judge(tmp_path, monkeypatch):
    from jober_payroll.extract import extract_file
    spec = json.dumps(_spec(), ensure_ascii=False)
    script = iter([_resp(1, _fc("submit_layout", {"spec_json": spec, "reason": "x"}, 1))])
    res = extract_file(CASE_A)
    A.assist(CASE_A, res, transport=lambda b: next(script), cfg=C.Config(trust=True, cache=False, mode="react"),
             log_dir=str(tmp_path))
    assert res.records and not any(A.TRUST_Q in r.questions for r in res.records)


def test_header_override_context_restores():
    assert H.lookup("Retention") is None
    with L.header_overrides({"Retention": (H.PAY, "기타지급")}):
        assert H.lookup("Retention") == (H.PAY, "기타지급") and H.how("Retention") == "배치표"
    assert H.lookup("Retention") is None and H._OVERRIDE.get() is None


def test_three_row_block_is_held_not_wrongly_confirmed(tmp_path):
    """docs/22 §6: 3행 블록을 2행1인으로 읽어 공제 줄을 놓치고 틀린 확정하던 구멍 → 전원 보류 + '구조 의심' 트리거."""
    from jober_payroll.llm.challenge import make, score, truth
    from jober_payroll.stress import _read
    path = next(p for p, d in make(str(tmp_path)) if d.startswith("C1"))
    res = _read(path)
    sc = score(res, truth())
    assert sc["n"] == 5 and sc["틀린확정"] == 0 and sc["확정"] == 0
    from jober_payroll.extract import extract_file
    assert A.trigger(extract_file(path)) == "구조 의심"


def test_challenge_cases_rules_cannot_read(tmp_path):
    from jober_payroll.extract import extract_file
    from jober_payroll.llm.challenge import make
    for p, d in make(str(tmp_path)):
        if d[:2] in ("C2", "C3", "C4"):
            assert A.trigger(extract_file(p)) == "0명", d


@need_a
def test_submit_rejects_invalid_spec_then_accepts_fixed():
    from jober_payroll.llm.agent import run_agent
    good = json.dumps(_spec(), ensure_ascii=False)
    bad = json.dumps({**_spec(), "block_height": 0}, ensure_ascii=False)
    script = iter([_resp(1, _fc("submit_layout", {"spec_json": bad, "reason": "x"}, 1)),
                   _resp(2, _fc("submit_layout", {"spec_json": good, "reason": "y"}, 2))])
    run = run_agent(CASE_A, transport=lambda b: next(script), cfg=C.Config())
    assert run.turns == 2 and run.stop == "제출" and run.final_eval["n"] == 9
    assert "제출 거절" in run.trace[0]["out"]


# ───────────────────────── Decisions API 하네스 (docs/23)

def _decisions_script(spec, view="pdftable:p1:t0", h=4, top=6):
    """각본: 구조 요청엔 (보기·높이·시작 행), 칸 요청엔 배치표 정답대로 객관식 답."""
    from jober_payroll.llm.decide import _vname
    want = {(f["dr"], f["c"]): (f"id:{f['std']}" if f["role"] == "id" else
                                 f"{f['role']}:{f.get('std') or '?'}" if f["role"] in ("pay", "ded") else f["role"])
            for f in spec["fields"]}

    def fake(body):
        ans = []
        for q in body["questions"]:
            n = q["name"]
            if n == "view":
                v = view
            elif n.startswith("h__"):
                v = str(h)
            elif n.startswith("r__"):
                v = str(top)
            else:
                _, dr, c = n.split("_")
                v = want.get((int(dr), int(c)), "ignore")
            ans.append({"type": "choice", "name": n, "choice": v, "probabilities": [{"value": v, "probability": 0.9}],
                        "confidence": 0.9})
        return {"answers": ans, "usage": {"input_tokens": 1000, "output_tokens": 0}}
    return fake


@need_a
def test_decisions_mode_builds_spec_from_choices(tmp_path, monkeypatch):
    from jober_payroll.extract import extract_file
    monkeypatch.setattr(A, "CACHE_DIR", str(tmp_path / "cache"))
    res = extract_file(CASE_A)
    s = A.assist(CASE_A, res, transport={"decisions": _decisions_script(_spec()),
                                         "responses": lambda b: (_ for _ in ()).throw(AssertionError("react 호출됨"))},
                 cfg=C.Config(mode="cascade", cache=False), log_dir=str(tmp_path))
    assert s["solved_by"] == "decisions" and s["added"] == 9 and s["sums_ok"] == 9 and s["turns"] == 2


@need_a
def test_cascade_falls_back_to_react_when_decisions_fail(tmp_path):
    from jober_payroll.extract import extract_file
    spec = json.dumps(_spec(), ensure_ascii=False)
    script = iter([_resp(1, _fc("submit_layout", {"spec_json": spec, "reason": "x"}, 1))])
    bad = lambda body: {"answers": [], "usage": {"input_tokens": 10}}   # 아무 답도 없음 → 실패
    res = extract_file(CASE_A)
    s = A.assist(CASE_A, res, transport={"decisions": bad, "responses": lambda b: next(script)},
                 cfg=C.Config(mode="cascade", cache=False), log_dir=str(tmp_path))
    assert s["solved_by"] == "react" and s["added"] == 9 and s["stop"].startswith("decisions:")


def test_tidy_keeps_one_name_and_exact_label_wins():
    from jober_payroll.llm.decide import _tidy
    fields = [{"dr": 0, "c": 1, "label": "직무수당", "role": "pay", "std": "직책수당"},
              {"dr": 0, "c": 2, "label": "직책수당", "role": "pay", "std": "직책수당"},
              {"dr": 0, "c": 3, "label": "건강보험(정산)", "role": "ded", "std": "건강보험"},
              {"dr": 0, "c": 4, "label": "성명", "role": "id", "std": "성명"},
              {"dr": 0, "c": 5, "label": "이름2", "role": "id", "std": "성명"}]
    probs = {(0, 1): 0.9, (0, 2): 0.6, (0, 3): 0.8, (0, 4): 0.9, (0, 5): 0.5}
    ans = {"c_0_4": {"probabilities": [{"value": "id:성명", "probability": 0.9}]},
           "c_0_5": {"probabilities": [{"value": "id:성명", "probability": 0.5}]}}
    _tidy(fields, probs, ans)
    assert fields[0]["std"] is None and fields[1]["std"] == "직책수당"
    assert fields[2]["std"] is None
    assert [f["c"] for f in fields if f.get("std") == "성명"] == [4]
