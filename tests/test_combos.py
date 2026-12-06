"""함정 겹치기 탐침 (src/jober_payroll/combos.py): 버릇 하나씩 + 무작위 3~4개 조합에서 틀린 확정 0, 기대대로 읽힘.
전체(두 개 조합 전부 + 무작위 150)는 점수표에서: python -m jober_payroll.scoreboard  또는  python -m jober_payroll.combos
"""
import os
import tempfile

import pytest

from jober_payroll import combos as C
from jober_payroll.stress import RAW

pytestmark = pytest.mark.skipif(not os.path.isdir(RAW), reason="data/raw 없음")

_LIST = [c for c in C.combos(40, seed=3) if len(c) != 2]   # 하나씩 39 + 무작위 40 (빠르게)


@pytest.mark.parametrize("combo", _LIST, ids=["+".join(c) for c in _LIST])
def test_combo(combo):
    r = C.judge(combo, tempfile.mkdtemp(prefix="combo_"))
    assert r["wrong"] == 0, r["why"]
    assert r["ok"], r["why"]


def test_generator_rules():
    assert not C.valid(("as_csv", "hidden_row"))             # csv에는 숨김 행이 없음
    assert not C.valid(("as_csv", "csv_tab"))                # 형식은 하나
    assert not C.valid(("deductions_negative_sign", "tax_refund_negative"))
    assert C.valid(("total_on_top", "total_row_typo"))       # 14회차에 찾은 틀린 확정 조합
