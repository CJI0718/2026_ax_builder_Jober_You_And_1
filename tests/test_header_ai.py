"""AI 헤더 후보 자리: 기본 꺼짐 · 밖으로 나가는 내용 · 후보 합치기 · 평가 기준선.

실제 Claude 호출은 하지 않는다. _call_claude를 가짜 함수로 바꿔서 요청 내용(payload)을 잡아 본다.
"""
import csv
import io
import json
import os

import pytest

from jober_payroll import eval_headers as EV
from jober_payroll import header_ai
from jober_payroll.grid import read_text
from jober_payroll.pipeline import finish, process_file
from jober_payroll.suggest import candidates_for

SRC = os.path.join(os.path.dirname(__file__), "..", "data", "raw", "카페소라결_급여대장_2026-11.csv")
pytestmark = pytest.mark.skipif(not os.path.isfile(SRC), reason="data/raw 없음")


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    header_ai.clear_cache()
    monkeypatch.delenv("JOBER_AI_HEADERS", raising=False)
    yield
    header_ai.clear_cache()


def _variant(tmp_path, old, new):
    text, _ = read_text(SRC)
    rows = list(csv.reader(io.StringIO(text)))
    p = os.path.join(str(tmp_path), "카페소라결_급여대장_2026-11_ai.csv")
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([rows[0], [new if x == old else x for x in rows[1]]] + rows[2:])
    res = process_file(p)
    finish([res])
    return res, rows


def test_off_by_default_makes_no_call(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(header_ai, "_call_claude", lambda p: called.append(p) or {"results": []})
    res, _ = _variant(tmp_path, "식대", "중식대")
    for r in res.records:
        for e in candidates_for(r).values():
            assert not any(t == "AI" for c in e["cands"] for t, _ in c["reasons"])
    assert called == []


def test_payload_has_headers_only(tmp_path, monkeypatch):
    """밖으로 나가는 내용에 이름·생년월일·금액·사업장명·파일명이 없어야 한다."""
    sent = []

    def fake(payload):
        sent.append(payload)
        return {"results": [{"header": h, "candidates": [{"code": "연장근로수당", "reason": "시간외 = 소정근로 초과"}]}
                            for h in payload["unknown_headers"]]}

    monkeypatch.setenv("JOBER_AI_HEADERS", "1")
    monkeypatch.setattr(header_ai, "_call_claude", fake)
    res, rows = _variant(tmp_path, "연장 수당", "시간외수당")
    for r in res.records:
        candidates_for(r)
    assert sent, "AI 자리가 호출되지 않음"
    blob = json.dumps(sent, ensure_ascii=False)
    for row in rows[2:]:
        if row[0] == "합계":
            continue
        assert row[0] not in blob and row[1] not in blob            # 성명, 생년월일
        for cell in row[8:]:
            if cell.replace(",", "").isdigit() and len(cell.replace(",", "")) >= 4:
                assert cell not in blob and cell.replace(",", "") not in blob  # 금액
    assert "카페소라결" not in blob and ".csv" not in blob
    assert sent[0]["unknown_headers"] == ["시간외수당"]


def test_ai_reason_is_added_but_never_preselects_alone(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBER_AI_HEADERS", "1")
    monkeypatch.setattr(header_ai, "_call_claude", lambda p: {"results": [
        {"header": "점심값", "candidates": [{"code": "식대", "reason": "점심 식사 비용"}, {"code": "없는코드", "reason": "x"}]}]})
    res, _ = _variant(tmp_path, "식대", "점심값")
    r = next(r for r in res.records if r.employee.name == "하현빈")
    (entry,) = candidates_for(r).values()
    top = entry["cands"][0]
    assert top["code"] == "식대" and [t for t, _ in top["reasons"]] == ["AI"]
    assert not top["number"]                       # 화면에서 미리 선택되지 않음
    assert all(c["code"] != "없는코드" for c in entry["cands"])


def test_ai_failure_falls_back_quietly(tmp_path, monkeypatch):
    def boom(p):
        raise TimeoutError("network")
    monkeypatch.setenv("JOBER_AI_HEADERS", "1")
    monkeypatch.setattr(header_ai, "_call_claude", boom)
    res, _ = _variant(tmp_path, "연장 수당", "시간외수당")
    r = next(r for r in res.records if r.employee.name == "하현빈")
    (entry,) = candidates_for(r).values()
    assert entry["cands"][0]["code"] == "연장근로수당" and entry["cands"][0]["number"]


def test_schema_limits_codes_to_pay_items():
    enum = header_ai._schema()["properties"]["results"]["items"]["properties"]["candidates"]["items"]["properties"]["code"]["enum"]
    assert "기본급" in enum and "기타지급" in enum and "국민연금" not in enum


# ── 평가

def test_eval_set_is_unseen_by_dictionary():
    from jober_payroll.headers import lookup
    items = EV.load_set()
    assert len(items) >= 60
    assert not [x["header"] for x in items if lookup(x["header"])]


def test_word_baseline_is_locked():
    """낱말 방식 기준선 (2026-11-24, 연차 분리 후): top3 59/69, 기타지급 6/6 안전. 낱말 목록을 바꾸면 이 숫자와 평가 세트를 함께 다시 본다."""
    items = EV.load_set()
    s = EV.score(items, EV.rank_words(items))
    assert (s["top3"], s["구체 항목 수"], s["기타지급에서 엉뚱한 1순위 안 냄"], s["기타지급 수"]) == (59, 69, 6, 6)
    assert s["top1"] == 59  # 낱말이 맞힌 건 전부 1순위 (틀린 1순위 0)


def test_combined_ranking_with_fake_ai():
    items = EV.load_set()
    fake = {x["header"]: [x["std"]] for x in items}        # 다 맞히는 가짜 AI
    words = EV.rank_words(items)
    s = EV.score(items, EV.rank_combined(words, fake))
    assert s["top3"] == s["구체 항목 수"]
