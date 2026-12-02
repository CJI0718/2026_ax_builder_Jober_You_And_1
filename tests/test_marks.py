"""엑셀이 이미 알려 주는 정보 (2026-12-02): 원본 수식 = 근거, 숨김·취소선·색 표시 = 묻기.

시험 파일은 tests/data/marks (python -m jober_payroll.make_fixtures --marks 로 한 번 만들어 둔 것,
엑셀로 저장해 수식 캐시값이 들어 있다). 금액은 카페소라결 배포 가상 데이터 5명 → 정답 = 카페소라결 csv를 읽은 결과.
"""
import glob
import os

import pytest

from jober_payroll.extract import _color_word, parse_row_formula
from jober_payroll.review import classify
from jober_payroll.schema import Status
from jober_payroll.stress import RAW, REPO, _key, _read, _sig

MARKS = os.path.join(REPO, "tests", "data", "marks")
pytestmark = pytest.mark.skipif(not os.path.isdir(MARKS) or not os.path.isdir(RAW), reason="시험 파일 없음")


@pytest.fixture(scope="module")
def truth():
    return {_key(r): _sig(r) for r in _read(os.path.join(RAW, "카페소라결_급여대장_2026-11.csv")).records}


def _run(tag, truth):
    recs = _read(glob.glob(os.path.join(MARKS, f"*_{tag}.xlsx"))[0]).records
    assert len(recs) == 5
    assert all(truth[_key(r)] == _sig(r) for r in recs), "값은 원본 그대로 읽어야 함"
    held = sorted(r.employee.name for r in recs if r.status != Status.CONFIRMED)
    return recs, held


def _kinds(recs, name):
    r = next(x for x in recs if x.employee.name == name)
    return {classify(q).code for q in r.questions}


# ── 원본 수식 = 근거

def test_formula_is_recorded_as_evidence(truth):
    recs, held = _run("M1_수식원본", truth)
    assert held == []
    assert all(any(n.startswith("원본 수식 근거: '지급액 계' = 기본급 + 주휴 수당 + 연장 수당 + 식대") for n in r.notes) for r in recs)


def test_formula_names_unknown_total_columns(truth):
    """'합산A·B·C'처럼 이름으로는 알 수 없는 합계 열 → 수식(=SUM(지급 항목), =A−B)이 역할을 말해 준다."""
    recs, held = _run("M2_합계이름모름", truth)
    assert held == []
    notes = recs[0].notes
    assert any("'합산A' → 지급총액 (원본 수식" in n for n in notes)
    assert any("'합산B' → 공제총액 (원본 수식" in n for n in notes)
    assert any("'합산C' → 실지급액 (원본 수식" in n for n in notes)


def test_typed_over_formula_is_held():
    """시급제 기본급은 =시급×시간인데 박나우만 1,400,000을 직접 입력 (지급액 계·실수령액 수식은 따라감 → 검산은 맞음).
    → 검산으로는 안 잡히는 손 수정이라 박나우만 보류. 월급제 하현빈의 기본급(시급 칸 빔)은 묻지 않는다."""
    recs = _read(glob.glob(os.path.join(MARKS, "*_M3_손입력.xlsx"))[0]).records
    assert sorted(r.employee.name for r in recs if r.status != Status.CONFIRMED) == ["박나우"]
    q = [q for q in next(r for r in recs if r.employee.name == "박나우").questions if classify(q).code == "formula_override"]
    assert q and "'기본급'" in q[0] and "*" in q[0]
    assert "formula_override" not in _kinds(recs, "하현빈")


def test_real_sample_hand_edit_is_explained():
    """배포 파일 '최종_수정2': 지급합계를 손으로 고친 두 사람 → 보류는 합계 차이 질문 하나로 두고,
    '수식대로면 얼마, 입력값 얼마'를 메모로 붙여 이유를 보여 준다 (메모 승인 흐름은 그대로)."""
    recs = _read(os.path.join(RAW, "책여울스터디카페_급여대장_11월_최종_수정2.xlsx")).records
    r = next(x for x in recs if x.employee.name == "조상은")
    assert not any(classify(q).code == "formula_override" for q in r.questions)
    assert any("수식대로면 2,610,000원, 입력값 2,810,000원 (차이 200,000원)" in n for n in r.notes)
    assert any("수식대로면" in n for n in next(x for x in recs if x.employee.name == "신하림").notes)


# ── 숨김·취소선·색 표시 = 조용히 넣거나 빼지 않고 묻는다

def test_hidden_row_is_asked(truth):
    recs, held = _run("M4_숨김행", truth)
    assert held == ["윤동우"] and "hidden_row" in _kinds(recs, "윤동우")


def test_strikethrough_row_is_asked(truth):
    recs, held = _run("M5_취소선", truth)
    assert held == ["김영우"] and "strike" in _kinds(recs, "김영우")


def test_colored_cell_is_asked(truth):
    recs, held = _run("M6_색표시", truth)
    assert held == ["박나우"] and "color_mark" in _kinds(recs, "박나우")
    q = next(q for q in recs[1].questions if classify(q).code == "color_mark")
    assert "'기본급'(빨간 글씨·노란 칸)" in q


def test_hidden_column_amount_is_asked(truth):
    """숨긴 '식대' 열: 식대가 있는 3명만 묻는다 (0원인 사람은 영향 없음)."""
    recs, held = _run("M7_숨김열", truth)
    assert held == ["박나우", "윤동우", "하현빈"]
    assert all("hidden_col" in _kinds(recs, n) for n in held)


def test_samples_have_no_false_marks():
    """배포 엑셀(헤더 회색 배경 등 꾸밈만 있음)에는 숨김·취소선·색 질문이 하나도 없어야 한다."""
    codes = {classify(q).code for p in glob.glob(os.path.join(RAW, "*.xlsx"))
             for r in _read(p).records for q in r.questions}
    assert not codes & {"hidden_row", "hidden_col", "strike", "color_mark"}


# ── 부품

@pytest.mark.parametrize("f,row,want", [
    ("=SUM(K5:P5)", 5, ({11, 12, 13, 14, 15, 16}, set())),
    ("=J5-Q5", 5, ({10}, {17})),
    ("=$H$6+I6", 6, ({8, 9}, set())),
    ("=SUM(K5:L5)+M5", 5, ({11, 12, 13}, set())),
    ("=SUM(B6:B11)", 12, None),        # 다른 행 (세로 합계)
    ("=K5*0.045", 5, None),            # 곱셈·상수
    ("='근태'!C5", 5, None),           # 다른 시트
])
def test_parse_row_formula(f, row, want):
    assert parse_row_formula(f, row) == want


def test_color_words():
    assert _color_word("rgb:FFFF0000") == "빨간" and _color_word("rgb:FFFFFF00") == "노란"
    assert _color_word("rgb:FFD9D9D9") == "회색" and _color_word("theme:5") == "강조색"
