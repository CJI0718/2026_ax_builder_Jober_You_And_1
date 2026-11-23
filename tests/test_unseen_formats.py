"""처음 보는 양식 내성 시험 (변형 시험).

배포 파일 하나(카페소라결 CSV, 단순 가로표)를 **한 군데씩** 바꿔 넣고 본다.
- 지켜야 하는 선: 어떤 변형에서도 **틀린 금액으로 확정된 건 0** (가장 나쁜 실패)
- 늘려야 하는 것: 처리율 (헤더 이름이 처음 보는 것이어도 확정까지 가는 건수)
- 알려진 한계는 xfail(strict)로 남겨, 고치면 테스트가 알려 준다

이름·금액은 시험용 가상 데이터("가상이라 AI 도구 사용 가능").
"""
import csv
import io
import os
import random

import pytest

from jober_payroll.grid import read_text
from jober_payroll.pipeline import finish, process_file
from jober_payroll.schema import Status

SRC = os.path.join(os.path.dirname(__file__), "..", "data", "raw", "카페소라결_급여대장_2026-11.csv")
pytestmark = pytest.mark.skipif(not os.path.isfile(SRC), reason="data/raw 없음")


@pytest.fixture(scope="module")
def base():
    text, _ = read_text(SRC)
    rows = list(csv.reader(io.StringIO(text)))
    return rows[0], rows[1], rows[2:]


class Maker:
    def __init__(self, tmp, base):
        self.tmp, self.n = tmp, 0
        self.title, self.header, self.body = base

    def run(self, title=None, header=None, body=None, extra_top=None):
        self.n += 1
        t = self.title if title is None else title
        rows = ([t] if t else []) + (extra_top or []) + [header or self.header] + (body or self.body)
        # 사업장명은 파일명에서 읽히는 양식이라 원래 이름을 유지한다
        p = os.path.join(self.tmp, f"카페소라결_급여대장_2026-11_v{self.n:02d}.csv")
        with open(p, "w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows(rows)
        res = process_file(p)
        finish([res])
        return res.records

    def rename(self, old, new):
        return [new if x == old else x for x in self.header]

    def add_column(self, before, name, values):
        """values: {성명: 값}. 지급총액·실지급액은 건드리지 않는다 (원본 그대로)."""
        i = self.header.index(before)
        h = self.header[:i] + [name] + self.header[i:]
        b = [r[:i] + [values.get(r[0], "")] + r[i:] for r in self.body]
        return h, b


@pytest.fixture()
def mk(tmp_path, base):
    return Maker(str(tmp_path), base)


@pytest.fixture(scope="module")
def truth(tmp_path_factory, base):
    """원본 그대로 읽은 결과 = 정답 (지급총액·공제총액·실지급액·항목 금액 집합)."""
    recs = Maker(str(tmp_path_factory.mktemp("base")), base).run()
    assert len(recs) == 5 and all(r.status == Status.CONFIRMED for r in recs)
    return {r.employee.name: _sig(r) for r in recs}


def _sig(r):
    v = lambda a: a.value if a else None
    return (v(r.gross), v(r.deduction_total), v(r.net),
            tuple(sorted((i.kind.value, i.amount.value) for i in r.items if i.amount.value)))


def _no_wrong_confirm(recs, truth):
    for r in recs:
        if r.status == Status.CONFIRMED:
            assert _sig(r) == truth[r.employee.name], f"틀린 확정: {r.employee.name}"


def _confirmed(recs):
    return sum(r.status == Status.CONFIRMED for r in recs)


# ── 1. 합계·공제 열 이름이 처음 보는 것 → 산술로 역할 추론 → 확정까지

@pytest.mark.parametrize("old,new", [
    ("지급액 계", "지급 합계액"), ("지급액 계", "세전 급여"), ("지급액 계", "총 급여"),
    ("실수령액", "실 지급 금액"), ("실수령액", "세후 지급액"), ("실수령액", "차감 수령액"),
    ("공제액 계", "공제 합계액"),
    ("국민 연금", "국민연금보험료"), ("건강 보험", "건강보험료"), ("고용 보험", "고용보험료"),
    ("소득세", "근로소득세"),
])
def test_unknown_total_or_deduction_header_is_inferred(mk, truth, old, new):
    recs = mk.run(header=mk.rename(old, new))
    _no_wrong_confirm(recs, truth)
    assert _confirmed(recs) == 5
    assert any(f"'{new}' →" in n for r in recs for n in r.notes), "추론 근거가 검토자 메모에 남아야 함"


# ── 2. 처음 보는 지급 항목 → 역할은 추론하되, 성격(계산방법 필요 여부)을 몰라 그 사람만 보류

@pytest.mark.parametrize("old,new", [("연장 수당", "시간외수당"), ("주휴 수당", "주휴일수당"), ("식대", "중식대")])
def test_unknown_pay_item_is_held_with_question(mk, truth, old, new):
    recs = mk.run(header=mk.rename(old, new))
    _no_wrong_confirm(recs, truth)
    col = mk.header.index(old)
    has_value = {r[0] for r in mk.body if r[col] not in ("", "0")}
    for r in recs:
        if r.employee.name in has_value:
            assert r.status == Status.REVIEW
            assert any("열 역할 추론" in q and "성격 확인" in q for q in r.questions)
        else:
            assert r.status == Status.CONFIRMED


def test_new_pay_item_only_holds_that_person(mk, truth):
    h, b = mk.add_column("지급액 계", "성과급", {"하현빈": "300,000"})
    gi, ni = h.index("지급액 계"), h.index("실수령액")
    b = [r if r[0] != "하현빈" else
         [f"{int(x.replace(',', '')) + 300000:,}" if k in (gi, ni) else x for k, x in enumerate(r)] for r in b]
    recs = mk.run(header=h, body=b)
    held = [r.employee.name for r in recs if r.status == Status.REVIEW]
    assert held == ["하현빈"]
    _no_wrong_confirm([r for r in recs if r.employee.name != "하현빈"], truth)


# ── 3. 표 모양 변형 (헤더 이름은 그대로)

def test_shape_changes_keep_all_confirmed(mk, truth):
    rnd = random.Random(7)
    order = list(range(len(mk.header)))
    rnd.shuffle(order)
    blank = [""] * len(mk.header)
    group = ["인적사항", "", "", "근태", "", "", "", "", "지급내역", "", "", "", "", "공제내역"] + [""] * 7
    variants = [
        dict(header=[mk.header[i] for i in order], body=[[r[i] for i in order] for r in mk.body]),
        dict(body=[[c + "원" if c.replace(",", "").isdigit() and len(c) > 3 else c for c in r] for r in mk.body]),
        dict(body=[x for r in mk.body for x in (r, blank)]),
        dict(body=[(["총 합계"] + r[1:]) if r[0] == "합계" else r for r in mk.body]),
        dict(extra_top=[group]),
    ]
    for v in variants:
        recs = mk.run(**v)
        _no_wrong_confirm(recs, truth)
        assert _confirmed(recs) == 5, v.keys()


def test_missing_period_evidence_holds(mk, truth):
    recs = mk.run(title=[])
    assert _confirmed(recs) == 0
    assert all(any("귀속월" in q for q in r.questions) for r in recs)


# ── 4. 속이는 열: 산술이 안 맞거나 해석이 둘이면 고르지 않는다

def test_decoy_column_is_not_inferred(mk, truth):
    """'과세 급여' = 지급총액 − 식대 (정보용 열). 어떤 합계 관계에도 안 맞으므로 역할을 주지 않는다."""
    gi, mi = mk.header.index("지급액 계"), mk.header.index("식대")
    vals = {r[0]: f"{int(r[gi].replace(',', '')) - int(r[mi].replace(',', '') or 0):,}" for r in mk.body if r[0] != "합계"}
    h, b = mk.add_column("국민 연금", "과세 급여", vals)
    recs = mk.run(header=h, body=b)
    _no_wrong_confirm(recs, truth)
    assert not any("'과세 급여' →" in n for r in recs for n in r.notes + r.questions)
    assert all(any("분류 못 한 열 '과세 급여'" in q for q in r.questions) for r in recs)


def test_two_columns_claiming_same_total_are_both_left(mk, truth):
    """지급총액 헤더가 없고 같은 값의 열이 둘('총 급여', '세전 급여') → 어느 쪽도 지급총액으로 고르지 않는다."""
    h = mk.rename("지급액 계", "총 급여")
    gi = h.index("총 급여")
    h2 = h[:gi + 1] + ["세전 급여"] + h[gi + 1:]
    b2 = [r[:gi + 1] + [r[gi]] + r[gi + 1:] for r in mk.body]
    recs = mk.run(header=h2, body=b2)
    _no_wrong_confirm(recs, truth)
    assert _confirmed(recs) == 0


def test_scaled_copy_is_not_inferred(mk, truth):
    """실지급액 헤더가 없고, 그 자리에 실지급액×10 열 → 실지급액으로 고르지 않는다."""
    ni = mk.header.index("실수령액")
    h = mk.rename("실수령액", "세후 지급액")
    b = [r[:ni] + [f"{int(r[ni].replace(',', '')) * 10:,}"] + r[ni + 1:] if r[0] != "합계" else r for r in mk.body]
    recs = mk.run(header=h, body=b)
    _no_wrong_confirm(recs, truth)
    assert _confirmed(recs) == 0


# ── 5. 알려진 한계 (고치면 xfail이 깨져서 알려 준다)

@pytest.mark.xfail(strict=True, reason="성명 헤더가 사전에 없으면 표를 못 찾음 → 내용(한글 이름 열)으로 찾기 필요")
@pytest.mark.parametrize("new", ["근로자명", "직원", "사원 성명"])
def test_known_gap_unknown_name_header(mk, truth, new):
    assert len(mk.run(header=mk.rename("성명", new))) == 5


@pytest.mark.xfail(strict=True, reason="항목·합계가 모두 처음 보는 이름(영문)이면 산술 추론의 출발점이 없음 → 헤더 낱말 규칙 필요")
def test_known_gap_english_headers(mk, truth):
    eng = {"기본급": "Base pay", "주휴 수당": "Weekly holiday pay", "연장 수당": "OT pay", "식대": "Meal",
           "지급액 계": "Gross pay", "국민 연금": "National pension", "건강 보험": "Health ins",
           "장기 요양": "LTC ins", "고용 보험": "Employment ins", "소득세": "Income tax",
           "지방 소득세": "Local income tax", "공제액 계": "Total deductions", "실수령액": "Net pay"}
    recs = mk.run(header=[eng.get(x, x) for x in mk.header])
    assert _confirmed(recs) == 5
