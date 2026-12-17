"""합계에 맞게 숫자를 바꾸지 않고 OCR의 한 쪽만 다시 선택하는 조건."""
from copy import deepcopy

import pytest

from jober_payroll import grid, ocr
from jober_payroll.schema import SourceRef


def scan(*, header="성명", birth="1990-01-02"):
    g = grid.Grid("p.png", "p1", nrows=4, ncols=8, kind="ocr")
    for i, row in enumerate([[header, "생년월일", "기본급", "식대", "소득세", "지급총액", "공제총액", "실지급액"],
                             ["이직원", birth, "500", "10", "40", "510", "40", "470"],
                             ["한직원", "1991-01-02", "510", "10", "40", "520", "40", "480"],
                             ["정직원", "1992-02-03", "520", "10", "40", "530", "40", "490"]], 1):
        for j, v in enumerate(row, 1):
            if v:
                g.cells[i, j] = grid.Cell(v, SourceRef(g.file, page=1, row=i, col=j, raw_text=v))
    return g


def test_only_valid_dotted_birth_under_known_title():
    g = scan(birth="1990•01-02")
    g.cell(3, 2).value = "1991•02-29"
    g.cell(4, 2).value = "1992•02-03 0"
    g.cell(2, 3).value = "1991•02-03"
    ocr.date_marks(g)
    assert g.get(2, 2) == "1990-01-02" and g.cell(2, 2).ref.raw_text == "1990•01-02"
    assert g.get(3, 2) == "1991•02-29" and g.get(4, 2) == "1992•02-03 0"
    assert g.get(2, 3) == "1991•02-03"
    unknown = scan(header="", birth="1990•01-02")
    ocr.date_marks(unknown)
    assert unknown.get(2, 2) == "1990•01-02"


@pytest.mark.parametrize("reason", ["ok", "amount", "birth", "name", "drop", "swap", "pending", "same"])
def test_choose_complete_page_without_losing_stronger_evidence(reason):
    g = scan()
    old = deepcopy(g)
    old.cell(3, 4).value = "1"
    old.cell(4, 4).value = "1"
    if reason == "amount":
        g.cell(2, 3).value, g.cell(2, 4).value = "490", "20"
    if reason == "birth":
        g.cell(3, 2).value = "1991-01-03"
    if reason == "name":
        g.cell(4, 1).value = "황직원"
    if reason == "drop":
        g.nrows -= 1
    if reason == "swap":
        g.cell(1, 3).value, g.cell(1, 4).value = "식대", "기본급"
    if reason == "pending":
        old.nrows += 1
        old.cells[5, 1] = grid.Cell("정산 미반영", SourceRef(old.file, page=1, row=5, col=1))
    if reason == "same":
        g = deepcopy(old)
    assert ocr.prefer_table(ocr.payroll_rows(old), ocr.payroll_rows(g)) is (reason == "ok")


def test_recover_only_weak_tables_with_a_new_full_page(tmp_path, monkeypatch):
    from PIL import Image
    path = tmp_path/"원본.png"
    Image.new("RGB", (1800, 920), "white").save(path)
    bad = scan(header="")
    good = scan()
    attempts = []
    def read(name, page, path, **opts):
        attempts.append((name, page, opts))
        return good
    monkeypatch.setattr(grid, "ocr_grid", read)
    assert grid.retry_table(good, 1, path) is good
    assert not attempts
    assert grid.retry_table(bad, 1, path) is good
    assert attempts == [("p.png", 1, {"table_width": 1750})]
    assert not bad.cell(1, 1) and "다시 읽었어요" in good.notes[-1]


def test_alt_ocr_cache_never_reuses_default_size(tmp_path, monkeypatch):
    from PIL import Image
    path = tmp_path/"테스트.png"
    Image.new("RGB", (1602, 920), "white").save(path)
    widths = []
    def fake(name):
        with Image.open(name) as im:
            widths.append(im.width)
        return dict(words=[])
    monkeypatch.setattr(ocr, "_CACHE", {})
    monkeypatch.setattr(ocr, "engine_name", lambda: "test")
    monkeypatch.setattr(ocr, "skew_angle", lambda im: 0)
    monkeypatch.setitem(ocr.ENGINES, "test", fake)
    ocr.read_words(path)
    ocr.read_words(path, table_width=1750)
    ocr.read_words(path)
    assert widths == [ocr.TARGET_WIDTH, 1750]
