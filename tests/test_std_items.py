"""표준 항목 schema (1단계 임금명세서) + 처음 보는 지급 항목 후보 → 담당자 선택 → 위임 규칙.

흐름: 산술로 '지급 항목'까지만 안 열 → 후보(숫자 근거·글자 근거) → 담당자가 고름 → 다음 달부터 규칙으로 자동.
규칙이 있어도 그 달 합계 검산이 맞아야만 붙는다. 조치는 임시 폴더 Store에만 쓴다.
"""
import csv
import io
import os

import pytest

from jober_payroll import headers as H
from jober_payroll.grid import read_text
from jober_payroll.pipeline import finish, process_file
from jober_payroll.review import Store, classify
from jober_payroll.schema import Status
from jober_payroll.std_items import BY_CODE, ITEMS
from jober_payroll.suggest import candidates_for

SRC = os.path.join(os.path.dirname(__file__), "..", "data", "raw", "카페소라결_급여대장_2026-11.csv")
pytestmark = pytest.mark.skipif(not os.path.isfile(SRC), reason="data/raw 없음")


# ── schema 자체

def test_every_dictionary_std_name_is_in_schema():
    names = {std for role, std in H._SYN.values() if role in (H.PAY, H.DED)}
    missing = names - set(BY_CODE) - {"강사료"}  # 강사료 = 사업소득, 임금명세서 대상 아님
    assert not missing, missing


def test_flags_that_change_checks_have_legal_basis():
    for s in ITEMS:
        if s.calc_needed or s.irregular or s.statutory:
            assert s.basis, f"{s.code}: 성격 표시의 근거가 비어 있음"
        assert s.desc and s.kind in ("지급", "공제") and s.domain == "임금명세서"


def test_existing_checks_read_groups_from_schema():
    from jober_payroll.verify import VARIABLE_ITEMS
    assert VARIABLE_ITEMS == {"연장근로수당", "야간근로수당", "휴일근로수당", "주휴수당", "일급", "연차미사용수당"}
    assert H.FIXED_ALLOWANCES == ("직책수당", "식대", "자가운전보조금")


# ── 변형 파일 도우미

@pytest.fixture(scope="module")
def base():
    text, _ = read_text(SRC)
    rows = list(csv.reader(io.StringIO(text)))
    return rows[0], rows[1], rows[2:]


def _make(tmp, base, old, new, title=None, fname="카페소라결_급여대장_2026-11_v.csv", body=None):
    t, h, b = base
    p = os.path.join(tmp, fname)
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([title or t, [new if x == old else x for x in h]] + (body or b))
    return p


def _run(path, store=None):
    res = process_file(path, store)
    finish([res], store)
    return {r.employee.name: r for r in res.records}


def _top(rec):
    (entry,) = candidates_for(rec).values()
    return entry["cands"]


# ── 후보와 이유

def test_monthly_fixed_pay_suggests_base_with_number_reason(tmp_path, base):
    recs = _run(_make(str(tmp_path), base, "기본급", "월정급"))
    for name in ("하현빈", "박나우"):  # 월급제: 연장수당 통상시급 재현 / 시급제: 시급 × 근로시간 재현
        c = _top(recs[name])
        assert c[0]["code"] == "기본급" and c[0]["number"]
    assert "연장 수당" in _top(recs["하현빈"])[0]["reasons"][0][1]


def test_overtime_and_weekly_holiday_suggest_by_numbers(tmp_path, base):
    r = _run(_make(str(tmp_path), base, "연장 수당", "시간외수당"))["하현빈"]
    c = _top(r)
    assert c[0]["code"] == "연장근로수당" and c[0]["number"] and "× 8시간 × 1.5" in c[0]["reasons"][0][1]
    r = _run(_make(str(tmp_path), base, "주휴 수당", "주휴일수당"))["박나우"]
    assert _top(r)[0]["code"] == "주휴수당" and _top(r)[0]["number"]


def test_word_only_candidate_is_not_preselected(tmp_path, base):
    r = _run(_make(str(tmp_path), base, "식대", "중식대"))["하현빈"]
    c = _top(r)
    assert c[0]["code"] == "식대" and not c[0]["number"]  # 화면에서 미리 선택하지 않음


def test_question_kind_is_item_std(tmp_path, base):
    r = _run(_make(str(tmp_path), base, "연장 수당", "시간외수당"))["하현빈"]
    assert any(classify(q).code == "inferred_pay" and classify(q).form == "item_std" for q in r.questions)


# ── 선택 → 위임 규칙 → 다음 달

def _rule(store, rec, raw, std):
    store.add_rule("column_std", {"workplace": rec.workplace, "kind": "지급", "header": H.norm(raw), "raw": raw, "std": std},
                   "담당자", "후보 선택", {"record_id": rec.record_id})


def test_choice_reruns_checks_and_next_month_is_automatic(tmp_path, base):
    store = Store(str(tmp_path / "review"))
    p11 = _make(str(tmp_path), base, "연장 수당", "시간외수당")
    r = _run(p11, store)["하현빈"]
    assert r.status == Status.REVIEW
    _rule(store, r, "시간외수당", "연장근로수당")
    r = _run(p11, store)["하현빈"]
    assert r.status == Status.CONFIRMED and r.confirmed_by == "담당자 확인"
    ot = next(i for i in r.items if i.name_raw == "시간외수당")
    assert ot.name_std == "연장근로수당" and "× 1.5" in ot.calc_basis  # 고른 결과로 계산방법 검사가 다시 돎
    # 다음 달 파일 (같은 사업장·같은 헤더) → 묻지 않고 규칙으로 확정
    t12 = [base[0][0].replace("귀속 2026-11", "귀속 2026-12").replace("지급일 2026-11-25", "지급일 2026-12-25")]
    p12 = _make(str(tmp_path), base, "연장 수당", "시간외수당", title=t12, fname="카페소라결_급여대장_2026-12.csv")
    r12 = _run(p12, store)["하현빈"]
    assert r12.period == "2026-12" and r12.status == Status.CONFIRMED and r12.confirmed_by == "위임 규칙"


def test_rule_does_not_cross_workplaces(tmp_path, base):
    store = Store(str(tmp_path / "review"))
    r = _run(_make(str(tmp_path), base, "연장 수당", "시간외수당"), store)["하현빈"]
    _rule(store, r, "시간외수당", "연장근로수당")
    other = _make(str(tmp_path), base, "연장 수당", "시간외수당", fname="바람결카페_급여대장_2026-11.csv")
    r2 = _run(other, store)["하현빈"]
    assert r2.workplace != r.workplace and r2.status == Status.REVIEW and not r2.delegated


# ── 연차: 고정(정액 선지급) / 미사용(일수 연동 → 계산방법 필요)

def _with_annual(tmp, base, header, value, days=None, fname="카페소라결_급여대장_2026-11_y.csv", title=None):
    """하현빈에게 연차 열(value원)을 더하고 지급계·실지급액도 같이 올린다. days가 있으면 미사용 일수 열도 넣는다.
    원본 합계 행도 같이 올린다 (안 올리면 합계 행 검산이 '빠진 금액'으로 보류한다)."""
    t, h, b = base
    gi, ni = h.index("지급액 계"), h.index("실수령액")
    h2 = h[:gi] + [header] + h[gi:]
    if days is not None:
        h2 = ["미사용연차일수"] + h2
    rows = []
    for r in b:
        add = r[0] in ("하현빈", "합계")
        r2 = [f"{int(x.replace(',', '')) + value:,}" if add and k in (gi, ni) else x for k, x in enumerate(r)]
        r2 = r2[:gi] + [f"{value:,}" if add else ""] + r2[gi:]
        if days is not None:
            r2 = [str(days) if r[0] == "하현빈" else ""] + r2
        rows.append(r2)
    p = os.path.join(tmp, fname)
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([title or t, h2] + rows)
    return p


def test_fixed_annual_header_confirms(tmp_path, base):
    r = _run(_with_annual(str(tmp_path), base, "고정연차", 100000))["하현빈"]
    i = next(i for i in r.items if i.name_raw == "고정연차")
    assert i.name_std == "연차수당" and r.status == Status.CONFIRMED


def test_ambiguous_annual_header_needs_calc_basis(tmp_path, base):
    r = _run(_with_annual(str(tmp_path), base, "연차수당", 335304))["하현빈"]
    assert next(i for i in r.items if i.name_raw == "연차수당").name_std == "연차미사용수당"
    assert r.status == Status.REVIEW
    assert any(classify(q).code == "annual_unused" for q in r.questions)


def test_unused_annual_reproduced_from_days(tmp_path, base):
    """통상시급 13,971 × 8시간 × 미사용 3일 = 335,304 → 계산방법 자동 기재, 확정."""
    r = _run(_with_annual(str(tmp_path), base, "연차수당", 335304, days=3))["하현빈"]
    i = next(i for i in r.items if i.name_raw == "연차수당")
    assert r.status == Status.CONFIRMED and "× 8시간(1일) × 미사용 3일" in i.calc_basis


def test_switch_to_fixed_annual_with_rule(tmp_path, base):
    store = Store(str(tmp_path / "review"))
    p = _with_annual(str(tmp_path), base, "연차수당", 100000)
    r = _run(p, store)["하현빈"]
    assert r.status == Status.REVIEW
    _rule(store, r, "연차수당", "연차수당")
    r = _run(p, store)["하현빈"]
    assert r.status == Status.CONFIRMED and next(i for i in r.items if i.name_raw == "연차수당").name_std == "연차수당"
    # 반대 방향(고정 → 미사용)이나 다른 항목으로는 바꿀 수 없다
    from jober_payroll.review import can_rechoose
    assert not can_rechoose("연차수당", "연차미사용수당") and not can_rechoose("기본급", "연차수당")


def test_two_unknown_items_get_separate_choices(tmp_path, base):
    """짝 추론 문장에는 상대 열 이름도 들어 있다 → 후보 화면·선택이 서로 섞이면 안 된다 (2026-11-25 수정)."""
    t, h, b = base
    p = os.path.join(str(tmp_path), "카페소라결_급여대장_2026-11_two.csv")
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([t, [{"기본급": "월정급", "식대": "중식대"}.get(x, x) for x in h]] + b)
    store = Store(str(tmp_path / "review"))
    r = _run(p, store)["하현빈"]
    entries = {e["raw"]: e for e in candidates_for(r).values()}
    assert set(entries) == {"월정급", "중식대"}
    assert entries["월정급"]["cands"][0]["code"] == "기본급" and entries["월정급"]["cands"][0]["number"]
    assert entries["중식대"]["cands"][0]["code"] == "식대" and not entries["중식대"]["cands"][0]["number"]
    _rule(store, r, "월정급", "기본급")
    r = _run(p, store)["하현빈"]
    left = [q for q in r.questions if "열 역할 추론" in q]
    assert len(left) == 1 and left[0].startswith("열 역할 추론: '중식대' →")   # 중식대 질문은 그대로 남음
    assert not any("재현하지 못함" in q for q in r.questions)                 # 기본급이 정해져 연장수당 산식이 맞음


def test_rule_stops_when_numbers_no_longer_fit(tmp_path, base):
    """다음 달 그 열의 금액이 지급총액과 안 맞으면(양식·계산이 바뀜) 규칙을 붙이지 않고 다시 묻는다."""
    store = Store(str(tmp_path / "review"))
    r = _run(_make(str(tmp_path), base, "연장 수당", "시간외수당"), store)["하현빈"]
    _rule(store, r, "시간외수당", "연장근로수당")
    h = base[1]
    ci = h.index("연장 수당")
    body = [row[:ci] + ["200,000"] + row[ci + 1:] if row[0] == "하현빈" else row for row in base[2]]
    r2 = _run(_make(str(tmp_path), base, "연장 수당", "시간외수당", body=body), store)["하현빈"]
    assert r2.status == Status.REVIEW and not r2.delegated
    assert not any(i.name_raw == "시간외수당" and i.name_std for i in r2.items)
