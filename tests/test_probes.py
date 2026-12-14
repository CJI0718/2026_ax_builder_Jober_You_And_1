"""루프 탐침 (src/jober_payroll/probe_set.py): 각 탐침이 기대대로 읽혀야 한다. 알려진 구멍은 xfail.
점수표: python -m jober_payroll.scoreboard  /  규칙: LOOP.md
"""
import os

import pytest

from jober_payroll import scoreboard
from jober_payroll.stress import RAW

pytestmark = pytest.mark.skipif(not os.path.isdir(RAW), reason="data/raw 없음")


@pytest.fixture(scope="module")
def results():
    return {p["probe"]: p for p in scoreboard.score_probes()}


def _names():
    scoreboard._import_probes()
    from jober_payroll.probes import PROBES
    return [(p.name, p.known_gap) for p in PROBES]


@pytest.mark.parametrize("name,gap", _names())
def test_probe(name, gap, results):
    r = results[name]
    assert r["wrong"] == 0, f"틀린 확정: {r['why']}"
    if gap:
        pytest.xfail(f"알려진 구멍: {gap}")
    assert r["ok"], r["why"]
