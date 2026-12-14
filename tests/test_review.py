"""ver1 검토 계층 회귀: 담당자 조치 → 처음부터 다시 검산 → 확정/보류, 위임 규칙, 승인 이력, 사무소 확인 요청.

모든 조치는 임시 폴더의 Store에만 쓴다 (outputs/ 건드리지 않음).
"""
import os

import pytest

from jober_payroll.pipeline import process_folder
from jober_payroll.review import Store, classify, office_inquiry, original_window
from jober_payroll.schema import Status
from jober_payroll.verify import legal_checklist

RAW = os.path.join(os.path.dirname(__file__), "..", "data", "raw")
pytestmark = pytest.mark.skipif(not os.path.isdir(RAW), reason="data/raw 없음")


def _find(results, file_part, name, period="2026-11"):
    for res in results:
        if file_part in res.file:
            for r in res.records:
                if r.employee.name == name and r.period == period:
                    return r
    raise AssertionError(f"{file_part}/{name}/{period} 없음")


def _run(store):
    return process_folder(RAW, store)


def _count(results):
    from collections import Counter
    return Counter(r.status for res in results for r in res.records)


@pytest.fixture
def store(tmp_path):
    return Store(str(tmp_path / "review"))


def test_empty_store_keeps_ver0_numbers(store):
    c = _count(_run(store))
    assert (c[Status.CONFIRMED], c[Status.REVIEW], c[Status.EXCLUDED]) == (56, 31, 4)
    for res in _run(store):
        for r in res.records:
            if r.status == Status.CONFIRMED:
                assert r.confirmed_by == "자동"


def test_memo_approval_with_rule_delegates_same_type(store):
    """조상은 '식대 20만 포함' 승인 + 위임 규칙 → 같은 사업장 신하림 '밥값 20 포함'도 자동 확정."""
    r = _find(_run(store), "책여울", "조상은")
    store.add_action("add_item", {"rid": r.record_id},
                     {"kind": "지급", "name": "식대", "std": "식대", "value": "200000", "basis": r.memo}, "유정", "메모 확인")
    store.add_rule("memo_item", {"workplace": r.workplace, "std": "식대"}, "유정", "메모 확인", {"rid": r.record_id})
    res = _run(store)
    a, b = _find(res, "책여울", "조상은"), _find(res, "책여울", "신하림")
    assert a.status == Status.CONFIRMED and a.confirmed_by == "담당자 확인"
    assert b.status == Status.CONFIRMED and b.confirmed_by == "위임 규칙" and b.delegated
    assert any(i.name_raw == "밥값" and i.amount.value == 200000 for i in b.items)


def test_without_rule_only_approved_record_changes(store):
    r = _find(_run(store), "책여울", "조상은")
    store.add_action("add_item", {"rid": r.record_id},
                     {"kind": "지급", "name": "식대", "std": "식대", "value": "200000", "basis": r.memo}, "유정", "")
    res = _run(store)
    assert _find(res, "책여울", "조상은").status == Status.CONFIRMED
    assert _find(res, "책여울", "신하림").status == Status.REVIEW


def test_wrong_reading_fix_breaks_check_and_holds(store):
    """확정 건의 금액을 잘못 고치면(120,000 → 12,000처럼) 검산이 깨져 보류로 돌아간다. 되돌리면 다시 확정."""
    r = _find(_run(store), "여울담", "함가아")
    assert r.status == Status.CONFIRMED
    base = next(i for i in r.items if i.name_std == "기본급")
    a = store.add_action("set_amount", {"rid": r.record_id},
                         {"target": f"지급:{base.name_raw}", "value": str(base.amount.value / 10)}, "유정", "오타 테스트")
    r2 = _find(_run(store), "여울담", "함가아")
    assert r2.status == Status.REVIEW
    edited = next(i for i in r2.items if i.name_std == "기본급")
    assert edited.amount.edit["orig"] == str(base.amount.value)
    assert edited.amount.source == base.amount.source      # 원본 위치는 그대로
    store.undo_action(a["id"], "유정")
    assert _find(_run(store), "여울담", "함가아").status == Status.CONFIRMED


def test_amount_gap_cannot_be_acked(store):
    r = _find(_run(store), "새하얀결", "방서솔")
    store.add_action("ack", {"rid": r.record_id}, {"code": "ded_sum"}, "유정", "그냥 넘김")
    assert _find(_run(store), "새하얀결", "방서솔").status == Status.REVIEW


def test_ded_total_fix_confirms(store):
    r = _find(_run(store), "새하얀결", "방서솔")
    s = sum(i.amount.value for i in r.deduction_items())
    store.add_action("set_amount", {"rid": r.record_id}, {"target": "deduction_total", "value": str(s)},
                     "유정", "사무소 회신: 합계 수식에서 장기요양 누락")
    r2 = _find(_run(store), "새하얀결", "방서솔")
    # 실지급액도 틀린 공제총액으로 계산돼 있어서, 공제총액만 고치면 이번엔 실지급액 검산이 깨진다 → 보류 유지
    assert r2.status == Status.REVIEW and r2.questions == ["지급총액 − 공제총액이 실지급액과 다름"]
    store.add_action("set_amount", {"rid": r.record_id}, {"target": "net", "value": str(r.gross.value - s)},
                     "유정", "사무소 회신: 실지급액 재계산")
    r3 = _find(_run(store), "새하얀결", "방서솔")
    assert r3.status == Status.CONFIRMED and r3.deduction_total.edit and r3.net.edit


def test_workplace_for_whole_file(store):
    res = _run(store)
    f = next(x for x in res if "payroll_export" in x.file)
    store.add_action("set_workplace", {"file": f.file}, {"value": "테스트상사"}, "유정", "거래처 확인")
    f2 = next(x for x in _run(store) if "payroll_export" in x.file)
    ok = [r for r in f2.records if r.status == Status.CONFIRMED]
    assert {r.employee.name for r in ok} == {"전승훈", "천상석"}     # 나머지는 주휴 산정 시간이 남음
    assert all(r.workplace == "테스트상사" for r in f2.records)


def test_weekly_hours_must_reproduce(store, tmp_path):
    """주휴수당 산식과 직원 식별을 모두 확인한다. 같은 이름만 있는 두 달에는 규칙을 적용하지 않는다."""
    r = _find(_run(store), "손맛여울", "현지율")
    bad = store.add_action("set_att", {"rid": r.record_id}, {"key": "주근무시간", "value": "25"}, "유정", "")
    assert _find(_run(store), "손맛여울", "현지율").status == Status.REVIEW
    store.undo_action(bad["id"], "유정")
    store.add_rule("weekly_hours", {"workplace": r.workplace, "name": r.employee.name, "birth": r.employee.birth or "",
                                    "hours": "30"}, "유정", "근로계약서 주 30시간", {"rid": r.record_id})
    assert not r.employee.birth and not r.employee.emp_no
    no_id = _run(store)
    for period in ("2026-10", "2026-11"):
        x = _find(no_id, "손맛여울", "현지율", period)
        assert x.status == Status.REVIEW and not x.delegated

    # 원본은 그대로 두고 두 급여 표에 같은 가상 사번을 명시한 임시 사본으로 위임을 시험한다.
    import openpyxl
    wb = openpyxl.load_workbook(os.path.join(RAW, r.file), data_only=True)
    sheet = wb["급여"]
    col = sheet.max_column + 1
    for row_no, name in enumerate(list(sheet["A"]), 1):
        if name.value == "이름":
            sheet.cell(row_no, col, "사번")
        elif name.value == r.employee.name:
            sheet.cell(row_no, col, "E012")
    wb.save(tmp_path / r.file)
    wb.close()
    store.add_rule("weekly_hours", {"workplace": r.workplace, "name": r.employee.name, "emp_no": "E012",
                                    "hours": "30"}, "유정", "근로계약서 주 30시간", {"rid": r.record_id})
    res = process_folder(str(tmp_path), store)
    for period in ("2026-10", "2026-11"):          # 규칙이라 다른 달에도 적용
        x = _find(res, "손맛여울", "현지율", period)
        assert x.status == Status.CONFIRMED, (period, x.questions)
        assert "주 30시간" in next(i for i in x.items if i.name_std == "주휴수당").calc_basis
        # 규칙을 만든 달은 담당자가 직접 판단한 것, 다른 달은 규칙이 대신한 것
        assert x.confirmed_by == ("담당자 확인" if period == "2026-11" else "위임 규칙")


def test_ack_negative_tax(store):
    r = _find(_run(store), "여울담", "김나람")
    store.add_action("ack", {"rid": r.record_id}, {"code": "negative"}, "유정", "중도정산 환급 확인")
    r2 = _find(_run(store), "여울담", "김나람")
    assert r2.status == Status.CONFIRMED and len(r2.resolved) == 2


def test_prorate_basis_and_pay_date(store):
    res = _run(store)
    r = _find(res, "새하얀결", "전영민")
    base = next(i for i in r.items if i.name_std == "기본급")
    store.add_action("set_calc_basis", {"rid": r.record_id},
                     {"item": f"지급:{base.name_raw}", "text": "월 기본급 2,740,000원 ÷ 30일 × 14일"}, "유정", "사무소 회신")
    d = next(x for x in res if x.file.startswith("급여대장_2026-11"))
    store.add_action("set_pay_date", {"file": d.file, "only_missing": True}, {"value": "2026-11-25"}, "유정", "일용 계약서")
    res2 = _run(store)
    assert _find(res2, "새하얀결", "전영민").status == Status.CONFIRMED
    for name in ("변수람", "하민인"):
        x = _find(res2, "급여대장_2026-11", name)
        assert x.status == Status.CONFIRMED and x.pay_date == "2026-11-25"


def test_provisional_ack_for_file(store):
    f = next(x for x in _run(store) if "핏담짐" in x.file)
    store.add_action("ack", {"file": f.file}, {"code": "provisional"}, "유정", "세무사 확정 회신")
    f2 = next(x for x in _run(store) if "핏담짐" in x.file)
    assert all(r.status == Status.CONFIRMED for r in f2.records)


def test_confirmed_always_legal_6_of_6(store):
    for res in _run(store):
        for r in res.records:
            if r.status == Status.CONFIRMED:
                assert all(x[2] == "ok" for x in legal_checklist(r)), r.employee.name


def test_log_records_every_action(store):
    r = _find(_run(store), "여울담", "김나람")
    a = store.add_action("ack", {"rid": r.record_id}, {"code": "negative"}, "유정", "환급")
    store.undo_action(a["id"], "유정")
    ev = [x["event"] for x in store.read_log()]
    assert ev == ["조치", "조치 취소"]


def test_office_inquiry_only_office_questions(store):
    res = _run(store)
    f = next(x for x in res if "핏담짐" in x.file)
    inq = office_inquiry(f)
    assert inq["n"] >= 1 and "임시" in inq["text"] and "박진혁" in inq["text"]
    p = next(x for x in res if "payroll_export" in x.file)     # 사업장명·주휴 시간은 담당자 몫
    assert office_inquiry(p)["n"] == 0


def test_tax_fix_linked_candidates_then_confirm(store):
    """세무사가 임시 소득세를 고쳐 알려 줌 → 소득세만 고치면 보류 → 연동 후보(지방소득세·공제총액·실지급액) 반영 + 임시값 확인 → 확정."""
    from jober_payroll.review import linked_candidates
    r = _find(_run(store), "핏담짐", "박진혁")
    tax = next(i for i in r.deduction_items() if i.name_std == "소득세")
    assert tax.name_raw == "갑근세"
    store.add_action("set_amount", {"rid": r.record_id, "sha": r.file_sha},
                     {"target": f"공제:{tax.name_raw}", "value": "150000"}, "유정", "세무사 확정 회신")
    r2 = _find(_run(store), "핏담짐", "박진혁")
    assert r2.status == Status.REVIEW
    cands = {c["label"]: c["new"] for c in linked_candidates(r2)}
    ded_sum = sum(i.amount.value for i in r2.deduction_items() if i.name_std != "지방소득세") + 15000
    assert cands == {"주민세": 15000, "공제총액": ded_sum, "실지급액": r2.gross.value - ded_sum}
    for c in linked_candidates(r2):
        store.add_action("set_amount", {"rid": r.record_id, "sha": r.file_sha},
                         {"target": c["target"], "value": str(c["new"])}, "유정", "연동")
    store.add_action("ack", {"rid": r.record_id, "sha": r.file_sha}, {"code": "provisional"}, "유정", "세무사 확정 회신")
    r3 = _find(_run(store), "핏담짐", "박진혁")
    assert r3.status == Status.CONFIRMED and r3.net.value == r2.gross.value - ded_sum
    assert linked_candidates(r3) == []


def test_local_tax_is_10pct_floor_10won_in_all_samples():
    """연동 후보의 근거: 시험 데이터에서 소득세·지방소득세가 함께 있는 74건 모두 지방소득세 = 소득세 × 10%, 10원 미만 버림."""
    from jober_payroll.review import _floor10
    from decimal import Decimal
    n = 0
    for res in process_folder(RAW):
        for r in res.records:
            d = {i.name_std: i.amount.value for i in r.deduction_items() if i.amount.value is not None}
            if d.get("소득세", 0) > 0 and "지방소득세" in d:
                assert d["지방소득세"] == _floor10(d["소득세"] * Decimal("0.1")), (res.file, r.employee.name)
                n += 1
    assert n == 74


def test_action_on_old_file_version_is_not_applied(store):
    """같은 이름으로 고친 대장을 다시 올리면(파일 지문이 다르면) 이전 버전에 했던 조치는 적용하지 않는다."""
    r = _find(_run(store), "여울담", "김나람")
    store.add_action("ack", {"rid": r.record_id, "sha": "oldversion00"}, {"code": "negative"}, "유정", "이전 버전")
    base = next(i for i in r.items if i.name_std == "기본급")
    store.add_action("set_amount", {"rid": r.record_id, "sha": "oldversion00"},
                     {"target": f"지급:{base.name_raw}", "value": "1"}, "유정", "이전 버전")
    r2 = _find(_run(store), "여울담", "김나람")
    assert r2.status == Status.REVIEW and len(r2.stale) == 2
    assert next(i for i in r2.items if i.name_std == "기본급").amount.value == base.amount.value


def test_employee_copy_uses_official_names():
    """직원 배부용 명세서(PDF 원문 HTML)는 공식 명칭만: '갑근세'·'주민세' 대신 소득세·지방소득세."""
    from jober_payroll.export import statement_html
    res = next(x for x in process_folder(RAW) if "핏담짐" in x.file)
    html = statement_html(res.records[0], {"show_raw_names": True})
    assert "소득세" in html and "지방소득세" in html
    assert "갑근세" not in html and "주민세" not in html


def test_same_ledger_pdf_and_excel(store):
    """말랑솔 PDF(출력본)와 엑셀(원본)을 금액으로 같은 장부로 찾는다. PDF는 보류 3, 엑셀은 같은 4명 모두 확정."""
    from jober_payroll.review import same_ledger
    res = {r.file: r for r in _run(store)}
    led = same_ledger(res)
    pdf = "말랑솔분식_급여대장_2026-11.pdf"
    assert set(led) == {pdf}                         # 다른 파일끼리는 같은 장부로 묶이지 않음
    assert led[pdf]["other_file"] == "말랑솔분식_급여대장_2026-11.xlsx"
    assert (led[pdf]["n"], led[pdf]["pdf_hold"], led[pdf]["other_confirmed"], led[pdf]["other_hold"]) == (4, 3, 4, 0)


def test_weekly_hours_needs_rate_when_source_has_none(store):
    """해솔빛 장민아: 원본 PDF에 시급 칸이 없다 → 주 소정근로시간만 넣으면 계산 불가로 보류, 근로계약서 시급까지 넣으면 재현돼 확정."""
    r = _find(_run(store), "해솔빛", "장민아")
    assert "시급" not in r.attendance
    t = {"rid": r.record_id, "sha": r.file_sha}
    store.add_action("set_att", t, {"key": "주근무시간", "value": "20"}, "유정", "근로계약서")
    assert _find(_run(store), "해솔빛", "장민아").status == Status.REVIEW
    store.add_action("set_att", t, {"key": "시급", "value": "10500"}, "유정", "근로계약서")
    x = _find(_run(store), "해솔빛", "장민아")
    assert x.status == Status.CONFIRMED, x.questions
    wk = next(i for i in x.items if i.name_std == "주휴수당")
    assert "시급 10,500원" in wk.calc_basis and "주 20시간" in wk.calc_basis


def test_weekly_rule_with_rate(store):
    r = _find(_run(store), "해솔빛", "장민아")
    store.add_rule("weekly_hours", {"workplace": r.workplace, "name": r.employee.name, "birth": r.employee.birth or "",
                                    "hours": "20", "rate": "10500"}, "유정", "근로계약서", {"rid": r.record_id})
    x = _find(_run(store), "해솔빛", "장민아")
    assert x.status == Status.CONFIRMED and x.confirmed_by == "담당자 확인"


def test_escalate_staff_question_to_office(store):
    """담당자 몫 사유라도 '사무소에 묻기'를 누르면 사무소 확인 요청문에 들어간다."""
    res = _run(store)
    f = next(x for x in res if "해솔빛" in x.file)
    assert office_inquiry(f)["n"] == 0
    r = _find(res, "해솔빛", "장민아")
    store.add_action("escalate", {"rid": r.record_id, "sha": r.file_sha}, {"code": "weekly_hours"}, "유정", "계약서로 안 맞음")
    f2 = next(x for x in _run(store) if "해솔빛" in x.file)
    inq = office_inquiry(f2)
    assert inq["n"] == 1 and "장민아" in inq["text"] and "주휴" in inq["text"]
    assert _find(_run(store), "해솔빛", "장민아").status == Status.REVIEW     # 묻기만으로 풀리지 않음


def test_draft_signal_locks_only_review_request_file(store):
    """'세무사님 확인 부탁드려요'(책여울 A1)만 검토 요청본으로 잡는다. 핏담짐 '확인 전 임시 금액'은 직원별 보류로 이미 처리하므로 제외."""
    from jober_payroll.review import draft_open, final_confirmation
    res = _run(store)
    flagged = {x.file: x.signals for x in res if x.signals}
    assert list(flagged) == ["책여울스터디카페_급여대장_11월_최종_수정2.xlsx"]
    assert "확인 부탁" in flagged["책여울스터디카페_급여대장_11월_최종_수정2.xlsx"][0]["text"]
    f = next(x for x in res if x.signals)
    assert draft_open(f, store) and final_confirmation(f, store) is None
    store.add_action("confirm_final", {"file": f.file, "sha": "oldversion00"}, {}, "유정", "이전 버전")   # 다른 버전 확인은 무효
    assert draft_open(f, store)
    store.add_action("confirm_final", {"file": f.file, "sha": f.sha}, {}, "유정", "세무사 회신")
    assert not draft_open(f, store)
    # 확정 판정 숫자는 바뀌지 않는다 (잠금은 발송 단계에서만)
    assert sum(r.status == Status.CONFIRMED for r in f.records) == 4


def test_classify():
    assert classify("사업장명 근거가 원본에 없음 — 담당자가 지정 필요").code == "workplace"
    assert classify("지급 항목합과 지급총액이 200,000원 다름 — 메모 '식대 20만 포함'에 근거한 후보: x").code == "memo"
    assert classify("소득세이(가) 음수(-52,300) — 연말정산·중도정산 환급인지 확인").code == "negative"


def test_original_window_highlights_cells(store):
    res = _run(store)
    f = next(x for x in res if "여울담" in x.file)
    r = _find(res, "여울담", "함가아")
    w = original_window(os.path.join(RAW, f.file), r, f.tables)
    assert w and any(c["state"] == "hit" for row in w["rows"] for c in row["cells"])
    p = next(x for x in res if "핏담짐" in x.file)            # 전치형 표
    r = p.records[0]
    w = original_window(os.path.join(RAW, p.file), r, p.tables)
    assert w and w["transposed"]
