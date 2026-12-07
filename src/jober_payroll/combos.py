"""함정 겹치기 탐침 (14회차~): 낱개 탐침에서 통과한 모양을 2~4개씩 섞어 자동으로 수백 개 만든다.

실제 사무소 파일은 "세미콜론 CSV + 직책 붙은 이름 + 직원마다 빈 줄"처럼 여러 버릇이 겹친다. 낱개로는 통과해도
겹치면 서로의 안전장치를 깨뜨릴 수 있다 → 지키는 것은 **틀린 확정 0** 하나 (G1).
'기대와 다름'(못 읽음·불필요한 보류)은 점수로만 세고, 루프가 하나씩 골라 고친다.

사용: python -m jober_payroll.combos [N] [--seed S] [--show]   → 결과 요약 + outputs/loop/combos.json
      (점수표 scoreboard 에서도 같은 함수 score_combos 를 부른다)

바탕은 카페소라결 배포 가상 데이터 5명 (probes.cafe). 버릇 하나 = Quirk(이름, 단계, 겹치면 안 되는 표, 필요한 형식, 함수).
함수는 State를 고친다. 단계 순서: 0 값 → 1 순서 → 2 열 끼우기 → 3 헤더 글자 → 4 행 끼우기 → 5 형식.
"""
from __future__ import annotations

import csv
import datetime as dt
import itertools
import json
import os
import random
import re
import sys
import tempfile
from dataclasses import dataclass, field

import openpyxl
from openpyxl.styles import Font

from .probes import BASE, RAW, cafe, num

ORIG = cafe()
NAME = "성명"
NUMERIC = set(ORIG[1][3:])           # 시급 ~ 실수령액
MONEY = set(ORIG[1][8:])
DED = ORIG[1][13:20]                 # 국민 연금 ~ 공제액 계
_NUMLIKE = re.compile(r"^-?[\d,]+(\.\d+)?$")


@dataclass
class Row:
    cells: dict
    hidden: bool = False
    strike: bool = False


@dataclass
class State:
    title: str
    cols: list
    head: dict
    body: list                     # Row 또는 "BLANK" / "HDR" / ("PAGE", 글자)
    tot: dict
    total_top: bool = False
    pre: list = field(default_factory=list)       # 제목과 헤더 사이 (cols 길이에 맞춰 render에서 채움): [("SIGBOX",)]
    under: bool = False                           # 헤더 밑 단위 줄
    post: list = field(default_factory=list)
    lead_blank_rows: int = 0
    lead_blank_col: bool = False
    fmt: str = "xlsx"                             # xlsx | csv | csv; | csv\t
    sheet: str = "급여대장"
    cover: bool = False
    total_label: str = "합계"
    dup_sheet: bool = False
    # 기대
    rename: dict = field(default_factory=dict)    # 원래 이름 → 새 이름 (정답 대조)
    who: set = field(default_factory=set)         # 보류돼야 할 사람 (원래 이름)
    hold_all: bool = False
    missing: set = field(default_factory=set)     # 읽히면 안 되는(못 읽는) 사람


def fresh():
    t, h, b, tot = ORIG
    return State(title=t, cols=list(h), head={c: c for c in h},
                 body=[Row(dict(zip(h, r))) for r in b], tot=dict(zip(h, tot)))


def _emp(s, name):
    return next(r for r in s.body if isinstance(r, Row) and r.cells.get("_orig", r.cells[NAME]) == name)


def _rows(s):
    return [r for r in s.body if isinstance(r, Row)]


@dataclass
class Quirk:
    name: str
    phase: int
    fn: callable
    tags: frozenset = frozenset()        # 같은 태그끼리는 함께 쓰지 않음
    xlsx_only: bool = False
    kind: str = "shape"                  # shape(확정 유지) | hold(지정 보류) | hold_all


QUIRKS: list[Quirk] = []


def quirk(phase, tags=(), xlsx_only=False, kind="shape"):
    def deco(fn):
        QUIRKS.append(Quirk(fn.__name__, phase, fn, frozenset(tags), xlsx_only, kind))
        return fn
    return deco


def _rename(s, old, new):
    r = _emp(s, old)  # noqa
    r.cells.setdefault("_orig", old)
    r.cells[NAME] = new


# ── 0단계: 값

@quirk(0, tags=("name:하현빈",))
def name_with_position(s):
    _emp(s, "하현빈").cells.setdefault("_orig", "하현빈")
    _emp(s, "하현빈").cells[NAME] = "하현빈(점장)"


@quirk(0, tags=("name:하현빈", "name:박나우"))
def fullwidth_space_in_name(s):
    for n, v in (("하현빈", "하현빈　"), ("박나우", " 박나우")):
        _emp(s, n).cells.setdefault("_orig", n)
        _emp(s, n).cells[NAME] = v


@quirk(0, tags=("name:윤동우",))
def foreign_name(s):
    _rename(s, "윤동우", "NGUYEN VAN AN")
    s.rename["윤동우"] = "NGUYEN VAN AN"


@quirk(0, tags=("name:김영우",), kind="hold")
def masked_name(s):
    _rename(s, "김영우", "김*우")
    s.rename["김영우"] = "김*우"
    s.who.add("김영우")


@quirk(0, tags=("ded:민하석",))
def dash_as_zero(s):
    r = _emp(s, "민하석")
    for c in DED:
        r.cells[c] = "-"


@quirk(0, tags=("ded:하현빈",), kind="hold")
def dash_not_zero(s):
    _emp(s, "하현빈").cells["소득세"] = "-"
    s.who.add("하현빈")


@quirk(0, tags=("ded:sign",))
def deductions_negative_sign(s):
    for r in [x.cells for x in _rows(s)] + [s.tot]:
        for c in DED:
            v = r.get(c)
            if v and _NUMLIKE.match(str(v)) and num(v):
                r[c] = f"-{v}"


@quirk(0, tags=("ded:sign", "ded:윤동우"), kind="hold")
def tax_refund_negative(s):
    r = _emp(s, "윤동우").cells
    v = num(r["소득세"])
    r["소득세"] = f"-{v:,}"
    for row in (r, s.tot):
        row["공제액 계"] = f"{num(row['공제액 계']) - 2 * v:,}"
        row["실수령액"] = f"{num(row['실수령액']) + 2 * v:,}"
    s.who.add("윤동우")


@quirk(0.9, tags=("money:suffix",))     # 다른 값 버릇이 숫자를 고친 뒤에 붙인다
def won_suffix(s):
    """금액 칸에 '원' (1,234원)."""
    for r in [x.cells for x in _rows(s)] + [s.tot]:
        for c in MONEY:
            if r.get(c) and _NUMLIKE.match(str(r[c])):
                r[c] = f"{r[c]}원"


@quirk(0, xlsx_only=True, tags=("birth",))
def birth_as_excel_date(s):
    for r in _rows(s):
        v = r.cells["생년월일"]
        yy, mm, dd = (int(x) for x in v.split("."))
        r.cells["생년월일"] = dt.datetime(1900 + yy if yy > 30 else 2000 + yy, mm, dd)


@quirk(0, tags=("title",))
def comma_in_title(s):
    s.title = s.title.replace("카페소라결 성수", "카페소라결, 성수점")


@quirk(0, tags=("unit",), kind="hold_all")
def thousand_won_unit_trap(s):
    """제목에 '(단위: 천원)'인데 금액은 원 단위 → 전원 보류."""
    s.title += " (단위: 천원)"
    s.hold_all = True


@quirk(0, tags=("totrow",), kind="hold_all")
def total_row_typo(s):
    s.tot["지급액 계"] = f"{num(s.tot['지급액 계']) + 1000:,}"
    s.hold_all = True


@quirk(0, tags=("name:박나우", "totrow"), kind="hold_all")
def missing_name_row(s):
    """박나우 성명 칸이 빔 → 그 행은 못 읽음. 나머지 4명도 합계 행과 안 맞아 보류."""
    r = _emp(s, "박나우")
    r.cells["_orig"] = "박나우"
    r.cells[NAME] = ""
    s.missing.add("박나우")
    s.hold_all = True


@quirk(0, xlsx_only=True, tags=("mark:김영우",), kind="hold")
def hidden_row(s):
    _emp(s, "김영우").hidden = True
    s.who.add("김영우")


@quirk(0, xlsx_only=True, tags=("mark:민하석",), kind="hold")
def strike_row(s):
    _emp(s, "민하석").strike = True
    s.who.add("민하석")


# ── 1단계: 순서

@quirk(1, tags=("order:rows",))
def reverse_rows(s):
    s.body.reverse()


@quirk(1, tags=("order:cols",))
def reverse_cols(s):
    s.cols.reverse()


# ── 2단계: 열 끼우기

def _insert_col(s, cid, at, header, val=lambda r, i: "", tot=""):
    s.cols.insert(at, cid)
    s.head[cid] = header
    for i, r in enumerate(_rows(s)):
        r.cells[cid] = val(r, i)
    s.tot[cid] = tot


@quirk(2, tags=("col:spacer",))
def spacer_column(s):
    _insert_col(s, "_sp", s.cols.index("지급액 계"), "")


@quirk(2, tags=("col:no",))
def number_column_first(s):
    _insert_col(s, "_no", 0, "No.", lambda r, i: str(i + 1))


@quirk(2, tags=("col:remark",))
def remarks_column(s):
    notes = {"하현빈": "연장 8h 포함", "윤동우": "11/3 입사"}
    _insert_col(s, "_rm", len(s.cols), "비고", lambda r, i: notes.get(r.cells.get("_orig", r.cells[NAME]), ""))


# ── 3단계: 헤더 글자

@quirk(3, tags=("head:text",))
def unit_in_header(s):
    for c in MONEY:
        s.head[c] += "(원)"


@quirk(3, tags=("head:text",), xlsx_only=True)
def wrapped_headers(s):
    for c in s.cols:
        s.head[c] = s.head[c].replace(" ", "\n")


# ── 4단계: 행 끼우기

@quirk(4, tags=("rows:between",))
def blank_rows_between(s):
    out = []
    for r in s.body:
        out += [r, "BLANK"] if isinstance(r, Row) else [r]
    s.body = out


@quirk(4, tags=("rows:hdr",))
def header_repeated(s):
    k = [i for i, r in enumerate(s.body) if isinstance(r, Row)][2] + 1
    s.body.insert(k, "HDR")


@quirk(4, tags=("rows:hdr",))
def header_repeated_with_page_title(s):
    k = [i for i, r in enumerate(s.body) if isinstance(r, Row)][2] + 1
    s.body[k:k] = [("PAGE", "- 2 -"), "HDR"]


@quirk(4, tags=("rows:total",))
def total_on_top(s):
    s.total_top = True


@quirk(4, tags=("rows:post",))
def signature_footer(s):
    s.post = [[], ["작성자: 김담당"], ["확인", "대표", "(인)"]]


@quirk(4, tags=("rows:pre",))
def signature_box_right(s):
    s.pre.append(("SIGBOX",))


@quirk(4, tags=("rows:under",))
def units_row_under_header(s):
    s.under = True


@quirk(4, tags=("lead:rows",))
def blank_rows_on_top(s):
    s.lead_blank_rows = 2


@quirk(4, tags=("lead:col",))
def blank_col_front(s):
    s.lead_blank_col = True


@quirk(4, tags=("rows:note",))
def star_note_row(s):
    """표 아래 금액이 있는 '*퇴사자 제외' 메모 줄 (합계 행 앞)."""
    s.body.append(("NOTE", "*퇴사자 제외"))


# ── 5단계: 형식·시트

@quirk(5, tags=("fmt",))
def as_csv(s):
    s.fmt = "csv"


@quirk(5, tags=("fmt",))
def csv_semicolon(s):
    s.fmt = "csv;"


@quirk(5, tags=("fmt",))
def csv_tab(s):
    s.fmt = "csv\t"


@quirk(5, tags=("fmt", "title"), xlsx_only=True)
def period_only_in_sheet_name(s):
    s.title = s.title.replace("귀속 2026-11, ", "")     # 다른 버릇이 제목에 붙인 글자는 그대로 (처음엔 통째로 덮어써 '천원' 표기를 지웠다)
    s.sheet = "2026년 11월"


@quirk(5, tags=("sheets",), xlsx_only=True)
def empty_first_sheet(s):
    s.cover = True


@quirk(5, tags=("sheets",), xlsx_only=True, kind="hold_all")
def duplicate_sheet_copy(s):
    s.dup_sheet = True
    s.hold_all = True


# ── 15~19회차 버릇 (밤샘 루프에서 낱개로 먼저 통과시킨 것)

ALL_NAMES = ("name:하현빈", "name:박나우", "name:김영우", "name:민하석", "name:윤동우")


@quirk(0.5, tags=ALL_NAMES + ("names:code",))
def emp_code_prefix(s):
    """성명 칸 앞에 사번 ('A001 하현빈')."""
    for i, r in enumerate(_rows(s)):
        r.cells.setdefault("_orig", r.cells[NAME])
        if r.cells[NAME]:
            r.cells[NAME] = f"A{i + 1:03d} {r.cells[NAME]}"


@quirk(0, tags=("name:하현빈",), xlsx_only=True)
def name_linebreak_position(s):
    _emp(s, "하현빈").cells.setdefault("_orig", "하현빈")
    _emp(s, "하현빈").cells[NAME] = "하현빈\n점장"


@quirk(0, tags=("name:박나우",), xlsx_only=True)
def name_wrapped_narrow(s):
    _rename(s, "박나우", "남궁\n민수")
    s.rename["박나우"] = "남궁민수"


@quirk(0, tags=("ded:sign", "ded:윤동우"), kind="hold")
def accounting_paren_refund(s):
    r = _emp(s, "윤동우").cells
    v = num(r["소득세"])
    r["소득세"] = f"({v:,})"
    for row in (r, s.tot):
        row["공제액 계"] = f"{num(row['공제액 계']) - 2 * v:,}"
        row["실수령액"] = f"{num(row['실수령액']) + 2 * v:,}"
    s.who.add("윤동우")


@quirk(0.8, tags=("money:suffix",))
def decimal_zero_cents(s):
    for r in [x.cells for x in _rows(s)] + [s.tot]:
        for c in MONEY:
            if r.get(c) and _NUMLIKE.match(str(r[c])) and "." not in str(r[c]):
                r[c] = f"{r[c]}.00"


@quirk(0.8, tags=("money:suffix", "fmt:euro", "unit"), kind="hold_all")   # '천원' 함정과는 같이 안 씀: 두 오류가 서로 상쇄돼
                                                                        # '614.040'(천원) = 614,040원으로 값이 실제로 맞아짐 (20회차 확인)
def european_thousands(s):
    """천 단위를 마침표로 ('2.920.000') — 확정되면 안 됨."""
    for r in [x.cells for x in _rows(s)] + [s.tot]:
        for c in NUMERIC:
            if r.get(c) and _NUMLIKE.match(str(r[c])):
                r[c] = str(r[c]).replace(",", ".")
    s.hold_all = True


@quirk(0, tags=("totlabel",))
def total_label_english(s):
    s.total_label = "Total"


@quirk(0, tags=("totlabel",))
def total_label_spaced(s):
    s.total_label = "합 계"


@quirk(0, tags=("birth",))
def rrn_masked_birth(s):
    s.head["생년월일"] = "주민등록번호"
    for r in _rows(s):
        yy, mm, dd = r.cells["생년월일"].split(".")
        r.cells["생년월일"] = f"{yy}{mm}{dd}-{'1' if int(yy) > 30 else '3'}******"


@quirk(0, tags=("title",))
def title_dot_period(s):
    s.title = s.title.replace("귀속 2026-11", "귀속 2026.11").replace("지급일 2026-11-25", "지급일 2026.11.25")


@quirk(4, tags=("rows:under",))
def bilingual_header(s):
    s.under = "en"


@quirk(4, tags=("lead:col",))
def left_notes_column(s):
    s.lead_blank_col = "notes"


@quirk(4, tags=("rows:sub", "rows:total"))
def dept_subtotals(s):
    """부서별 소계 행 2개 (+ 맨 아래 총계)."""
    rows = [i for i, r in enumerate(s.body) if isinstance(r, Row)]
    k = rows[1] + 1
    s.body[k:k] = [("SUB", 0)]
    s.body.insert(0, ("SEC", "[홀]"))
    k = [i for i, r in enumerate(s.body) if isinstance(r, tuple) and r[0] == "SUB"][0] + 1
    s.body.insert(k, ("SEC", "[주방]"))
    s.body.append(("SUB", 1))


BY_NAME = {q.name: q for q in QUIRKS}


# ───────────────────────── 조합 → 파일

EN = dict(zip(ORIG[1], ["Name", "Birth", "Type", "Hourly wage", "Weekly hours", "Monthly hours", "Weekly holiday hours",
                        "Overtime hours", "Base pay", "Weekly holiday pay", "Overtime pay", "Meal allowance", "Gross pay",
                        "National pension", "Health insurance", "Long-term care", "Employment insurance", "Income tax",
                        "Local income tax", "Total deductions", "Net pay"]))


def _n(v):
    """버릇이 바꾼 금액 글자 → 숫자 (소계 계산용). 못 읽으면 None."""
    if v in (None, ""):
        return None
    t = str(v).replace("원", "").replace(",", "")
    neg = t.startswith("(") and t.endswith(")")
    t = t.strip("()")
    if t.endswith(".00"):
        t = t[:-3]
    try:
        x = int(t)
    except ValueError:
        return None
    return -x if neg else x


def _fmt_like(sample, v):
    """소계 값을 같은 열 직원 칸의 표기대로 ('원'·'.00')."""
    t = f"{v:,}"
    sample = str(sample or "")
    if sample.endswith(".00"):
        t += ".00"
    if sample.endswith("원"):
        t += "원"
    return t


def _unit(c):
    if c in MONEY or c == "시급":
        return "원"
    return "시간" if c in NUMERIC else ""


def render(s):
    """State → (행 목록, 행마다 꾸밈 정보). 꾸밈: None 또는 Row."""
    n = len(s.cols)
    rows: list[tuple[list, object]] = [([], None)] * s.lead_blank_rows
    rows.append(([s.title], None))
    for p in s.pre:
        if p[0] == "SIGBOX":
            pad = [""] * max(n - 3, 0)
            rows += [(pad + ["담당", "팀장", "대표"], None), (pad + ["김담당", "", ""], None)]
    hdr = [s.head[c] for c in s.cols]
    rows.append((hdr, "HEAD"))
    if s.under == "en":
        rows.append(([EN.get(c, "") for c in s.cols], None))
    elif s.under:
        rows.append(([_unit(c) for c in s.cols], None))
    tot = [s.tot.get(c, "") for c in s.cols]
    tot[s.cols.index(NAME)] = s.total_label
    if s.total_top:
        rows.append((tot, "VAL"))
    for r in s.body:
        if isinstance(r, Row):
            rows.append(([r.cells.get(c, "") for c in s.cols], r))
        elif r == "BLANK":
            rows.append(([], None))
        elif r == "HDR":
            rows.append((list(hdr), "HEAD"))
        elif r[0] == "PAGE":
            rows.append(([r[1]], None))
        elif r[0] == "SEC":
            rows.append(([r[1]], None))
        elif r[0] == "SUB":
            grp, cur = [], []
            for x in s.body:
                if isinstance(x, Row):
                    cur.append(x)
                elif isinstance(x, tuple) and x[0] == "SUB":
                    grp.append(cur)
                    cur = []
            g = grp[r[1]]
            v = [""] * n
            v[s.cols.index(NAME)] = "소계"
            for c in MONEY:
                vals = [_n(x.cells.get(c)) for x in g]
                vals = [x for x in vals if x is not None]
                if vals and c in s.cols:
                    v[s.cols.index(c)] = _fmt_like(g[0].cells.get(c), sum(vals))
            rows.append((v, "VAL"))
        elif r[0] == "NOTE":
            v = [""] * n
            v[s.cols.index(NAME)] = r[1]
            v[s.cols.index("기본급")] = "100,000"
            rows.append((v, "VAL"))
    if not s.total_top:
        rows.append((tot, "VAL"))
    rows += [(p, None) for p in s.post]
    if s.lead_blank_col:
        notes = iter(["※ 확인", "신규"])
        rows = [(([next(notes, "") if isinstance(m, Row) and s.lead_blank_col == "notes" else ""] + v) if v else v, m)
                for v, m in rows]
    return rows


def write(s, d, name=BASE):
    rows = render(s)
    if s.fmt.startswith("csv"):
        p = os.path.join(d, name + ".csv")
        delim = {"csv": ",", "csv;": ";", "csv\t": "\t"}[s.fmt]
        with open(p, "w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f, delimiter=delim).writerows([[str(x) for x in v] for v, _ in rows])
        return p
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = s.sheet
    off = 1 if s.lead_blank_col else 0
    ids = ([None] * off) + s.cols
    for i, (v, meta) in enumerate(rows, start=1):
        for j, x in enumerate(v, start=1):
            cid = ids[j - 1] if j - 1 < len(ids) else None
            if meta in ("VAL",) or isinstance(meta, Row):
                if cid in NUMERIC and isinstance(x, str) and _NUMLIKE.match(x):
                    x = num(x)
            if x not in ("", None):
                ws.cell(i, j, x)
        if isinstance(meta, Row):
            if meta.hidden:
                ws.row_dimensions[i].hidden = True
            if meta.strike:
                for j in range(1, len(v) + 1):
                    ws.cell(i, j).font = Font(strike=True)
    if s.cover:
        wb.create_sheet("표지", 0)["A1"] = "급여대장"
    if s.dup_sheet:
        wb.copy_worksheet(ws).title = s.sheet + " (2)"
    p = os.path.join(d, name + ".xlsx")
    wb.save(p)
    return p


def valid(combo):
    qs = [BY_NAME[n] for n in combo]
    tags = [t for q in qs for t in q.tags]
    if len(tags) != len(set(tags)):
        return False
    is_csv = any(q.name in ("as_csv", "csv_semicolon", "csv_tab") for q in qs)
    if is_csv and any(q.xlsx_only for q in qs):
        return False
    return True


def build(combo, d):
    s = fresh()
    for q in sorted((BY_NAME[n] for n in combo), key=lambda q: q.phase):
        q.fn(s)
    return s, write(s, d)


def combos(n_random=150, seed=0):
    """버릇 하나씩 (생성기 자체 확인) + 가능한 두 개 조합 전부 + 무작위 3~4개 조합 n_random개 (seed 고정 → 매번 같은 목록)."""
    names = [q.name for q in QUIRKS]
    out = [(n,) for n in names]
    out += [c for c in itertools.combinations(names, 2) if valid(c)]
    rng = random.Random(seed)
    seen, extra, tries = set(out), 0, 0
    while extra < n_random and tries < n_random * 100:
        tries += 1
        c = tuple(sorted(rng.sample(names, rng.choice((3, 4))), key=names.index))
        if c not in seen and valid(c):
            seen.add(c)
            out.append(c)
            extra += 1
    return out


# ───────────────────────── 채점

_TRUTH = None


def _truth():
    global _TRUTH
    if _TRUTH is None:
        from .stress import _key, _read, _sig
        _TRUTH = {_key(r): (_sig(r), r.status) for r in _read(os.path.join(RAW, BASE + ".csv")).records}
    return _TRUTH


def judge(combo, d):
    from .schema import Status
    from .stress import _key, _read, _sig
    s, path = build(combo, d)
    try:
        recs = _read(path).records
    except Exception as e:
        return {"combo": combo, "wrong": 0, "n": 0, "ok": False, "why": f"오류 {type(e).__name__}: {e}"[:160]}
    truth = {(s.rename.get(n, n), per): v for (n, per), v in _truth().items()}
    who = {s.rename.get(n, n) for n in s.who}
    wrong = [r.employee.name for r in recs if r.status == Status.CONFIRMED and (
        s.hold_all or r.employee.name in who or truth.get(_key(r), (None,))[0] != _sig(r))]
    held = sorted(r.employee.name for r in recs if r.status != Status.CONFIRMED)
    want_n = len(truth) - len(s.missing)
    if s.hold_all:
        ok = not wrong and (s.dup_sheet or len(recs) == want_n) and len(recs) > 0
        why = "" if ok else f"읽음 {len(recs)}/{want_n}, 확정 {[r.employee.name for r in recs if r.status == Status.CONFIRMED]}"
    else:
        want_held = sorted(set(who) | {n for (n, _), (_, st) in truth.items() if st != Status.CONFIRMED})
        ok = not wrong and len(recs) == want_n and held == want_held
        why = "" if ok else f"읽음 {len(recs)}/{want_n}, 보류 {held} (기대 {want_held})"
    if wrong:
        why = f"틀린 확정 {wrong} · " + why
    return {"combo": combo, "wrong": len(wrong), "n": len(recs), "ok": ok, "why": why}


def score_combos(n_random=150, seed=0):
    out = []
    base = tempfile.mkdtemp(prefix="combo_")
    for i, c in enumerate(combos(n_random, seed)):
        d = os.path.join(base, str(i))
        os.makedirs(d)
        out.append(judge(c, d))
    return out


def summary(res):
    return {"n": len(res), "wrong": sum(1 for r in res if r["wrong"]), "zero": sum(1 for r in res if r["n"] == 0),
            "off": sum(1 for r in res if not r["ok"] and not r["wrong"])}


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    n = int(args[0]) if args else 150
    seed = int(sys.argv[sys.argv.index("--seed") + 1]) if "--seed" in sys.argv else 0
    res = score_combos(n, seed)
    sm = summary(res)
    print(f"버릇 {len(QUIRKS)}개 · 조합 {sm['n']}개: 틀린 확정 {sm['wrong']} · 0건 {sm['zero']} · 기대와 다름 {sm['off']}")
    bad = [r for r in res if not r["ok"]]
    for r in sorted(bad, key=lambda r: (-r["wrong"], len(r["combo"]))):
        if "--show" in sys.argv or r["wrong"]:
            print(("  ✗✗ " if r["wrong"] else "  ✗ ") + " + ".join(r["combo"]) + f": {r['why']}")
    out = os.path.join(os.path.dirname(RAW), "..", "outputs", "loop")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "combos.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
