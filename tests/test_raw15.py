"""회귀 기준: 배포 시험 데이터 15개.

개선할 때 이 테스트가 깨지면, 의도한 변화인지 확인하고 기대값을 고친 이유를 커밋에 적는다.
"""
import os
from decimal import Decimal

import pytest

from jober_payroll.pipeline import process_folder
from jober_payroll.schema import Status

RAW = os.path.join(os.path.dirname(__file__), "..", "data", "raw")
pytestmark = pytest.mark.skipif(not os.path.isdir(RAW), reason="data/raw 없음")


@pytest.fixture(scope="module")
def results():
    return {r.file: r for r in process_folder(RAW)}


def _rec(results, file_part, name, period="2026-11", birth=None):
    for f, res in results.items():
        if file_part in f:
            for r in res.records:
                if r.employee.name == name and r.period == period and (birth is None or r.employee.birth == birth):
                    return r
    raise AssertionError(f"{file_part}/{name}/{period} 없음")


# 파일별 (레코드 수, 확정, 보류, 제외)
EXPECTED = {
    "들꽃여울": (3, 3, 0, 0),
    "payroll_export": (10, 0, 10, 0),      # 사업장명 근거 없음
    "급여대장_2026-11.xlsx": (6, 3, 3, 0),  # 일용직 2명 지급일 없음 + 한태영 주휴시간 없음
    "급여대장출력": (4, 4, 0, 0),
    "말랑솔분식_급여대장_2026-11.pdf": (4, 1, 3, 0),   # PDF엔 근태가 없어 연장·주휴 시간 근거 없음
    "말랑솔분식_급여대장_2026-11.xlsx": (4, 4, 0, 0),  # 근태집계 시트로 시간 보완
    "바로늘편의점": (12, 12, 0, 0),
    "벼리솔학원": (7, 3, 0, 4),             # 시간강사 4명 사업소득 제외
    "새하얀결세탁소": (4, 2, 2, 0),         # 방서솔 공제총액 수식 누락 + 전영민 중도입사 일할 계산방법 없음
    "손맛여울": (7, 2, 5, 0),               # 시급제 주휴 산정 시간 없음
    "여울담세무회계": (12, 10, 2, 0),       # 김나람 소득세 음수 + 국다석 주휴시간 없음
    "책여울스터디카페": (6, 4, 2, 0),       # 식대 메모만 있음
    "카페소라결": (5, 5, 0, 0),
    "핏담짐": (3, 0, 3, 0),                 # 갑근세 임시 각주
    "해솔빛약국": (4, 3, 1, 0),             # 장민아 주휴시간 없음
}


def test_all_15_files_processed_without_error(results):
    assert len(results) == 15
    for f, res in results.items():
        assert not res.errors, (f, res.errors)
        assert res.records, f


@pytest.mark.parametrize("part,exp", EXPECTED.items())
def test_counts(results, part, exp):
    res = next(r for f, r in results.items() if part in f)
    c = [len(res.records)] + [sum(1 for r in res.records if r.status == s)
                              for s in (Status.CONFIRMED, Status.REVIEW, Status.EXCLUDED)]
    assert tuple(c) == exp


def test_no_confirmed_record_fails_a_check(results):
    for res in results.values():
        for r in res.records:
            if r.status == Status.CONFIRMED:
                assert all(c.ok for c in r.checks), (r.file, r.employee.name, r.checks)


def test_same_name_split_by_birth(results):
    a = _rec(results, "책여울", "홍유찬", birth="2002-12-17")
    b = _rec(results, "책여울", "홍유찬", birth="1997-07-28")
    assert a.record_id != b.record_id and a.section == "1층 매장" and b.section == "2층 매장"


def test_thousand_won_unit(results):
    r = _rec(results, "핏담짐", "박진혁")
    assert r.gross.value == Decimal(3790000)
    assert r.deduction_total.value == Decimal(503530)   # 503.53000000000003 천원 → 보정
    assert any("임시" in q for q in r.questions)


@pytest.mark.parametrize("file_part,name,item,amount", [
    ("급여대장_2026-11.xlsx", "신연인", "연장근로수당", 251478),
    ("급여대장_2026-11.xlsx", "신연인", "야간근로수당", 139710),
    ("해솔빛", "방태찬", "연장근로수당", 175830),
    ("해솔빛", "윤성석", "휴일근로수당", 143532),
    ("바로늘", "우준경", "연장근로수당", 156744),
    ("여울담", "함가아", "연장근로수당", 642456),
    ("여울담", "함가아", "야간근로수당", 71384),
    ("말랑솔분식_급여대장_2026-11.xlsx", "강채훈", "연장근로수당", 198075),
])
def test_overtime_formula_reproduced(results, file_part, name, item, amount):
    r = _rec(results, file_part, name)
    it = next(i for i in r.items if i.name_std == item)
    assert it.amount.value == amount
    assert it.calc_basis and "코드 재현" not in it.calc_basis      # 직원용 산식엔 내부 표시 없음
    assert it.basis_evidence and "코드 재현 일치" in it.basis_evidence


def test_total_row_then_new_hire_row(results):
    r = _rec(results, "손맛여울", "석상경")
    assert r.period == "2026-11" and r.memo == "11/2 입사"


def test_business_income_excluded(results):
    r = _rec(results, "벼리솔", "윤하아")
    assert r.status == Status.EXCLUDED


def test_memo_candidate_not_auto_added(results):
    r = _rec(results, "책여울", "조상은")
    assert r.status == Status.REVIEW
    assert not any(i.name_std == "식대" for i in r.items)
    assert any("200,000" in q for q in r.questions)


def test_pdf_xlsx_cross_check(results):
    r = _rec(results, "말랑솔분식_급여대장_2026-11.pdf", "명수석")
    assert any("교차 대조" in n and "일치" in n for n in r.notes)


def test_multi_period_csv(results):
    res = next(r for f, r in results.items() if "payroll_export" in f)
    assert {r.period for r in res.records} == {"2026-10", "2026-11"}


def test_save_results(results, tmp_path):
    from jober_payroll.export import save_results
    res = [r for f, r in results.items() if "책여울" in f]
    s = save_results(res, str(tmp_path))
    folder = tmp_path / "결과" / "책여울스터디카페" / "2026-11"
    pdfs = sorted(p.name for p in (folder / "명세서").iterdir())
    assert len(pdfs) == 4                                   # 확정 4명만 (보류 2명은 발급 안 함)
    assert "홍유찬_2002-12-17.pdf" in pdfs and "홍유찬_1997-07-28.pdf" in pdfs   # 동명이인 파일명 분리
    assert (folder / "급여데이터__책여울스터디카페_급여대장_11월_최종_수정2.xlsx").exists()
    assert (folder / "급여데이터__책여울스터디카페_급여대장_11월_최종_수정2.json").exists()
    assert s["pdf"] + s["html_fallback"] == 4


def test_statement_has_no_internal_markers(results):
    from jober_payroll.export import statement_html
    for res in results.values():
        for r in res.records:
            html = statement_html(r)
            for bad in ("코드 재현", "원본 산출근거", r.file, "원본:"):
                assert bad not in html, (r.employee.name, bad)


def test_weekly_holiday_pay_from_weekly_hours(results):
    """주휴시간 열이 없어도 주 소정근로시간(열·급여형태 표기)으로 재현되면 계산방법 기재 (고용노동부 작성례 1-2)."""
    r = _rec(results, "책여울", "김시희")
    it = next(i for i in r.items if i.name_std == "주휴수당")
    assert "주 16시간" in it.calc_basis and it.amount.value == 132096
    r = _rec(results, "바로늘", "박민훈")
    it = next(i for i in r.items if i.name_std == "주휴수당")
    assert "주 18시간" in it.calc_basis


def test_hourly_weekly_pay_without_hours_is_held(results):
    """시급제 주휴수당에 산정 시간이 없으면 법정 기재사항 5 누락 → 보류 (2026-11-19 팀 결정)."""
    r = _rec(results, "해솔빛", "장민아")
    assert r.status == Status.REVIEW and any("주휴" in q for q in r.questions)


def test_mid_month_hire_monthly_pay_is_held(results):
    """귀속월 중 입사로 월급이 일할 계산되면 계산방법 필요 (고용노동부 설명자료 FAQ 9)."""
    r = _rec(results, "새하얀결", "전영민")
    assert r.status == Status.REVIEW and any("일할" in q for q in r.questions)


def test_every_confirmed_record_meets_all_six_legal_items(results):
    """확정 = 시행령 제27조의2 1~6호를 모두 충족 (docs/12 §4)."""
    from jober_payroll.verify import legal_checklist
    for res in results.values():
        for r in res.records:
            if r.status == Status.CONFIRMED:
                bad = [x for x in legal_checklist(r) if x[2] != "ok"]
                assert not bad, (r.file, r.employee.name, bad)
