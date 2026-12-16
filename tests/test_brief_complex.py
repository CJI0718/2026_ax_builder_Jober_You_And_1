"""오프라인 검증 브리핑에서는 전후가 같은 표본일 때만 숫자를 붙인다."""
import csv

import pytest

from scripts import brief_complex as brief
from scripts.report_formats import COLUMNS


def tables(tmp_path, *, override=None, duplicate=False, omit=False):
    path = tmp_path / "results.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        out = csv.DictWriter(f, fieldnames=COLUMNS)
        out.writeheader()
        base = dict.fromkeys(COLUMNS, 0)
        base.update(실행="paper_hold_base", 시드=10, 형식="pdf", 배치="cards", 조건="normal", 파일=4)
        base["기대 내역"] = 24
        base["값과 위치 일치"] = 16
        out.writerow(base)
        if duplicate:
            out.writerow(base)
        if not omit:
            after = dict(base, 실행="paper_hold_a")
            after["값과 위치 일치"] = 24
            out.writerow({**after, **(override or {})})
    return path


def test_paired_review_metrics(tmp_path):
    data = brief.comparisons(tables(tmp_path))
    group, = data["groups"]
    assert group["seed"] == 10
    row, = group["rows"]
    assert row["counts"] == [4, 24]
    index = data["metrics"].index("값과 위치 일치")
    assert (row["before"][index], row["after"][index]) == (16, 24)


@pytest.mark.parametrize("column,value", [
    ("시드", 11), ("형식", "hwp"), ("조건", "net"), ("배치", "groups"), ("파일", 5), ("기대 내역", 25)
])
def test_do_not_compare_different_samples(tmp_path, column, value):
    with pytest.raises(ValueError):
        brief.comparisons(tables(tmp_path, override={column: value}))


def test_missing_or_duplicate_measurement(tmp_path):
    assert not brief.comparisons(tables(tmp_path, omit=True))["groups"]
    with pytest.raises(ValueError, match="중복"):
        brief.comparisons(tables(tmp_path, duplicate=True))
