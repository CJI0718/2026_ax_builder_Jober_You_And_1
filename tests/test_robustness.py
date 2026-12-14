"""입력 견고성 (2026-12-01).

T1 변형 불변성 — 정답 없이도 돌릴 수 있는 시험. 같은 대장을 내용은 그대로 두고 모양만 바꾸면
   (직원 행 순서, 열 순서, 앞에 빈 행·열, 앞에 메모 시트, csv↔xlsx) 읽은 결과가 **원본과 똑같아야** 한다:
   직원·귀속월마다 지급총액·공제총액·실지급액·항목 금액 묶음, 그리고 확정/보류 판정까지.
T2 함정 세트 — "틀리게 확정하고 싶어지는" 파일. 어느 것도 틀린 값으로 확정되면 안 된다.
"""
import csv
import io
import os

import openpyxl
import pytest

from jober_payroll.grid import read_text
from jober_payroll.schema import Status
from jober_payroll.stress import RAW, _key, _read, _sig

pytestmark = pytest.mark.skipif(not os.path.isdir(RAW), reason="data/raw 없음")

# 가로로 한 줄에 한 사람이 있는 배포 파일 (카드형·2행1인·전치형은 행/열 순서 자체가 뜻이라 제외)
XLSX = ["말랑솔분식_급여대장_2026-11.xlsx", "바로늘편의점_급여대장_2026년_9-11월.xlsx",
        "여울담세무회계_거래처급여대장_2026년11월.xlsx", "새하얀결세탁소_2026.11_급여대장.xlsx",
        "손맛여울 급여 2026.xlsx", "책여울스터디카페_급여대장_11월_최종_수정2.xlsx",
        "급여대장_2026-11.xlsx", "핏담짐 11월급여.xlsx", "벼리솔학원_11월_급여및강사료_지급내역.xlsx"]
CSV = "카페소라결_급여대장_2026-11.csv"
TRANSPOSED = {"핏담짐 11월급여.xlsx"}


def _result(path):
    return {_key(r): (_sig(r), r.status) for r in _read(path).records}


# ───────────────────────── 모양만 바꾸기 (값은 그대로)

def _rewrite(src, dst, *, rows=None, cols=None, memo_sheet=False):
    """시트마다 셀 값과 병합 범위를 새 위치로 옮겨 쓴다.
    rows(ws, n) → {옛 행: 새 행}, cols(ws, n) → (옛 행 → {옛 열: 새 열}). 없으면 그대로.
    병합 칸의 글자는 새 범위의 왼쪽 위 칸에 다시 놓는다 (엑셀은 왼쪽 위 칸에만 값을 둔다)."""
    wb = openpyxl.load_workbook(src, data_only=True)
    out = openpyxl.Workbook()
    out.remove(out.active)
    if memo_sheet:
        m = out.create_sheet("메모")
        m["A1"] = "작성 메모"
        m["A2"] = "이 파일은 사무소에서 보내 준 것을 그대로 옮김"
    for ws in wb.worksheets:
        o = out.create_sheet(ws.title)
        rm = rows(ws, ws.max_row) if rows else {i: i for i in range(1, ws.max_row + 1)}
        same = {j: j for j in range(1, ws.max_column + 1)}
        cm = cols(ws, ws.max_column) if cols else (lambda r: same)
        for row in ws.iter_rows():
            for c in row:
                if c.value is not None:
                    o.cell(rm[c.row], cm(c.row)[c.column], c.value)
        for mr in ws.merged_cells.ranges:
            v = ws.cell(mr.min_row, mr.min_col).value
            r1, r2 = sorted((rm[mr.min_row], rm[mr.max_row]))
            c1, c2 = sorted((cm(mr.min_row)[mr.min_col], cm(mr.min_row)[mr.max_col]))
            o.merge_cells(start_row=r1, end_row=r2, start_column=c1, end_column=c2)
            o.cell(r1, c1).value = v
    out.save(dst)
    return dst


def _names(src):
    return {r.employee.name for r in _read(src).records}


def _reverse_employee_runs(names):
    """직원 이름이 있는 행이 연달아 이어진 구간마다 순서를 뒤집는다 (부서·소계 구조는 그대로)."""
    def f(ws, n):
        emp = [any(isinstance(c.value, str) and c.value.strip() in names for c in ws[i]) for i in range(1, n + 1)]
        m, i = {}, 1
        while i <= n:
            if emp[i - 1]:
                j = i
                while j + 1 <= n and emp[j]:
                    j += 1
                for k in range(i, j + 1):
                    m[k] = i + j - k
                i = j + 1
            else:
                m[i] = i
                i += 1
        return m
    return f


def _reverse_table_cols(ws, n):
    """표 줄(값이 3칸 이상인 줄)만 열 순서를 뒤집는다. 제목·'회사명: ○○' 같은 라벨 줄과 각주는 그대로
    (라벨과 값의 읽는 순서까지 뒤집으면 내용이 바뀐 것이므로)."""
    table = {r for r in range(1, ws.max_row + 1) if sum(1 for c in ws[r] if c.value is not None) >= 3}
    for mr in ws.merged_cells.ranges:       # 여러 줄에 걸친 병합 헤더는 같이 뒤집는다
        if any(r in table for r in range(mr.min_row, mr.max_row + 1)):
            table |= set(range(mr.min_row, mr.max_row + 1))
    rev, same = {j: n + 1 - j for j in range(1, n + 1)}, {j: j for j in range(1, n + 1)}
    return lambda r: rev if r in table else same


def _shift(k):
    return lambda ws, n: {i: i + k for i in range(1, n + 1)}


def _shift_cols(k):
    return lambda ws, n: (lambda r, m={j: j + k for j in range(1, n + 1)}: m)


TRANSFORMS = {
    "직원 행 순서 뒤집기": lambda src, dst: _rewrite(src, dst, rows=_reverse_employee_runs(_names(src))),
    "표 열 순서 뒤집기": lambda src, dst: _rewrite(src, dst, cols=_reverse_table_cols),
    "앞에 빈 행 2·빈 열 1": lambda src, dst: _rewrite(src, dst, rows=_shift(2), cols=_shift_cols(1)),
    "앞에 메모 시트": lambda src, dst: _rewrite(src, dst, memo_sheet=True),
}


@pytest.fixture(scope="module")
def originals():
    return {f: _result(os.path.join(RAW, f)) for f in XLSX + [CSV]}


@pytest.mark.parametrize("fname", XLSX)
@pytest.mark.parametrize("how", list(TRANSFORMS))
def test_shape_change_keeps_result(fname, how, originals, tmp_path):
    if how == "표 열 순서 뒤집기" and fname in TRANSPOSED:
        pytest.skip("전치형(직원이 열)을 뒤집으면 항목 이름 열이 오른쪽 끝에 온다 — 실제 양식에서 보지 못한 모양")
    dst = str(tmp_path / fname)   # 파일명은 그대로 (파일명도 사업장명·귀속월 근거로 쓰이므로)
    TRANSFORMS[how](os.path.join(RAW, fname), dst)
    assert _result(dst) == originals[fname]


def test_csv_as_xlsx_keeps_result(originals, tmp_path):
    text, _ = read_text(os.path.join(RAW, CSV))
    wb = openpyxl.Workbook()
    for row in csv.reader(io.StringIO(text)):
        wb.active.append(row)          # 값은 csv 글자 그대로 ('2,920,000')
    dst = str(tmp_path / CSV.replace(".csv", ".xlsx"))
    wb.save(dst)
    assert _result(dst) == originals[CSV]


def test_csv_rows_reversed_keeps_result(originals, tmp_path):
    text, _ = read_text(os.path.join(RAW, CSV))
    rows = list(csv.reader(io.StringIO(text)))
    body = [r for r in rows[2:] if r[0] != "합계"]
    total = [r for r in rows[2:] if r[0] == "합계"]
    dst = str(tmp_path / CSV)
    with open(dst, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(rows[:2] + body[::-1] + total)
    assert _result(dst) == originals[CSV]


# ───────────────────────── T2 함정 세트 (카페소라결 5명 기준)
#
# 각 파일은 "검산만 보면 확정하고 싶어지는" 모양이다. 지키는 선: 틀린 값으로 확정된 사람 0.
# 일부는 더 나아가 '누구를 보류해야 하는지'까지 본다.

def _csv_rows():
    text, _ = read_text(os.path.join(RAW, CSV))
    return list(csv.reader(io.StringIO(text)))


def _write(tmp_path, rows, name=CSV):
    p = str(tmp_path / name)
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(rows)
    return p


def _num(x):
    return int(x.replace(",", "")) if x else 0


def _no_wrong_confirm(path, truth):
    recs = _read(path).records
    bad = [r.employee.name for r in recs if r.status == Status.CONFIRMED and truth.get(_key(r), (None,))[0] != _sig(r)]
    assert bad == [], f"틀린 확정: {bad}"
    return recs


@pytest.fixture(scope="module")
def truth(originals):
    return originals[CSV]


def test_trap_total_row_typo_holds_everyone(tmp_path, truth):
    """합계 행의 지급액 계가 1,000원 다르다 → 직원 금액은 맞아도 원본이 서로 안 맞으므로 전원 보류."""
    rows = _csv_rows()
    h = rows[1]
    gi = h.index("지급액 계")
    total = next(r for r in rows if r[0] == "합계")
    total[gi] = f"{_num(total[gi]) + 1000:,}"
    recs = _no_wrong_confirm(_write(tmp_path, rows), truth)
    assert recs and all(r.status == Status.REVIEW for r in recs)
    assert all(any("합계 행" in q and "지급액 계" in q for q in r.questions) for r in recs)


def test_trap_dropped_row_is_caught_by_total(tmp_path, truth):
    """한 직원의 성명 칸이 비어 그 행을 직원으로 못 읽었다 → 합계 행과 안 맞아 나머지도 보류 (조용히 4명만 확정 X)."""
    rows = _csv_rows()
    next(r for r in rows if r[0] == "김영우")[0] = ""
    recs = _no_wrong_confirm(_write(tmp_path, rows), truth)
    assert len(recs) == 4
    assert all(r.status == Status.REVIEW and any("합계 행" in q for q in r.questions) for r in recs)


def test_trap_total_headers_swapped(tmp_path, truth):
    """'공제액 계'와 '실수령액' 헤더가 서로 바뀌어 있다 (값은 그대로) → 검산이 깨져 틀린 확정 없음."""
    rows = _csv_rows()
    h = rows[1]
    a, b = h.index("공제액 계"), h.index("실수령액")
    h[a], h[b] = h[b], h[a]
    _no_wrong_confirm(_write(tmp_path, rows), truth)


def test_trap_gross_column_holds_net(tmp_path, truth):
    """'지급액 계' 열에 실수령액이 잘못 들어가 있다 → 공제가 있는 사람은 항목 합과 안 맞아 보류.
    공제가 0인 민하석은 지급총액 = 실수령액이라 값이 정답과 같으므로 확정돼도 된다."""
    rows = _csv_rows()
    h = rows[1]
    gi, ni = h.index("지급액 계"), h.index("실수령액")
    for r in rows[2:]:
        r[gi] = r[ni]
    recs = _no_wrong_confirm(_write(tmp_path, rows), truth)
    assert [r.employee.name for r in recs if r.status == Status.CONFIRMED] == ["민하석"]


def test_trap_copied_column(tmp_path, truth):
    """식대 열이 이름만 바뀐 채 한 번 더 들어가 있다 ('식대(복사)') → 지급액 계에 안 들어간 열. 틀린 확정 없음."""
    rows = _csv_rows()
    h = rows[1]
    mi = h.index("식대")
    for r in rows[1:]:
        r.insert(mi + 1, "식대(복사)" if r is h else r[mi])
    _no_wrong_confirm(_write(tmp_path, rows), truth)


def test_trap_unit_note_but_amounts_in_won(tmp_path, truth):
    """제목에 '(단위: 천원)'이 있는데 금액은 원 단위로 적혀 있다 → 1000배로 확정되면 안 된다."""
    rows = _csv_rows()
    rows[0] = [rows[0][0] + " (단위: 천원)"]
    recs = _no_wrong_confirm(_write(tmp_path, rows), truth)
    assert not any(r.status == Status.CONFIRMED for r in recs)
    assert all(any("1억 원 이상" in q and "천원" in q for q in r.questions) for r in recs)


def test_trap_two_identical_unknown_columns(tmp_path, truth):
    """처음 보는 이름의 열 두 개가 값까지 똑같다 → 어느 쪽이 지급총액인지 산술로 가릴 수 없다. 틀린 확정 없음."""
    rows = _csv_rows()
    h = rows[1]
    gi = h.index("지급액 계")
    h[gi] = "합산A"
    for r in rows[1:]:
        r.insert(gi + 1, "합산B" if r is h else r[gi])
    _no_wrong_confirm(_write(tmp_path, rows), truth)


# ───────────────────────── L2 숫자 표기 (값을 만들지 않고 표기만 정리)

@pytest.mark.parametrize("raw,val", [
    ("△12,000", -12000), ("▲ 12,000원", -12000), ("１２，０００", 12000), ("￦12,000", 12000),
    ("−3,000", -3000), (199999.99999999997, 200000),
])
def test_amount_notations(raw, val):
    from jober_payroll.normalize import parse_amount
    assert parse_amount(raw).value == val


@pytest.mark.parametrize("raw", ["1.2E+05", "△-5", "(△1,000)", "12,00", "십만원"])
def test_amount_notations_refused(raw):
    from jober_payroll.normalize import parse_amount
    assert parse_amount(raw).value is None


def test_float_noise_keeps_real_decimals():
    from jober_payroll.normalize import parse_amount
    assert parse_amount(127.5).value == parse_amount("127.5").value and str(parse_amount(127.5).value) == "127.5"


def test_negative_mark_in_ledger(tmp_path, truth):
    """소득세 환급을 △로 적은 대장: 공제 항목 음수로 읽고, 검산(공제액 계·실수령액)은 그 값으로 맞는다."""
    rows = _csv_rows()
    h = rows[1]
    ti, di, ni = h.index("소득세"), h.index("공제액 계"), h.index("실수령액")
    r = next(r for r in rows if r[0] == "윤동우")
    old = _num(r[ti])
    r[ti] = f"△{old:,}"
    r[di] = f"{_num(r[di]) - 2 * old:,}"
    r[ni] = f"{_num(r[ni]) + 2 * old:,}"
    tot = next(t for t in rows if t[0] == "합계")
    tot[di] = f"{_num(tot[di]) - 2 * old:,}"
    tot[ni] = f"{_num(tot[ni]) + 2 * old:,}"
    rec = next(x for x in _read(_write(tmp_path, rows)).records if x.employee.name == "윤동우")
    item = next(i for i in rec.items if i.name_raw == "소득세")
    assert item.amount.value == -old
    assert not any("합계 행" in q or "공제 항목합" in q for q in rec.questions)
