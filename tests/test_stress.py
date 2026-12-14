"""넓힌 처음 보는 양식 세트 (python -m jober_payroll.stress) 를 회귀 테스트로 고정한다.

지키는 선: 54개 파일 어디서도 **틀린 확정 0**, **표를 못 찾아 0건인 파일 0**.
늘린 것 (2026-11-30, 낱말 규칙 + 성명 열 내용 추론 + 카드형 라벨): 원본만큼 확정 22 → 52.
"""
import os

import pytest

from jober_payroll import stress
from jober_payroll.schema import Status

pytestmark = pytest.mark.skipif(not os.path.isdir(stress.RAW), reason="data/raw 없음")


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    return stress.run(out=str(tmp_path_factory.mktemp("stress")), quiet=True)


def test_no_wrong_confirm_anywhere(rows):
    bad = [(m["file"], m["wrong"]) for m in rows if m["wrong"]]
    assert bad == []


def test_every_file_finds_its_table(rows):
    assert [m["file"] for m in rows if m["n"] == 0] == []


def test_most_variants_confirm_as_much_as_original(rows):
    full = sum(1 for m in rows if m["ok"] >= m["base_ok"] and m["n"])
    n_fmt = len(os.listdir(stress.FIXTURES)) if os.path.isdir(stress.FIXTURES) else 0
    assert len(rows) == 54 + n_fmt and full >= 52 + n_fmt


def test_card_layout_with_renamed_name_label(tmp_path):
    src = os.path.join(stress.RAW, "2026년11월(급여) 들꽃여울 급여지급명세서.xlsx")
    dst = str(tmp_path / "2026년11월(급여) 들꽃여울 급여지급명세서_v.xlsx")
    assert stress.variant_xlsx(src, dst, mapping={"성명": "근로자명"}) > 0
    recs = stress._read(dst).records
    assert len(recs) == 3 and all(r.status == Status.CONFIRMED for r in recs)
