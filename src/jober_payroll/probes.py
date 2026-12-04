"""루프용 탐침(probe): 아직 시험해 보지 않은 '처음 보는 모양'을 하나씩 만들어 기대한 대로 읽는지 본다.

모든 탐침은 카페소라결 배포 가상 데이터 5명을 바탕으로 모양만(또는 일부러 위험하게) 바꾼다 → 정답이 분명하다.
- expect="confirm": 원본과 같은 값으로 5명 모두 읽고, 원본처럼 확정돼야 함
- expect="hold":    확정되면 안 됨 (틀릴 위험이 있는 모양) — 몇 명을 읽든 확정 0
- expect="hold_only": 지정한 사람만 보류, 나머지는 원본처럼 확정

탐침을 고칠 수 없으면 known_gap에 이유를 적는다 (점수표에 '알려진 구멍'으로 남는다).
루프 규칙: docs/../LOOP.md
"""
from __future__ import annotations

import csv
import io
import os
from dataclasses import dataclass, field

import openpyxl

from .grid import read_text

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
RAW = os.path.join(REPO, "data", "raw")
BASE = "카페소라결_급여대장_2026-11"


@dataclass
class Probe:
    name: str
    build: callable            # (dir) -> path
    expect: str = "confirm"    # confirm | hold | hold_only
    who: tuple = ()            # hold_only 대상
    known_gap: str = ""        # 못 고친 이유 (있으면 점수표에서 '알려진 구멍')
    since: str = ""            # 추가한 루프 회차
    rename: dict = field(default_factory=dict)   # 탐침이 바꾼 이름 {원래: 새} → 정답 대조에 반영
    validate: callable = None  # 금액을 일부러 바꾼 탐침: (records) -> (ok, why, 틀린 확정 수). 있으면 기대·정답 대조 대신 이것


def cafe():
    """(제목, 헤더, 직원 행들, 합계 행)."""
    text, _ = read_text(os.path.join(RAW, BASE + ".csv"))
    rows = list(csv.reader(io.StringIO(text)))
    body = [r for r in rows[2:] if r and r[0] != "합계"]
    total = next(r for r in rows[2:] if r and r[0] == "합계")
    return rows[0][0], rows[1], body, total


def num(x):
    t = str(x).replace(",", "").strip()
    if not t:
        return None
    try:
        return int(t)
    except ValueError:
        try:
            return float(t)
        except ValueError:
            return x


def write_csv(d, rows, name=BASE + ".csv"):
    p = os.path.join(d, name)
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(rows)
    return p


def write_xlsx(d, rows, name=BASE + ".xlsx", numeric=True, after=None):
    """rows: 2차원 목록. numeric이면 숫자 글자를 숫자로. after(ws): 병합·서식 등 마무리."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "급여대장"
    for r in rows:
        ws.append([num(x) if numeric and isinstance(x, str) and x and k > 2 else (x if x != "" else None)
                   for k, x in enumerate(r)])
    if after:
        after(ws)
    p = os.path.join(d, name)
    wb.save(p)
    return p


PROBES: list[Probe] = []


def probe(**kw):
    def deco(fn):
        PROBES.append(Probe(name=kw.pop("name", fn.__name__), build=fn, **kw))
        return fn
    return deco
