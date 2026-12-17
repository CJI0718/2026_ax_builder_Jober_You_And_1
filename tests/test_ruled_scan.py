"""스캔 표의 칸 선(ruled)과 마감 묶음 잇기(closing). 팀원 시험 2차 06·08과 같은 모양 + 그린 표."""
import glob
import json
import os

import pytest
from PIL import Image, ImageDraw

from jober_payroll import closing, ocr, ruled
from jober_payroll.extract import FileResult
from jober_payroll.grid import Cell, Grid
from jober_payroll.pipeline import finish, process_file
from jober_payroll.schema import SourceRef

DIR = os.path.join(os.path.dirname(__file__), "..", "data", "test_ledgers_20261215")


def drawn(angle=0.0, fill=None, color="#888"):
    im = Image.new("RGB", (1800, 1000), "white")
    d = ImageDraw.Draw(im)
    for r in range(7):
        for c in range(6):
            box = (100 + 260 * c, 200 + 80 * r, 360 + 260 * c, 280 + 80 * r)
            d.rectangle(box, fill=fill if fill and r == 0 else None, outline=color, width=3)
            d.text((box[0] + 60, box[1] + 25), "123,456", font_size=32, fill="white" if fill and r == 0 else "black")
    return im.rotate(angle, resample=Image.BICUBIC, fillcolor="white")


@pytest.mark.parametrize("angle,fill", [(0, None), (0.3, None), (-0.4, "#234"), (0, "#e8e8e8")])
def test_lines_become_cells(angle, fill):
    tables = ruled.find(drawn(angle, fill))
    assert [(len(t.ys) - 1, len(t.xs) - 1) for t in tables] == [(7, 6)]


def test_no_lines_no_table():
    im = Image.new("RGB", (1800, 1000), "white")
    d = ImageDraw.Draw(im)
    for r in range(8):
        d.text((100, 100 + 90 * r), "기본급 3,210,000   식대 200,000   지급총액 3,410,000", font_size=40, fill="black")
    assert ruled.find(im) == []


def test_choice_only_uses_what_was_read():
    assert ruled.choose(["20,000", "200,000", "20,000"]) == ("20,000", ["200,000"])
    assert ruled.choose(["20,000", "200,000", "20,000"], fit=lambda v: v == "200,000") == ("200,000", ["20,000"])
    assert ruled.choose(["", "", ""]) == ("", [])


def test_glyph_fix_needs_exact_commas():
    assert ruled._glyph("2,99이000") == "2,990,000"
    assert ruled._glyph("99이00") == "99이00"


def test_words_in_a_cell_join_left_to_right():
    w = lambda t, x0, x1, y: {"text": t, "x0": x0, "x1": x1, "top": y, "bottom": y + 30}  # noqa: E731
    assert ruled._text([w("50,000", 20, 100, 9), w("1", 5, 12, 12)]) == "150,000"


def lines(name, rows):
    g = Grid("x.pdf", name, kind="pdf", nrows=len(rows), ncols=8)
    for r, row in enumerate(rows, 1):
        for c, v in enumerate(row, 1):
            g.cells[r, c] = Cell(v, SourceRef("x.pdf", page=int(name[1:]), row=r, col=c, raw_text=v))
    return g


def closing_case(rule, ded="400,000"):
    from decimal import Decimal
    from jober_payroll.schema import Amount, Employee, ItemKind, LineItem, PayrollRecord
    import inspect
    ref = SourceRef("x.pdf", page=1, row=2, col=3)
    need = {k: None for k, p in inspect.signature(PayrollRecord).parameters.items() if p.default is inspect._empty}
    rec = PayrollRecord(**{**need, "file": "x.pdf", "employee": Employee("가나다", emp_no="A-100"),
                           "items": [LineItem(ItemKind.PAY, "기본급", "기본급", Amount(Decimal(3000000), ref))]})
    rec.gross = Amount(Decimal(3000000), ref)
    rec.notes, rec.questions = [], []
    res = FileResult("x.pdf", "pdf", records=[rec])
    grids = [lines("p2", [["사번", "사회보험", "소득세", "공제원액", "사업주 부담분"],
                          ["A-100", "300,000", "100,000", ded, "310,000"]]),
             lines("p3", [["추가 정산 전표 금액 단위 천 원"], [rule], ["전표번호 사번 결재 상태 계정 증감액 (천 원) 사유"],
                          ["J-01 A-100 승인 지급조정 (37.50) 정정"], ["J-02 A-100 반려 공제정산 75.00 보류 사유"]])]
    closing.join(grids, res)
    return rec


def test_only_approved_slips_are_added():
    rec = closing_case("승인 전표만 반영합니다. 정기분 원장은 추가 정산 전표 반영 전 금액입니다.")
    assert (rec.gross.value, rec.deduction_total.value, rec.net.value) == (2962500, 400000, 2562500)
    assert any("승인된 지급조정" in q for q in rec.questions)
    assert any(q.startswith(closing.CHECK) for q in rec.questions)


def test_slips_without_a_rule_are_asked_not_added():
    rec = closing_case("정산 내역")
    assert (rec.gross.value, rec.net.value) == (3000000, 2600000)
    assert any("아직 더하지 않음" in q for q in rec.questions)


def test_ledger_that_does_not_add_up_is_not_joined():
    rec = closing_case("정산 내역", ded="410,000")
    assert rec.deduction_total is None and rec.net is None


@pytest.mark.skipif(not ocr.engine_name(), reason="이 컴퓨터에 OCR 엔진이 없음")
@pytest.mark.parametrize("key", ["06", "08"])
def test_team_scans_match_and_stay_held(key):
    res = process_file(glob.glob(os.path.join(DIR, "엔진입력_8종", f"{key}_*"))[0])
    finish([res])
    with open(os.path.join(DIR, "정답지", f"{key}_정답.json"), encoding="utf-8") as f:
        want = {r["사번"]: (r["성명"], r["지급총액"], r["공제총액"], r["실지급액"]) for r in json.load(f)["records"]}
    got = {r.employee.emp_no: (r.employee.name, r.gross.value, r.deduction_total.value, r.net.value) for r in res.records}
    assert got == want
    assert all(r.status.value == "보류" for r in res.records)      # 스캔·이어 읽기는 자동 확정하지 않는다
    if key == "08":
        assert [r.employee.emp_no for r in res.records if any("이체 목록의 금액" in q for q in r.questions)] == ["G-266"]
