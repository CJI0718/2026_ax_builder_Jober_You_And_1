"""엑셀·CSV·PDF 밖의 형식 (2026-11-30): 워드·한글(hwpx·hwp)·옛 엑셀·그림·스캔본.

시험 파일은 tests/data/formats (python -m jober_payroll.make_fixtures 로 한 번 만들어 둔 것).
금액은 카페소라결 배포 가상 데이터 5명 → 정답 = 카페소라결 csv를 읽은 결과.
"""
import glob
import os

import pytest

from jober_payroll import ocr
from jober_payroll.schema import Status
from jober_payroll.stress import FIXTURES, RAW, _key, _read, _sig

pytestmark = pytest.mark.skipif(not os.path.isdir(FIXTURES) or not os.path.isdir(RAW), reason="시험 파일 없음")


@pytest.fixture(scope="module")
def truth():
    return {_key(r): _sig(r) for r in _read(os.path.join(RAW, "카페소라결_급여대장_2026-11.csv")).records}


def _one(tag):
    return glob.glob(os.path.join(FIXTURES, f"*{tag}"))[0]


@pytest.mark.parametrize("tag", ["_워드.docx", "_한글.hwpx", "_한글.hwp", "_옛엑셀.xls"])
def test_office_formats_read_exactly(tag, truth):
    recs = _read(_one(tag)).records
    assert len(recs) == 5
    assert all(r.status == Status.CONFIRMED for r in recs)
    assert all(truth[_key(r)] == _sig(r) for r in recs)


def test_hwp_source_points_to_table_cell():
    r = _read(_one("_한글.hwp")).records[0]
    assert "표1" in r.gross.source.label()


@pytest.mark.skipif(ocr.engine_name() is None, reason="이 PC에 OCR 엔진 없음")
@pytest.mark.parametrize("tag", ["_표그림.png", "_스캔사진.png", "_스캔본.pdf"])
def test_ocr_never_auto_confirms(tag, truth):
    recs = _read(_one(tag)).records
    assert len(recs) >= 3
    assert not any(r.status == Status.CONFIRMED for r in recs)
    assert all(any("스캔본(OCR)" in q for q in r.questions) for r in recs)


def test_ocr_number_fix_is_narrow():
    f = ocr.fix_number
    assert f("13.970") == "13,970" and f("3|820") == "3,820" and f("11이970") == "11,970" and f("1,093.920") == "1,093,920"
    for keep in ("127.5", "28.8", "80.10.03", "기본급", "2,92이000"):
        assert f(keep) == keep
    assert ocr.join_number("11", "000") == "11,000" and ocr.join_number("홍", "000") is None


def test_unknown_extension_is_rejected(tmp_path):
    from jober_payroll.grid import load
    p = tmp_path / "x.key"
    p.write_bytes(b"x")
    with pytest.raises(ValueError):
        load(str(p))
