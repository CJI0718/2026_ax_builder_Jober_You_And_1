"""월별 시트, 섞인 양식, 숨김 초안과 임의 열 이동 시 입력 경계."""
from dataclasses import replace
import random

from openpyxl import load_workbook
import pytest

from jober_payroll import pipeline, review, sheets, sheet_trials as bench
from jober_payroll.llm import assist, layout, views
from jober_payroll.schema import Status


def _case(folder, scenario, index=0):
    rng = random.Random(512)
    one = replace(bench.case(rng, 0), sheet="급여 8월", period="2026-08", pay_date="2026-09-04")
    two = replace(bench.case(rng, 7), sheet="다음 달", period="2026-09", pay_date="2026-10-04", first=one.first + 2)
    return bench.make(folder, index, scenario, one, two)


def test_random_sheet_controls_and_moved_coordinates(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")
    rows = list(bench.run(tmp_path, 56789, 4))
    assert len(rows) == 32
    for row in rows:
        assert not (row["exceptions"] or row["extra"] or row["wrong_confirmed"] or row["errors"]), row
        if row["scenario"] == "다른 코드":
            assert 0 < row["exact"] == row["read"] < row["target"] and row["warning"] == 1
        else:
            assert row["exact"] == row["target"] and not row["warning"], row
        if row["mode"] != "rule":
            assert row["confirmed"] == 0


@pytest.mark.parametrize("index", [0, 1])
def test_hidden_draft_never_leaks_into_views_or_locks_visible_records(tmp_path, monkeypatch, index):
    monkeypatch.setenv("JOBER_LLM", "0")
    path, _, target = _case(tmp_path, "숨긴 초안", index)
    book = load_workbook(path)
    hidden = book["다음 달"]
    hidden["A2"] = "초안, 확인 부탁"
    hidden.cell(1000000, 500, "오래된 양식")
    book.save(path)
    book.close()
    res = pipeline.process_file(str(path))
    assert not res.errors and not res.signals
    assert len(res.records) == len(target["급여 8월"].rows)
    assert any("숨긴 시트" in s for s in res.skipped)
    assert set(views.views(str(path))) == {"grid:급여 8월", "grid:월간 요약"}


@pytest.mark.parametrize("fault", ["사업장", "총액", "코드", "제목", "중복열"])
def test_no_transfer_across_companies_or_incomplete_sheets(tmp_path, fault):
    path, spec, target = _case(tmp_path, "행열 이동")
    book = load_workbook(path)
    second = book["다음 달"]
    data = target["다음 달"]
    if fault == "사업장":
        second["A1"] = second["A1"].value.replace("가상카페", "별개식당")
    elif fault == "총액":
        second.cell(data.first, data.cols["실지급액"]).value += 1
    elif fault == "코드":
        second.cell(data.first - 1, data.cols["식대"], "확인할코드")
    elif fault == "제목":
        second["A1"] = "급여대장"
    elif fault == "중복열":
        second.cell(data.first - 1, 15, second.cell(data.first - 1, data.cols["식대"]).value)
    book.save(path)
    book.close()
    # 모델이 두 시트에 동일 좌표로 읽으라고 해도 원본의 열과 근거에 맞지 않으면 중단한다.
    spec["views"].append("grid:다음 달")
    vs = views.views(str(path))
    ev = layout.evaluate(spec, vs)
    assert ev["unread_money_rows"] and ev["coverage"] < 1 and not assist._good(ev)
    ap = layout.apply(spec, vs)
    assert {r.row_source.sheet for r in ap.records} == {"급여 8월"}
    assert all(any(review.classify(q).code == "unread_sheet" for q in r.questions) for r in ap.records)


def test_unread_second_sheet_does_not_silently_confirm_first(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBER_LLM", "0")
    path, _, target = _case(tmp_path, "혼합 범례")
    second = target["다음 달"]
    book = load_workbook(path)
    ws = book["다음 달"]
    ws.delete_rows(second.first + len(second.rows) + 1, 20)
    book.save(path)
    book.close()
    res = pipeline.process_file(str(path))
    pipeline.finish([res])
    assert len(res.records) == len(target["급여 8월"].rows)
    assert all(r.status == Status.REVIEW and any(sheets.MISSING in q for q in r.questions) for r in res.records)
    assert any("다음 달" in s and sheets.MISSING in s for s in res.skipped)
    assert not any("월간 요약" in s and sheets.MISSING in s for s in res.skipped)


def test_app_review_links_second_sheet_and_retains_only_relevant_skip_notices(tmp_path):
    from jober_payroll.llm import config
    path, spec, target = _case(tmp_path, "행열 이동")
    res = pipeline.extract_file(str(path))
    summary = assist.assist(str(path), res, transport=bench._script(spec, "정상"),
                            cfg=config.Config(mode="cascade", cache=False), log_dir=str(tmp_path))
    assert summary["adopted"]
    assert {t.sheet: t.n_records for t in res.tables} == {k: len(v.rows) for k, v in target.items()}
    assert not any("직원 표 헤더" in x and "월간 요약" not in x for x in res.skipped)
    for r in res.records:
        w = review.original_window(str(path), r, res.tables)
        assert w["sheet"] == r.row_source.sheet
        assert all(it.amount.source in w["positions"] for it in r.items)
