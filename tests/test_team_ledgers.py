"""팀원(전유정)이 만든 가상 급여대장 8종 — 바깥에서 온 첫 시험 (docs/25). 네트워크 없음.

AI가 푸는 02·07·08은 실제 호출에서 나온 배치표(tests/data/llm/team*_spec.json)를 저장해 두고 실행기만 시험한다.
"""
import collections
import glob
import json
import os

import openpyxl
import pytest

from jober_payroll.extract import extract_file
from jober_payroll.llm import assist as A, decide as DC, layout as L, views as V
from jober_payroll.normalize import parse_amount
from jober_payroll.schema import IncomeType, Status
from jober_payroll.verify import verify_all

HERE = os.path.dirname(__file__)
DIR = os.path.join(HERE, "..", "data", "test_ledgers_20261214")
pytestmark = pytest.mark.skipif(not os.path.isdir(DIR), reason="팀원 시험 파일 없음")


def path(k):
    return glob.glob(os.path.join(DIR, "엔진입력_8종", f"{k}_*"))[0]


def spec(k):
    return json.load(open(os.path.join(HERE, "data", "llm", f"team{k}_spec.json"), encoding="utf-8"))


def truth():
    out = collections.defaultdict(dict)
    ws = openpyxl.load_workbook(glob.glob(os.path.join(DIR, "정답지", "00*"))[0], data_only=True).worksheets[0]
    for r in ws.iter_rows(min_row=4, values_only=True):
        if isinstance(r[0], int):
            out[r[1][:2]][str(r[3])] = (r[4], (r[8], r[9], r[10]))
    ws = openpyxl.load_workbook(glob.glob(os.path.join(DIR, "정답지", "08*"))[0], data_only=True)["99_정답지_및_엔진판정기준"]
    for r in ws.iter_rows(min_row=4, values_only=True):
        if isinstance(r[0], int):
            out["08"][str(r[1])] = (r[2], (r[6], r[8], r[9]))
    return out


def test_income_type_is_decided_per_employee():
    """강사 2명 때문에 같은 표의 정규직·일용직까지 '제외'되던 문제."""
    recs = {r.employee.name: r for r in extract_file(path("04")).records}
    verify_all(list(recs.values()))
    kinds = {n: r.income_type for n, r in recs.items()}
    assert [kinds[n] for n in ("서동현", "문채원", "조진웅")] == [IncomeType.WAGE] * 3
    assert [kinds[n] for n in ("유시민", "김태리")] == [IncomeType.BUSINESS] * 2
    assert [kinds[n] for n in ("박성웅", "곽도원")] == [IncomeType.DAILY] * 2
    assert {n for n, r in recs.items() if r.status == Status.EXCLUDED} == {"유시민", "김태리"}


@pytest.mark.parametrize("k", ["01", "03", "04", "05"])
def test_formula_without_saved_result_is_asked(k):
    recs = extract_file(path(k)).records
    assert recs and all("엑셀에서 열어 저장" in r.questions[0] for r in recs)


@pytest.mark.parametrize("k,n", [("02", 4), ("07", 8), ("08", 12)])
def test_layouts_with_irregular_blocks_and_shared_cells(k, n):
    views = V.views(path(k))
    ap = L.apply(spec(k), views)
    verify_all(ap.records)
    want = truth()[k]
    assert len(ap.records) == n and {r.employee.emp_no for r in ap.records} == set(want)
    bad = set()
    for r in ap.records:
        name, amounts = want[r.employee.emp_no]
        assert r.employee.name == name
        if tuple(int(a.value) for a in (r.gross, r.deduction_total, r.net)) != amounts:
            bad.add(r.employee.emp_no)
            assert r.status == Status.REVIEW
    assert bad == ({"NC-229"} if k == "08" else set())       # 08 오나라: 원본 지급총액을 일부러 10만원 틀리게 적은 함정
    assert not any(r.status == Status.CONFIRMED and r.employee.emp_no in bad for r in ap.records)
    for r in ap.records:                                     # 조각으로 읽어도 출처에는 원본 칸 전체가 남는다
        for i in r.items:
            assert i.amount.source.raw_text is None or str(abs(int(i.amount.value))) in i.amount.source.raw_text.replace(",", "") \
                or i.amount.value == 0


def test_05_korean_and_english_headers_with_cost_centers(monkeypatch):
    from jober_payroll import pipeline, review
    monkeypatch.setenv("JOBER_LLM", "0")
    res = pipeline.process_file(path("05"))
    pipeline.finish([res])
    assert len(res.records) == 5 and not res.errors
    for r in res.records:
        assert (r.workplace, r.period, r.pay_date) == ("Apex Global Solutions Korea Ltd.", "2026-11", "2026-11-25")
        assert "Summary_부서요약" in r.workplace_source
        assert r.employee.name == truth()["05"][r.employee.emp_no][0]
        assert r.gross is r.deduction_total is r.net is None and r.status == Status.REVIEW
        assert {"no_formula_result", "summary_company"} <= {review.classify(q).code for q in r.questions}
        assert not any("분류 못 한 열" in q for q in r.questions)
    x = next(r for r in res.records if r.employee.emp_no == "KR-804")
    amounts = {a.name_std: (a.amount.source.cell, a.amount.value) for a in x.items}
    assert amounts["국민연금"] == ("K7", 216000)
    assert amounts["건강보험"] == ("L7", 170160)
    assert amounts["연장근로수당"] == ("F7", 500000)


def test_02_offline_recovery_with_shared_cells(monkeypatch):
    from jober_payroll import pipeline, review
    monkeypatch.setenv("JOBER_LLM", "0")
    res = pipeline.process_file(path("02"))
    pipeline.finish([res])
    assert len(res.records) == 4
    want = truth()["02"]
    for r in res.records:
        assert r.layout == "한 칸 여러 금액"
        assert r.workplace == "(주)서초디자인랩" and not r.employee.birth
        assert (r.employee.name, (r.gross.value, r.deduction_total.value, r.net.value)) == want[r.employee.emp_no]
        assert r.status == Status.REVIEW and not any(q.startswith("사업장명") for q in r.questions)
        assert len(r.checks) >= 3 and all(c.ok for c in r.checks)
        window = review.original_window(path("02"), r, res.tables)
        assert len(window["shared"]) == 3
        assert [rr["r"] for rr in window["rows"] if not rr["is_rec"]] == [4, 5, 6]
        assert all(i.amount.source in window["positions"] for i in r.items)
        assert sum(c["v"] == "가림" for rr in window["rows"] for c in rr["cells"]) >= 3
    r = res.records[2]
    amount = next(i.amount for i in r.items if i.name_std == "건강보험")
    assert amount.value == 108120 and amount.source.cell == "D15"
    assert "정산 -12,000 포함" in amount.source.raw_text


def test_07_offline_all_pages_without_neighbouring_employees(monkeypatch):
    from jober_payroll import pipeline, review
    monkeypatch.setenv("JOBER_LLM", "0")
    res = pipeline.process_file(path("07"))
    pipeline.finish([res])
    assert len(res.records) == 8 and not res.skipped and not res.errors
    want = truth()["07"]
    assert [t.n_records for t in res.tables] == [5, 3]
    for r in res.records:
        assert r.layout == "PDF 항목별 금액" and r.status == Status.REVIEW
        assert (r.workplace, r.period, r.pay_date) == ("(주)대한해운물류", "2026-11", "2026-12-10")
        assert (r.employee.name, (r.gross.value, r.deduction_total.value, r.net.value)) == want[r.employee.emp_no]
        assert len(r.checks) == 3 and all(c.ok for c in r.checks)
        win = review.original_window(path("07"), r, res.tables)
        assert [row["r"] for row in win["rows"]] == [1, r.row_source.row]
        assert len(win["shared"]) == 6 and len(r.items) == 12
        assert all(i.amount.source in win["positions"] for i in r.items)
        assert all(f"{i.amount.value:,}" in i.amount.source.raw_text for i in r.items)


@pytest.mark.parametrize("mode", ["react", "cascade"])
def test_07_model_reversal_preserves_sums_but_must_restore_every_label(tmp_path, mode):
    from jober_payroll.extract import FileResult
    from jober_payroll.llm.config import Config
    from jober_payroll.random_ledgers import _script
    s = spec("07")
    for f in s["fields"]:
        if f["role"] in ("pay", "ded"):
            f["part"] = 1 - f["part"]
    transport = _script(s, "정상")
    transport["decisions"] = lambda body: {"answers": [], "usage": {}}
    res = FileResult("test.pdf", "pdf")
    result = A.assist(path("07"), res, transport=transport, cfg=Config(mode=mode, cache=False, trust=True),
                      log_dir=str(tmp_path))
    assert result["solved_by"] == "react" and result["added"] == 8
    verify_all(res.records)
    want = truth()["07"]
    for r in res.records:
        assert r.status == Status.REVIEW and all(check.ok for check in r.checks)
        assert any("순서를 바로잡음" in note for note in r.notes)
        assert r.employee.name == want[r.employee.emp_no][0] and len(r.items) == 12
        for item in r.items:
            assert f"{item.name_raw} {item.amount.value:,}" in item.amount.source.raw_text.splitlines()
    assert next(i.amount.value for i in res.records[0].items if i.name_std == "기본급") == 5200000


def test_07_missing_page_never_scores_as_complete_or_saves_to_cache():
    s, v = spec("07"), V.views(path("07"))
    first = s["views"][0]
    s["views"] = [first]
    s["start_rows"] = {first: s["start_rows"][first]}
    a, ev = L.apply(s, v), L.evaluate(s, v)
    assert len(a.records) == 5 and all(any("3명의 원본 행이 빠짐" in q for q in r.questions) for r in a.records)
    assert ev["sums_ok"] == ev["n"] and ev["unread_money_rows"] and not A._ok(ev) and not A._good(ev)


def test_08_income_types_and_hidden_row():
    ap = L.apply(spec("08"), V.views(path("08")))
    kinds = {r.employee.emp_no: r.income_type for r in ap.records}
    assert kinds["EX-301"] == IncomeType.BUSINESS and kinds["EX-302"] == kinds["EX-303"] == IncomeType.DAILY
    assert all(v == IncomeType.WAGE for e, v in kinds.items() if e.startswith("NC-"))
    assert any("24행은 숨긴 행" in s for s in ap.skipped)
    assert {r.period for r in ap.records} == {"2026-12"}


def test_08_offline_preserves_the_printed_error_and_excludes_only_business(monkeypatch):
    from jober_payroll import pipeline, review
    monkeypatch.setenv("JOBER_LLM", "0")
    res = pipeline.process_file(path("08"))
    pipeline.finish([res])
    want = truth()["08"]
    assert len(res.records) == 12 and not res.errors
    assert any("24행은 숨긴 행" in line for line in res.skipped)
    assert any("부서별 인원·금액 요약 3행" in line for line in res.skipped)
    assert any("직원 2명 · 3개 항목" in line for line in res.skipped)
    assert not any("읽지 않은 시트" in line for line in res.skipped)
    by_id = {r.employee.emp_no: r for r in res.records}
    assert set(by_id) == set(want)
    assert by_id["NC-112"].employee.join_date == "2026-12-14"
    assert by_id["NC-208"].employee.leave_date == "2026-12-18"
    assert any(review.classify(q).code == "prorate" for q in by_id["NC-112"].questions)
    for code, r in by_id.items():
        name, amounts = want[code]
        assert r.employee.name == name and not r.employee.birth
        assert r.period == "2026-12" and r.pay_date == "2027-01-10"
        assert r.status == (Status.EXCLUDED if code == "EX-301" else Status.REVIEW)
        assert not any("공단 고지 대조표와 공제액" in q for q in r.questions)
        if code in ("EX-302", "EX-303"):
            assert r.income_type == IncomeType.DAILY
        if code == "NC-229":
            assert r.gross.value - amounts[0] == 100000
            assert (r.deduction_total.value, r.net.value) == amounts[1:]
            assert all(any(f"{n}행)과 직원 금액 합이 다름" in q for q in r.questions) for n in (50, 64))
            assert any("100,000원 다름" in q for q in r.questions)
        else:
            assert (r.gross.value, r.deduction_total.value, r.net.value) == amounts
        win = review.original_window(path("08"), r, res.tables)
        assert all(i.amount.source in win["positions"] for i in r.items)
        assert all(row["r"] != 24 for row in win["rows"])
        assert "Q" not in win["cols"] and "TEST-999" not in str(win)
    assert [(r.employee.emp_no, d["left"], d["right"], d["difference"])
            for r in res.records for d in r.notice_diffs] == [
                ("NC-112", "F7", "G7", -68100), ("NC-208", "D10", "E10", 91280), ("NC-208", "F10", "G10", 71910)]
    assert next(i.amount.value for i in by_id["NC-208"].items if i.name_std == "국민연금") == 124720


@pytest.mark.parametrize("row,col,new", [
    (1, 1, "2026년 11월 공단 고지 대조표"), (5, 1, "XX-001"), (5, 2, "다른이름"),
    (5, 4, 9999999), (4, 8, "실지급액"), (6, 1, "NC-101"),
])
def test_08_never_link_different_month_staff_or_changed_control_column(row, col, new):
    from copy import deepcopy
    from jober_payroll import references, sheets
    v = V.views(path("08"))
    records = L.apply(spec("08"), v).records
    g = deepcopy(next(g for g in v.values() if "공단고지" in g.sheet))
    assert references.auxiliary(g, records)
    g.cell(row, col).value = new
    assert not references.auxiliary(g, records) and sheets.possible_rows(g)


def test_missed_employee_row_holds_everyone():
    s = spec("02")
    s["start_rows"] = {v: r[:-1] for v, r in s["start_rows"].items()}      # 마지막 직원을 빠뜨린 배치표
    ap = L.apply(s, V.views(path("02")))
    assert len(ap.records) == 3 and all(any("빠진 직원인지" in q for q in r.questions) for r in ap.records)


def test_id_starts_handles_subtotals_between_blocks():
    g = V.views(path("08"))["grid:01_급상여대장_본사_전사원"]
    assert DC.id_starts(g) == [12, 16, 20, 25, 30, 34, 38, 42, 46, 51, 55, 59]


def test_watermark_is_not_mixed_into_cells():
    text = " ".join(str(c.value) for v, g in V.views(path("07")).items() if v.startswith("pdftable") for c in g.cells.values())
    assert "국민연금 146,020" in text and "람\n" not in text and "연·장" not in text


def test_spec_rejects_unknown_keys_and_names_the_right_one():
    s = {**spec("02"), "row_starts": [7]}
    errs = L.validate(s, V.views(path("02")))
    assert len(errs) == 1 and "start_rows" in errs[0]


def test_sums_ok_needs_an_actual_check():
    s = spec("07")
    s["fields"] = [f for f in s["fields"] if f["role"] not in ("gross", "dedtot", "net")]
    ev = L.evaluate(s, V.views(path("07")))
    assert ev["n"] == 8 and ev["sums_ok"] == 0               # 총액을 못 읽으면 '통과'가 아니라 '비교 못 함'


def test_good_enough_layout_and_ranking():
    from jober_payroll.llm.agent import rank
    base = {"ok": True, "n": 12, "coverage": 1.0}
    assert A._good({**base, "sums_ok": 8}) and not A._ok({**base, "sums_ok": 8})
    assert not A._good({**base, "sums_ok": 7}) and not A._good({**base, "sums_ok": 12, "coverage": 0.5})
    assert rank({**base, "sums_ok": 8}) > rank({"ok": True, "n": 1, "sums_ok": 1, "coverage": 1.0}) > rank({"ok": False})


@pytest.mark.parametrize("raw,value,kind", [("200,000(비과세)", 200000, "number"), ("108,120(정산 -12,000 포함)", 108120, "number"),
                                            ("면제", None, "exempt"), ("해당없음", None, "exempt"),
                                            ("(12,000)", -12000, "number"), ("190,000×14일", None, "text")])
def test_amounts_with_words(raw, value, kind):
    p = parse_amount(raw)
    assert p.kind == kind and (p.value is None if value is None else int(p.value) == value)


def test_legend_meaning_is_put_into_the_question(tmp_path):
    from jober_payroll.llm.challenge import make
    from jober_payroll.llm.config import Config
    p = next(p for p, d in make(str(tmp_path)) if d.startswith("C2"))
    vid, g = next(iter(V.views(p).items()))
    assert DC.legend(g)["D01"] == "국민연금"
    body = DC.cells_body(Config(), g, vid, 3, 1, DC.field_cells([g], 3, 1))
    assert any("'D01' (범례에 적힌 뜻: '국민연금')" in q["instructions"] for q in body["questions"])
