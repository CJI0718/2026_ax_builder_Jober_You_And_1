"""전월과 당월 합계가 각각 맞아도 전월 금액으로 당월 명세서를 만들지 않는다."""
from io import BytesIO
from pathlib import Path
import sys

import pytest

from jober_payroll import grid
from jober_payroll.extract import extract_file
from jober_payroll.period_columns import references, retarget
from jober_payroll.workbook_trials import measure
from test_delivery import company

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from bench_period_columns import make, STYLES, ONLY  # noqa: E402


@pytest.mark.parametrize("style", STYLES)
def test_ledger_with_adjacent_reference_amounts(tmp_path, style):
    for coded, modes in [(False, ("rule",)), (True, ("cascade", "react"))]:
        path, data, spec = make(tmp_path, 275193, STYLES.index(style), style, coded)
        for mode in modes:
            result = measure(tmp_path, data, path, spec, mode, "정상")
            assert not result["exceptions"] and result["wrong_confirmed"] == 0
            if style in ONLY or coded:
                assert result["confirmed"] == 0
            if style not in ONLY:
                assert result["target"] == result["exact"] == result["read"]


def test_do_not_choose_between_two_current_columns_or_hidden_cells(tmp_path):
    path = tmp_path / "가상급여.csv"
    path.write_text("성명,기본급,기본급(전월),기본급(당월),P02(전월),P02,실지급액(연간 누계),실지급액\n",
                    encoding="utf-8-sig")
    sheet = grid.load(str(path))[0]
    sheet.hidden_cols.add(6)
    assert references(sheet, 1) == {3: None, 5: None, 7: 8}
    with pytest.raises(ValueError, match="비교용"):
        retarget(sheet, 2, [{"c": 3, "role": "pay"}])


def test_preserve_code_and_tax_qualifiers(tmp_path):
    path = tmp_path / "조건.csv"
    path.write_text("성명,P1_2(전월),P12,식대(과세),식대(비과세)(전월),기본급 (전월) (원),기본급,"
                    "Gross Pay (Previous Month),Gross Pay,실지급액(전월대비),실지급액\n", encoding="utf8")
    assert references(grid.load(str(path))[0], 1) == {2: None, 5: None, 6: 7, 8: 9, 10: 11}


@pytest.mark.parametrize("label", ["식대(전월 소급분)", "소득세(전월 정산)", "전월 환급", "전월 차액",
                                  "기본급(전월 누락 추가)", "기본급(전월 재지급)", "식대(전월 미지급)"])
def test_adjustments_are_not_history_columns(tmp_path, label):
    path = tmp_path / "대장.csv"
    path.write_text(f"성명,기본급,소득세,식대,{label},실지급액\n", encoding="utf-8-sig")
    assert not references(grid.load(str(path))[0], 1)


@pytest.mark.parametrize("url", ["/m/upload", "/upload"])
def test_upload_explains_why_reference_only_file_cannot_be_sent(company, tmp_path, url):
    run, mobile, c, _ = company
    path, _, _ = make(tmp_path, 6045, 0, "그룹전월만", False)
    assert not extract_file(str(path)).records
    result = c.post(url, data={"file": (BytesIO(path.read_bytes()), "전월비교.xlsx")}, follow_redirects=True)
    assert result.status_code == 200
    page = c.get("/?pick=1")
    assert "당월 지급·공제·실지급액" in page.text
    if url == "/m/upload":
        assert "당월 지급·공제·실지급액" in result.text
    assert not run.read_log()
