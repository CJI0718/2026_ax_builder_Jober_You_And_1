"""팀원 시험 2차 — 일부러 괴상하게 만든 가상 급여대장 8종 (data/test_ledgers_20261215). 네트워크 없음, AI 끔.

이 파일들을 보고 고친 규칙이다: 전표 원장 펼치기(ledger), 사번만 있는 공제표 잇기, PDF 카드(pdfcard),
PDF 병합 머리글(칸 테두리), 지급 줄/공제 줄 머리글, 쪽 넘김 잇기.
"""
import glob
import json
import os

import pytest

from jober_payroll.pipeline import finish, process_file
from jober_payroll.schema import Status

HERE = os.path.dirname(__file__)
DIR = os.path.join(HERE, "..", "data", "test_ledgers_20261215")
pytestmark = pytest.mark.skipif(not os.path.isdir(DIR), reason="팀원 시험 2차 파일 없음")


def run(k):
    f = glob.glob(os.path.join(DIR, "엔진입력_8종", f"{k}_*"))[0]
    key = json.load(open(os.path.join(DIR, "정답지", f"{k}_정답.json"), encoding="utf-8"))
    res = process_file(f)
    finish([res])
    return res, {r["사번"]: r for r in key["records"]}


def v(a):
    return int(a.value) if a is not None and a.value is not None else None


def triple(r):
    return v(r.gross), v(r.deduction_total), v(r.net)


@pytest.fixture(autouse=True)
def _no_llm(monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")


@pytest.mark.parametrize("k,n", [("01", 7), ("02", 6), ("03", 7), ("04", 9), ("05", 6), ("07", 10)])
def test_amounts_match_answer_key(k, n):
    res, key = run(k)
    got = {r.employee.emp_no: r for r in res.records}
    assert len(res.records) == n
    for eid, want in key.items():
        assert triple(got[eid]) == (want["지급총액"], want["공제총액"], want["실지급액"]), eid


@pytest.mark.parametrize("k", ["01", "02", "03", "04", "05", "06", "07", "08"])
def test_no_wrong_confirmation(k):
    """못 읽는 파일(06·08 스캔)이 있어도, 확정한 직원의 금액은 반드시 정답과 같아야 한다."""
    res, key = run(k)
    for r in res.records:
        if r.status == Status.CONFIRMED:
            want = key.get(r.employee.emp_no)
            assert want and triple(r) == (want["지급총액"], want["공제총액"], want["실지급액"]), r.employee.name


def test_ledger_drops_cancelled_vouchers_and_checks_control_total():
    res, _ = run("02")
    seo = next(r for r in res.records if r.employee.name == "서유민")
    base = next(i for i in seo.items if i.name_raw == "기본급")
    assert v(base.amount) == 3900000                       # 취소 전표 3,932,000이 아니라 확정 전표
    assert any("확정이 아닌 전표 2줄" in n for n in seo.notes)
    assert any("대조값" in n and "맞음" in n for n in seo.notes)
    kwon = next(r for r in res.records if r.employee.name == "권윤호")
    ot = next(i for i in kwon.items if i.name_raw == "연장수당")
    assert v(ot.amount) == 98600 and "+" in (ot.amount.source.raw_text or "")   # 두 전표 합, 출처에 줄마다 원래 값
    assert seo.pay_date == "2026-11-10"


def test_id_only_deduction_table_is_joined_by_emp_no():
    res, _ = run("03")
    r = next(r for r in res.records if r.employee.name == "김가원")
    assert v(r.net) == 4012310 and "사번" in " ".join(r.notes)


def test_reprinted_card_is_read_once():
    res, _ = run("05")
    assert [r.employee.name for r in res.records].count("신윤성") == 1
    shin = next(r for r in res.records if r.employee.name == "신윤성")
    assert any("재출력" in n for n in shin.notes)


def test_prev_month_column_is_not_net():
    res, _ = run("04")
    r = next(r for r in res.records if r.employee.name == "안지후")
    assert v(r.net) == 2535220                             # 옆 '전월 비교 실지급액' 2,377,030이 아님


def test_row_split_across_pages():
    res, _ = run("07")
    r = next(r for r in res.records if r.employee.emp_no == "M-085")
    assert triple(r) == (4077300, 581740, 3495560)
    assert not any("2줄보다 긴" in q for q in r.questions)
