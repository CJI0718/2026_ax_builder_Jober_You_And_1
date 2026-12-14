"""실행 기록의 배치표, 실제 셀 범례와 반복 블록을 검증한다."""
from collections import Counter
import random

import openpyxl
import pytest

from jober_payroll import patterns, review, workbook_trials as bench
from jober_payroll.llm import assist, challenge, layout, replay_trials, views
from jober_payroll.pipeline import process_file, finish
from jober_payroll.schema import Status


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")
    monkeypatch.setenv("JOBER_AI_HEADERS", "0")


@pytest.fixture
def cases(tmp_path):
    return {desc[:2]: p for p, desc in challenge.make(str(tmp_path)) if desc[:2] != "C5"}


def test_all_archived_patterns_match_amounts_and_nonzero_labels(tmp_path):
    rows = list(replay_trials.run(tmp_path))
    assert Counter(r["source"] for r in rows) == {"규칙": 4, "저장 배치": 57}
    for r in rows:
        assert r["valid"] and r["n"] == 5 and r["amounts"] and r["labels"] and not r["wrong"], r


def test_stacked_header_uses_original_rows_and_rechecks_identity(cases, tmp_path):
    p = cases["C1"]
    res = process_file(p)
    finish([res])
    r = res.records[0]
    assert all(r.status == Status.REVIEW for r in res.records)
    assert r.gross.source.row == 6 and r.deduction_total.source.row == 7 and r.net.source.row == 8
    window = review.original_window(p, r, res.tables)
    assert {3, 4, 5, 6, 7, 8}.issubset({row["r"] for row in window["rows"]})
    p = cases["C4"]
    res = process_file(p)
    r = res.records[0]
    assert any(review.classify(q).code == "layout_identity" for q in r.questions)
    store = review.Store(str(tmp_path / "review"))
    store.add_action("set_birth", {"rid": r.record_id, "sha": res.sha}, {"value": "1980-10-03"}, "담당자", "명부")
    newer = process_file(p, store)
    assert not any(review.classify(q).code == "layout_identity" for q in newer.records[0].questions)
    assert newer.records[0].employee.birth == "1980-10-03" and not newer.records[1].employee.birth


def test_legend_changes_cache_and_duplicates_never_connect(cases):
    p = cases["C2"]
    fp = assist.fingerprint(p)
    wb = openpyxl.load_workbook(p)
    ws = wb.active
    lines = {ws.cell(r, 1).value: r for r in range(10, ws.max_row + 1)}
    ws.cell(lines["P01"], 2).value = "식대"
    ws.cell(lines["P04"], 2).value = "기본급"
    wb.save(p)
    assert assist.fingerprint(p) != fp
    res = process_file(p)
    assert {i.name_raw: i.name_std for i in res.records[0].items}["P01"] == "식대"
    ws.append(["P01", "기본급"])
    wb.save(p)
    assert not process_file(p).records


def test_missing_card_or_uncovered_amount_is_not_silently_accepted(cases):
    p = cases["C3"]
    wb = openpyxl.load_workbook(p)
    wb.active["C6"] = 85000
    wb.save(p)
    assert not process_file(p).records


def test_hidden_pay_column_needs_review(cases):
    p = cases["C2"]
    wb = openpyxl.load_workbook(p)
    wb.active.column_dimensions["C"].hidden = True
    wb.save(p)
    r = process_file(p)
    assert len(r.records) == 5
    assert all(any("숨긴 열" in q for q in x.questions) and x.status == Status.REVIEW for x in r.records)


def test_hint_never_truncates_employees_and_invalid_metadata_is_rejected(tmp_path):
    data = bench.case(random.Random(10), 0)
    path, spec = bench.workbook(tmp_path, data, 0, True)
    vs = views.views(str(path))
    hinted = dict(spec, last_data_row=data.first + 1, header_rows=[data.first - 1])
    assert len(layout.apply(hinted, vs).records) == len(data.rows)
    for bad in [{"header_rows": 2}, {"last_data_row": 0}, {"last_data_row": True}, {"header_row": data.first}]:
        assert layout.evaluate({**spec, **bad}, vs)["spec_errors"]


def test_irregular_card_spacing_uses_the_original_block_starts(cases):
    p = cases["C3"]
    wb = openpyxl.load_workbook(p)
    wb.active.insert_rows(19, 2)
    wb.save(p)
    vid, grid = next(iter(views.views(p).items()))
    assert patterns.identify(grid, vid).starts[:3] == [3, 21, 37]
    res = process_file(p)
    assert challenge.score(res, challenge.truth())["항목명일치"] == 5
