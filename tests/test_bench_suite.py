"""합성 입력 대조 시 조건별 실패가 실제로 실패로 기록되는지 확인한다."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import bench_suite as bench


@pytest.mark.parametrize("family,extra,expected,broken", [
    ("book", {}, "normal", {"read": 2}),
    ("csv", {}, "normal", {"wrong_confirmed": 1}),
    ("paired", {"scenario": "세 값"}, "normal", {"confirmed": 1}),
    ("numbered", {"scenario": "숨긴 초안"}, "normal", {"errors": {"숨긴 행": 1}}),
    ("column", {"matched_view": 3, "errors": 0}, "normal", {"matched_view": 2}),
    ("agent", {"fault": "연결끊김"}, "normal", {"error": "ConnectionError"}),
    ("agent", {"target": 0, "read": 0, "exact": 0, "fault": "후보없음"}, "abstain", {"read": 1}),
    ("context", {"scenario": "회사명 충돌", "exact": 0, "blocked": 3}, "conflict", {"blocked": 2}),
    ("bilingual", {"scenario": "보험 뒤바뀜", "exact": 0, "blocked": 3}, "conflict", {"blocked": 2}),
    ("row", {"scenario": "행의 지급일 공란", "exact": 0, "blocked": 3}, "conflict", {"blocked": 2}),
    ("header", {"scenario": "코드만", "exact": 0}, "unlabelled", {"confirmed": 1}),
    ("sheet", {"scenario": "다른 코드", "exact": 2, "read": 2, "missing": 1, "warning": 1}, "unmapped", {"warning": 0}),
    ("period", {"reference_only": True, "read": 0, "exact": 0}, "reference_only", {"read": 1}),
    ("period", {"reference_only": False}, "normal", {"exact": 2}),
])
def test_expected_outcome(family, extra, expected, broken):
    row = {"mode": "rule", "read": 3, "exact": 3, "target": 3, "confirmed": 0, **extra}
    assert bench.category(family, row) == expected
    assert bench.failure(family, row, expected) is None
    assert bench.failure(family, {**row, **broken}, expected)
    assert bench.failure(family, {**row, "confirmed": 1, "mode": "react"}, expected)


def test_stop_file_halts_without_recording_partial_group(tmp_path, monkeypatch):
    from argparse import Namespace
    from io import StringIO
    import json

    stop = tmp_path / "stop"
    report = StringIO()

    def one(*args):
        stop.touch()
        yield {}
        pytest.fail("중단 요청 뒤에 다음 입력을 만들었습니다.")

    monkeypatch.setattr(bench, "trials", one)
    options = Namespace(seed=4, rounds=2, count=16, only=bench.FAMILIES, stop_file=stop)
    assert bench.run(options, report) == 130
    assert json.loads(report.getvalue()) == dict(event="stopped", seed=4, family="csv", index=1)
