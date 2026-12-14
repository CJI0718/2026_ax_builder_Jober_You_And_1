"""탐침 목록. 루프 회차마다 새 모양을 아래에 더한다 (since=회차). 규칙은 LOOP.md."""
from __future__ import annotations

import datetime as dt

from openpyxl.styles import Alignment

from .probes import cafe, num, probe, write_csv, write_xlsx


def _rows():
    t, h, b, tot = cafe()
    return t, list(h), [list(r) for r in b], list(tot)


# ───────────────────────── 0회차 (탐색): 아직 안 해 본 모양들

@probe(since="0")
def spacer_column(d):
    """표 가운데 빈 열 (보기 좋으라고 띄운 칸)."""
    t, h, b, tot = _rows()
    i = h.index("지급액 계")
    rows = [[t], h[:i] + [""] + h[i:]] + [r[:i] + [""] + r[i:] for r in b + [tot]]
    return write_xlsx(d, rows)


@probe(since="0")
def total_on_top(d):
    """합계 행이 헤더 바로 아래."""
    t, h, b, tot = _rows()
    return write_xlsx(d, [[t], h, tot] + b)


@probe(since="0")
def dept_subtotals(d):
    """부서별 소계 행 2개 + 총계."""
    t, h, b, tot = _rows()
    def sub(rows, label):
        out = [label] + [""] * (len(h) - 1)
        for k in range(8, len(h)):
            vals = [num(r[k]) for r in rows if num(r[k]) not in (None, "")]
            out[k] = f"{sum(vals):,}" if vals else ""
        return out
    a, c = b[:2], b[2:]
    return write_xlsx(d, [[t], h, ["[홀]"]] + a + [sub(a, "소계")] + [["[주방]"]] + c + [sub(c, "소계"), tot])


@probe(since="0")
def two_tables_one_sheet(d):
    """한 시트에 표 두 개 (월급제 / 시급제), 빈 줄로 나뉨, 각 표에 제목·헤더."""
    t, h, b, tot = _rows()
    return write_xlsx(d, [[t], ["[월급제]"], h, b[0], [], ["[시급제]"], h] + b[1:])


@probe(since="0", rename={"윤동우": "NGUYEN VAN AN"})
def foreign_name(d):
    """외국인 근로자 로마자 이름."""
    t, h, b, tot = _rows()
    b[-1][0] = "NGUYEN VAN AN"
    return write_xlsx(d, [[t], h] + b + [tot])


@probe(since="0", expect="hold_only", who=("김*우",), rename={"김영우": "김*우"})
def masked_name(d):
    """가운데 글자를 가린 이름 → 명세서에 그대로 쓸 수 없으므로 그 사람만 보류 (다른 사람은 그대로)."""
    t, h, b, tot = _rows()
    b[2][0] = "김*우"
    return write_xlsx(d, [[t], h] + b + [tot])


@probe(since="0")
def dash_as_zero(d):
    """공제가 없는 사람의 0을 '-'로 표시 (실무에서 흔함)."""
    t, h, b, tot = _rows()
    for r in b:
        if r[0] == "민하석":
            for k in range(h.index("국민 연금"), h.index("공제액 계") + 1):
                r[k] = "-"
    return write_xlsx(d, [[t], h] + b + [tot])


@probe(since="0")
def unit_in_header(d):
    """헤더에 단위 표기: '기본급(원)'."""
    t, h, b, tot = _rows()
    h = [x + "(원)" if k >= 8 else x for k, x in enumerate(h)]
    return write_xlsx(d, [[t], h] + b + [tot])


@probe(since="0")
def number_column_first(d):
    """맨 앞에 No. 열 (1, 2, 3 ...)."""
    t, h, b, tot = _rows()
    return write_xlsx(d, [[t], ["No."] + h] + [[str(i + 1)] + r for i, r in enumerate(b)] + [[""] + tot])


@probe(since="0")
def signature_footer(d):
    """표 아래 결재·작성자 줄."""
    t, h, b, tot = _rows()
    return write_xlsx(d, [[t], h] + b + [tot, [], ["작성자: 김담당"], ["확인", "대표", "(인)"]])


@probe(since="0")
def remarks_column(d):
    """맨 끝 비고 열에 글자 ('11/3 입사', '연장 8h 포함')."""
    t, h, b, tot = _rows()
    notes = {"하현빈": "연장 8h 포함", "윤동우": "11/3 입사"}
    return write_xlsx(d, [[t], h + ["비고"]] + [r + [notes.get(r[0], "")] for r in b] + [tot + [""]])


@probe(since="0")
def date_cells_title(d):
    """제목 대신 칸으로: '귀속' | 2026-11 / '지급일' | (엑셀 날짜)."""
    t, h, b, tot = _rows()
    def after(ws):
        ws["B2"] = dt.datetime(2026, 11, 25)
    return write_xlsx(d, [["카페소라결 성수 급여대장"], ["지급일", "x"], ["귀속연월", "2026-11"], h] + b + [tot], after=after)


@probe(since="0")
def wrapped_headers(d):
    """헤더 칸 안 줄바꿈 ('지급액\n계', '국민\n연금')."""
    t, h, b, tot = _rows()
    h = [x.replace(" ", "\n") for x in h]
    def after(ws):
        for c in ws[2]:
            c.alignment = Alignment(wrap_text=True)
    return write_xlsx(d, [[t], h] + b + [tot], after=after)


@probe(since="0")
def csv_semicolon(d):
    """세미콜론으로 나뉜 CSV (해외 엑셀 설정)."""
    t, h, b, tot = _rows()
    p = write_csv(d, [])
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        import csv
        csv.writer(f, delimiter=";").writerows([[t], h] + b + [tot])
    return p


# ───────────────────────── 1회차

@probe(since="1", expect="hold_only", who=("하현빈",))
def dash_not_zero(d):
    """'-'로 지웠는데 공제액 계에는 그 금액(소득세 83,250)이 그대로 들어 있음 → '-'를 0으로 읽으면 합이 안 맞아 보류돼야 함."""
    t, h, b, tot = _rows()
    b[0][h.index("소득세")] = "-"
    return write_xlsx(d, [[t], h] + b + [tot])


# ───────────────────────── 2회차

@probe(since="2")
def csv_tab(d):
    """탭으로 나뉜 파일을 .csv로 저장 (엑셀 '텍스트(탭으로 분리)')."""
    t, h, b, tot = _rows()
    p = write_csv(d, [])
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        import csv
        csv.writer(f, delimiter="	").writerows([[t], h] + b + [tot])
    return p


@probe(since="2")
def csv_semicolon_unquoted_title(d):
    """세미콜론 CSV인데 제목 줄에 쉼표가 섞임 ('카페소라결, 성수점 급여대장')."""
    t, h, b, tot = _rows()
    p = write_csv(d, [])
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        import csv
        csv.writer(f, delimiter=";").writerows([["카페소라결, 성수점 급여대장 (귀속 2026-11, 지급일 2026-11-25)"], h] + b + [tot])
    return p


# ───────────────────────── 3회차

@probe(since="3")
def signature_box_right(d):
    """결재란이 표 오른쪽 위에 (담당 | 팀장 | 대표 / 빈 칸) — 제목 줄과 헤더 사이."""
    t, h, b, tot = _rows()
    pad = [""] * (len(h) - 3)
    return write_xlsx(d, [[t], pad + ["담당", "팀장", "대표"], pad + ["김담당", "", ""], h] + b + [tot])


@probe(since="3", expect="hold_only", who=("민하석",))
def zero_amount_row_kept(d):
    """금액이 전부 0(숫자)인 직원은 '금액 없음'이 아니라 0원 지급 → 직원으로 읽어야 함 (지급 0 → 보류가 맞음)."""
    t, h, b, tot = _rows()
    r = next(x for x in b if x[0] == "민하석")
    for k in range(h.index("기본급"), len(h)):
        r[k] = "0"
    for k in range(h.index("기본급"), len(h)):   # 합계 행도 민하석 금액만큼 빼서 맞춤
        orig = next(x for x in _rows()[2] if x[0] == "민하석")[k]
        if tot[k] and orig:
            tot[k] = f"{num(tot[k]) - num(orig):,}"
    return write_xlsx(d, [[t], h] + b + [tot])


# ───────────────────────── 4회차

@probe(since="4", expect="hold_only", who=("김○우",), rename={"김영우": "김○우"})
def masked_name_circle(d):
    """동그라미로 가린 이름 (김○우)."""
    t, h, b, tot = _rows()
    b[2][0] = "김○우"
    return write_xlsx(d, [[t], h] + b + [tot])


@probe(since="4")
def star_note_not_name(d):
    """성명 칸에 '*퇴사자 제외' 같은 별표 메모 줄 (금액 있음, 합계 행에는 안 들어감) — 가린 이름 규칙에 걸려 직원이 되면 안 됨.
    기대: 5명은 원본처럼 확정, 메모 줄은 '건너뛴 줄'. (처음엔 '전원 보류'로 잘못 기대했다 — 합계가 맞고 값도 정답이라 확정이 맞음)"""
    t, h, b, tot = _rows()
    junk = ["*퇴사자 제외"] + [""] * 7 + ["100,000"] + [""] * (len(h) - 9)
    return write_xlsx(d, [[t], h] + b + [junk, tot])


# ───────────────────────── 5회차 (탐색 2)

@probe(since="5")
def deductions_negative_sign(d):
    """ERP 내보내기처럼 공제를 음수로: 국민연금 -146,630 … 공제액 계 -391,530, 실수령 = 지급 + 공제."""
    t, h, b, tot = _rows()
    for r in b + [tot]:
        for k in range(h.index("국민 연금"), h.index("공제액 계") + 1):
            if r[k] and num(r[k]):
                r[k] = f"-{r[k]}"
    return write_xlsx(d, [[t], h] + b + [tot])


@probe(since="5", expect="hold")
def duplicate_sheet_copy(d):
    """같은 급여대장 시트가 두 번 ('급여대장', '급여대장 (2)') → 같은 사람 명세서가 두 번 나가면 안 됨."""
    t, h, b, tot = _rows()
    def after(ws):
        cp = ws.parent.copy_worksheet(ws)
        cp.title = "급여대장 (2)"
    return write_xlsx(d, [[t], h] + b + [tot], after=after)


@probe(since="5")
def header_repeated(d):
    """페이지 넘김처럼 헤더가 표 중간에 한 번 더."""
    t, h, b, tot = _rows()
    return write_xlsx(d, [[t], h] + b[:3] + [h] + b[3:] + [tot])


@probe(since="5")
def blank_rows_between(d):
    """직원마다 빈 줄."""
    t, h, b, tot = _rows()
    rows = [[t], h]
    for r in b:
        rows += [r, []]
    return write_xlsx(d, rows + [tot])


@probe(since="5")
def birth_as_excel_date(d):
    """생년월일 칸이 엑셀 날짜."""
    t, h, b, tot = _rows()
    bi = h.index("생년월일")
    def after(ws):
        for row in ws.iter_rows(min_row=3, max_row=2 + len(b)):
            v = row[bi].value
            if isinstance(v, str) and v.count(".") == 2:
                yy, mm, dd = (int(x) for x in v.split("."))
                row[bi].value = dt.datetime(1900 + yy if yy > 30 else 2000 + yy, mm, dd)
    return write_xlsx(d, [[t], h] + b + [tot], after=after)


@probe(since="5", expect="hold_only", who=("윤동우",))
def tax_refund_negative(d):
    """연말정산 환급처럼 소득세가 음수 (-23,930) — 공제액 계·실수령액·합계도 맞춰 둠 → 음수 세액은 확인 질문 (그 사람만)."""
    t, h, b, tot = _rows()
    r = next(x for x in b if x[0] == "윤동우")
    ti, di, ni = h.index("소득세"), h.index("공제액 계"), h.index("실수령액")
    v = num(r[ti])
    r[ti] = f"-{v:,}"
    for row in (r, tot):
        row[di] = f"{num(row[di]) - 2 * v:,}"
        row[ni] = f"{num(row[ni]) + 2 * v:,}"
    return write_xlsx(d, [[t], h] + b + [tot])


# ───────────────────────── 6회차

@probe(since="6")
def name_with_position(d):
    """성명 칸에 직책 괄호: '하현빈(점장)' → 명세서 성명은 '하현빈'이어야 함."""
    t, h, b, tot = _rows()
    b[0][0] = "하현빈(점장)"
    return write_xlsx(d, [[t], h] + b + [tot])


@probe(since="6", expect="hold_only", who=("김민수", "김민수"), rename={"하현빈": "김민수", "박나우": "김민수"})
def namesakes_by_paren(d):
    """괄호로 동명이인을 나눈 경우 '김민수(A)', '김민수(B)' (생년월일 열은 있지만 통째로 빔) → 괄호를 떼면 이름이 같아져 구분 불가 → 둘만 보류.
    (6회차에 함께 찾음: 열이 통째로 비면 '이 행만 비어 있음'으로 전원을 보류하던 것)"""
    t, h, b, tot = _rows()
    bi = h.index("생년월일")
    b[0][0], b[1][0] = "김민수(A)", "김민수(B)"
    for r in b:
        r[bi] = ""
    return write_xlsx(d, [[t], h] + b + [tot])


# ───────────────────────── 7회차

@probe(since="7")
def header_repeated_with_page_title(d):
    """반복 헤더 위에 '- 2 -' 같은 쪽 번호 줄 (블록 제목처럼 보이는 한 칸 글자)."""
    t, h, b, tot = _rows()
    return write_xlsx(d, [[t], h] + b[:3] + [["- 2 -"], h] + b[3:] + [tot])


# ───────────────────────── 8회차

@probe(since="8", expect="hold_only", who=("민하석", "윤동우"))
def same_header_other_month(d):
    """같은 헤더지만 블록 제목이 '10월 소급분' → 따로 표로 두고, 귀속월이 달라 11월 합계 행과 섞이면 안 됨.
    소급분 표의 두 사람(민하석·윤동우)은 11월 정기 급여로 확정되면 안 됨 → 그 둘만 보류 (7회차에 찾은 틀린 확정)."""
    t, h, b, tot = _rows()
    return write_xlsx(d, [[t], ["11월분"], h] + b[:3] + [[], ["10월 소급분"], h] + b[3:])


@probe(since="8")
def block_title_same_month(d):
    """블록 제목이 같은 달 ('11월분 (2026. 12. 10 지급)'처럼 지급일에 다른 숫자가 있어도) → 묻지 않음."""
    t, h, b, tot = _rows()
    return write_xlsx(d, [[t], ["11월분 (12. 10 지급 예정분 아님)"], h] + b + [tot])


# ───────────────────────── 9회차

@probe(since="9", expect="hold_only", who=("하현빈",))
def negative_deductions_one_off(d):
    """음수 공제 표인데 하현빈의 실수령액만 틀리게 적힘 (지급 + 공제×2) → 관례는 나머지 4명으로 확인되므로 부호를 바꿔 읽고,
    하현빈만 차감 검산이 안 맞아 보류. (처음 구현은 한 명이라도 안 맞으면 관례를 버려 5명 모두 보류했다)"""
    t, h, b, tot = _rows()
    for r in b + [tot]:
        for k in range(h.index("국민 연금"), h.index("공제액 계") + 1):
            if r[k] and num(r[k]):
                r[k] = f"-{r[k]}"
    ni, gi, di = h.index("실수령액"), h.index("지급액 계"), h.index("공제액 계")
    wrong = num(b[0][gi]) + num(b[0][di]) * 2                # 하현빈만 틀린 실수령액
    tot[ni] = f"{num(tot[ni]) - num(b[0][ni]) + wrong:,}"     # 합계 행은 SUM 수식처럼 적힌 값을 따라감
    b[0][ni] = f"{wrong:,}"
    return write_xlsx(d, [[t], h] + b + [tot])



# ───────────────────────── 10회차 (탐색 3)

@probe(since="10")
def merged_group_header(d):
    """2단 헤더: 위 줄에 병합된 묶음 이름 (인적사항 / 근태 / 지급내역 / 공제내역)."""
    t, h, b, tot = _rows()
    top = [""] * len(h)
    groups = [(1, 3, "인적사항"), (4, 8, "근태"), (9, 13, "지급내역"), (14, 20, "공제내역")]
    for a, _, name in groups:
        top[a - 1] = name
    def after(ws):
        for a, z, _ in groups:
            ws.merge_cells(start_row=2, end_row=2, start_column=a, end_column=z)
        ws.merge_cells(start_row=2, end_row=3, start_column=21, end_column=21)
    top[20] = h[20]
    h2 = list(h)
    h2[20] = ""
    return write_xlsx(d, [[t], top, h2] + b + [tot], after=after)


def _five_thousand_more(recs):
    """경조회비 5,000원이 들어간 정답: 공제총액 +5,000 · 실수령 −5,000 (원본 대비), 전원 확정."""
    from .schema import Status
    from .stress import _read
    import os
    from .probes import RAW, BASE
    base = {r.employee.name: r for r in _read(os.path.join(RAW, BASE + ".csv")).records}
    bad = [r.employee.name for r in recs if r.status == Status.CONFIRMED and (
        r.deduction_total.value != base[r.employee.name].deduction_total.value + 5000
        or r.net.value != base[r.employee.name].net.value - 5000)]
    held = [r.employee.name for r in recs if r.status != Status.CONFIRMED]
    ok = len(recs) == 5 and not bad and not held
    return ok, "" if ok else f"틀린 값 확정 {bad}, 보류 {held}", len(bad)


@probe(since="10", validate=_five_thousand_more)
def unknown_deduction_column(d):
    """처음 보는 공제 열 '경조회비' 5,000원(전원), 공제액 계·실수령액·합계에 반영."""
    t, h, b, tot = _rows()
    di, ni = h.index("공제액 계"), h.index("실수령액")
    h = h[:di] + ["경조회비"] + h[di:]
    out = []
    for r in b + [tot]:
        k = 5000 if r is not tot else 5000 * len(b)
        r = list(r)
        r[di] = f"{num(r[di]) + k:,}"
        r[ni] = f"{num(r[ni]) - k:,}"
        out.append(r[:di] + [f"{k:,}"] + r[di:])
    return write_xlsx(d, [[t], h] + out)


@probe(since="10")
def units_row_under_header(d):
    """헤더 밑에 단위 줄 ('', '', '', '원', '시간', ...)."""
    t, h, b, tot = _rows()
    units = ["", "", "", "원", "시간", "시간", "시간", "시간"] + ["원"] * (len(h) - 8)
    return write_xlsx(d, [[t], h, units] + b + [tot])


@probe(since="10")
def period_only_in_sheet_name(d):
    """제목에 귀속월·지급일이 없고 시트 이름 '2026년 11월'과 지급일 줄만."""
    t, h, b, tot = _rows()
    def after(ws):
        ws.title = "2026년 11월"
    return write_xlsx(d, [["카페소라결 성수 급여대장 (지급일 2026-11-25)"], h] + b + [tot], after=after)


@probe(since="10")
def empty_first_sheet(d):
    """첫 시트는 비어 있고(표지) 둘째 시트에 표."""
    t, h, b, tot = _rows()
    def after(ws):
        wb = ws.parent
        cover = wb.create_sheet("표지", 0)
        cover["A1"] = "급여대장"
    return write_xlsx(d, [[t], h] + b + [tot], after=after)


@probe(since="10")
def fullwidth_space_in_name(d):
    """이름 뒤 전각 공백·앞 공백 ('하현빈　', ' 박나우')."""
    t, h, b, tot = _rows()
    b[0][0], b[1][0] = "하현빈　", " 박나우"
    return write_xlsx(d, [[t], h] + b + [tot])


# ───────────────────────── 11회차: 다른 배포 파일에도 통하나 (카페소라결에만 맞춘 것 아닌지)
#
# 지금까지 고친 모양을 다른 배치의 배포 파일에 입힌다. 정답 = 그 파일 원본을 읽은 결과 (직원·귀속월·금액·확정/보류).

def _sample_variant(src, dst, *, blank_after=False, footer=False, dash_zero=False):
    import openpyxl
    from .stress import _read
    names = {r.employee.name for r in _read(src).records}
    wb = openpyxl.load_workbook(src, data_only=True)
    out = openpyxl.Workbook()
    out.remove(out.active)
    for ws in wb.worksheets:
        o = out.create_sheet(ws.title)
        emp = {r for r in range(1, ws.max_row + 1)
               if any(isinstance(c.value, str) and c.value.strip() in names for c in ws[r])}
        rm, k = {}, 0
        for r in range(1, ws.max_row + 1):
            rm[r] = r + k
            if blank_after and r in emp:
                k += 1
        for row in ws.iter_rows():
            for c in row:
                v = c.value
                if dash_zero and c.row in emp and isinstance(v, (int, float)) and v == 0:
                    v = "-"
                if v is not None:
                    o.cell(rm[c.row], c.column, v)
        for mr in ws.merged_cells.ranges:
            v = ws.cell(mr.min_row, mr.min_col).value
            o.merge_cells(start_row=rm[mr.min_row], end_row=rm[mr.max_row], start_column=mr.min_col, end_column=mr.max_col)
            o.cell(rm[mr.min_row], mr.min_col).value = v
        if footer and emp:
            last = max(rm.values()) + 2
            o.cell(last, 1, "작성자: 김담당")
            for j, v in enumerate(["확인", "대표", "(인)"], 1):
                o.cell(last + 1, j, v)
    out.save(dst)
    return dst


def _same_as_original(src):
    def check(recs):
        from .stress import _read, _key, _sig
        want = sorted((_key(r), _sig(r), r.status.value) for r in _read(src).records)
        got = sorted((_key(r), _sig(r), r.status.value) for r in recs)
        wk = {k: (s, st) for k, s, st in want}
        wrong = sum(1 for k, s, st in got if st == "확정" and wk.get(k, (None,))[0] != s)
        ok = got == want
        why = "" if ok else f"원본과 다름: 읽음 {len(got)}/{len(want)}, " \
              f"달라진 사람 {sorted({k[0] for k, s, st in set(got) ^ set(want)})[:6]}"
        return ok, why, wrong
    return check


def _cross(base, label, **kw):
    import os
    from .probes import RAW
    src = os.path.join(RAW, base)
    def build(d):
        return _sample_variant(src, os.path.join(d, base), **kw)
    build.__name__ = f"{label}@{base.split('_')[0]}"
    probe(since="11", name=build.__name__, validate=_same_as_original(src))(build)


for _base in ("말랑솔분식_급여대장_2026-11.xlsx", "새하얀결세탁소_2026.11_급여대장.xlsx", "바로늘편의점_급여대장_2026년_9-11월.xlsx"):
    _cross(_base, "blank_rows_between", blank_after=True)
    _cross(_base, "signature_footer", footer=True)
    _cross(_base, "dash_as_zero", dash_zero=True)


# ───────────────────────── 12회차~: 두 달 탐침 (지난달 승인 재사용)
#
# 데모 장면: "10월에 담당자가 한 번 승인한 것은 11월에 다시 묻지 않는다. 다만 숫자가 안 맞거나, 다른 사업장·다른 사람이면 규칙을 붙이지 않는다."

from . import headers as _H
from .probes import by_name, month_title, read_with


def _cafe_month(d, ym, edit=None, fname=None, xlsx=False):
    t, h, b, tot = _rows()
    t = month_title(t, ym)
    if edit:
        t, h, b, tot = edit(t, h, b, tot)
    rows = [[t], h] + b + [tot]
    name = fname or f"카페소라결_급여대장_{ym}" + (".xlsx" if xlsx else ".csv")
    return write_xlsx(d, rows, name=name) if xlsx else write_csv(d, rows, name=name)


def _rename_col(old, new):
    def edit(t, h, b, tot):
        return t, [new if x == old else x for x in h], b, tot
    return edit


def _pair(d, month1, approve, month2, expect):
    """month1/month2: (dir) -> path, approve(store, recs1), expect(recs1, recs2) -> (ok, why, wrong, reask)."""
    import os
    from .review import Store
    store = Store(os.path.join(d, "review"))
    d1, d2 = os.path.join(d, "m1"), os.path.join(d, "m2")
    os.makedirs(d1); os.makedirs(d2)
    recs1 = read_with(store, month1(d1))
    approve(store, recs1)
    recs2 = read_with(store, month2(d2))
    return expect(recs1, recs2)


def _col_rule(raw, std):
    def approve(store, recs1):
        r = next(x for x in recs1 if any(i.name_raw == raw for i in x.items) and x.status.value == "보류")
        store.add_rule("column_std", {"workplace": r.workplace, "kind": "지급", "header": _H.norm(raw), "raw": raw, "std": std},
                       "담당자", "후보 선택", {"record_id": r.record_id})
    return approve


def _expect(held2=(), by_rule=(), must_hold=(), reask_names=()):
    """held2: 다음 달 보류여야 하는 사람 (새 문제). by_rule: 위임 규칙으로 확정돼야 하는 사람.
    must_hold: 규칙이 붙으면 안 돼서 보류여야 하는 사람 (확정되면 틀린 확정). reask_names: 재질문으로 셀 사람 (= by_rule)."""
    def check(recs1, recs2):
        n2 = by_name(recs2)
        held = sorted(n for n, r in n2.items() if r.status.value != "확정")
        wrong = sum(1 for n in must_hold if n in n2 and n2[n].status.value == "확정")
        reask = sum(1 for n in (reask_names or by_rule) if n in n2 and n2[n].status.value != "확정")
        not_rule = [n for n in by_rule if n in n2 and (n2[n].status.value != "확정" or n2[n].confirmed_by != "위임 규칙")]
        want = sorted(set(held2) | set(must_hold))
        ok = held == want and not not_rule and wrong == 0 and len(n2) == 5
        why = "" if ok else f"다음 달 보류 {held} (기대 {want}), 규칙 확정 안 됨 {not_rule}, 틀린 확정 {wrong}"
        return ok, why, wrong, reask
    return check


def pair_probe(**kw):
    def deco(fn):
        from .probes import PROBES, Probe
        PROBES.append(Probe(name=fn.__name__, build=None, pair=fn, **kw))
        return fn
    return deco


@pair_probe(since="12")
def reuse_column_same(d):
    """10월 '시간외수당'을 연장근로수당으로 승인(위임) → 11월 같은 파일 모양 → 하현빈 규칙으로 확정."""
    ren = _rename_col("연장 수당", "시간외수당")
    return _pair(d, lambda x: _cafe_month(x, "2026-10", ren), _col_rule("시간외수당", "연장근로수당"),
                 lambda x: _cafe_month(x, "2026-11", ren), _expect(by_rule=("하현빈",)))


@pair_probe(since="12")
def reuse_column_spacing(d):
    """11월엔 헤더가 '시간외 수당'(띄어쓰기) → 같은 헤더로 보고 규칙 적용."""
    return _pair(d, lambda x: _cafe_month(x, "2026-10", _rename_col("연장 수당", "시간외수당")),
                 _col_rule("시간외수당", "연장근로수당"),
                 lambda x: _cafe_month(x, "2026-11", _rename_col("연장 수당", "시간외 수당")), _expect(by_rule=("하현빈",)))


@pair_probe(since="12")
def reuse_column_moved_xlsx(d):
    """11월엔 엑셀로, '시간외수당' 열이 표 맨 끝(실수령액 뒤)으로 옮겨짐."""
    def moved(t, h, b, tot):
        t, h, b, tot = _rename_col("연장 수당", "시간외수당")(t, h, b, tot)
        i = h.index("시간외수당")
        mv = lambda r: r[:i] + r[i + 1:] + [r[i]]
        return t, mv(h), [mv(r) for r in b], mv(tot)
    return _pair(d, lambda x: _cafe_month(x, "2026-10", _rename_col("연장 수당", "시간외수당")),
                 _col_rule("시간외수당", "연장근로수당"),
                 lambda x: _cafe_month(x, "2026-11", moved, xlsx=True), _expect(by_rule=("하현빈",)))


@pair_probe(since="12")
def reuse_plus_new_quirk(d):
    """11월: 승인한 '시간외수당'은 그대로 + 새 열 '야간식대' 30,000원(박나우, 지급계·실수령·합계 반영) → 박나우만 새로 묻기."""
    def new(t, h, b, tot):
        t, h, b, tot = _rename_col("연장 수당", "시간외수당")(t, h, b, tot)
        gi, ni = h.index("지급액 계"), h.index("실수령액")
        h = h[:gi] + ["야간식대"] + h[gi:]
        out = []
        for r in b + [tot]:
            add = 30000 if r[0] in ("박나우", "합계") else 0
            r = list(r)
            if add:
                r[gi] = f"{num(r[gi]) + add:,}"
                r[ni] = f"{num(r[ni]) + add:,}"
            out.append(r[:gi] + [f"{add:,}" if add else ""] + r[gi:])
        return t, h, out[:-1], out[-1]
    def expect(recs1, recs2):
        ok, why, wrong, reask = _expect(held2=("박나우",), by_rule=("하현빈",))(recs1, recs2)
        return ok, why, wrong, reask
    return _pair(d, lambda x: _cafe_month(x, "2026-10", _rename_col("연장 수당", "시간외수당")),
                 _col_rule("시간외수당", "연장근로수당"), lambda x: _cafe_month(x, "2026-11", new), expect)


@pair_probe(since="12")
def no_reuse_other_workplace(d):
    """11월 파일이 다른 사업장('카페소라결 망원') → 성수에서 승인한 규칙을 붙이지 않음 → 하현빈 다시 보류가 맞음."""
    def other(t, h, b, tot):
        t, h, b, tot = _rename_col("연장 수당", "시간외수당")(t, h, b, tot)
        return t.replace("카페소라결 성수", "카페소라결 망원"), h, b, tot
    return _pair(d, lambda x: _cafe_month(x, "2026-10", _rename_col("연장 수당", "시간외수당")),
                 _col_rule("시간외수당", "연장근로수당"),
                 lambda x: _cafe_month(x, "2026-11", other, fname="카페소라결망원_급여대장_2026-11.csv"),
                 _expect(must_hold=("하현빈",), reask_names=()))


@pair_probe(since="12")
def no_reuse_when_numbers_break(d):
    """11월 '시간외수당'이 연장 8시간으로 재현되지 않는 금액(300,000, 지급계·실수령·합계는 맞춤) → 이름 규칙은 붙어도
    계산방법 검사에서 안 맞아 보류가 맞음."""
    def broke(t, h, b, tot):
        t, h, b, tot = _rename_col("연장 수당", "시간외수당")(t, h, b, tot)
        oi, gi, ni = h.index("시간외수당"), h.index("지급액 계"), h.index("실수령액")
        diff = 300000 - num(b[0][oi])
        for r in (b[0], tot):
            r[oi] = f"{num(r[oi]) + diff:,}"
            r[gi] = f"{num(r[gi]) + diff:,}"
            r[ni] = f"{num(r[ni]) + diff:,}"
        return t, h, b, tot
    return _pair(d, lambda x: _cafe_month(x, "2026-10", _rename_col("연장 수당", "시간외수당")),
                 _col_rule("시간외수당", "연장근로수당"), lambda x: _cafe_month(x, "2026-11", broke),
                 _expect(must_hold=("하현빈",), reask_names=()))


def _blank_weekly(name):
    """주 근무시간·주휴 시간을 모두 비움 → 주휴수당 계산 근거가 원본에 없음 (주휴 시간만 있어도 근거가 되므로 둘 다 비워야 함 —
    12회차 처음엔 주 근무시간만 비워 문제가 아닌 것을 문제로 착각했다)."""
    def edit(t, h, b, tot):
        wi, hi = h.index("주 근무시간"), h.index("주휴 시간")
        for r in b:
            if r[0] == name:
                r[wi] = r[hi] = ""
        return t, h, b, tot
    return edit


def _weekly_rule(name, hours):
    def approve(store, recs1):
        r = next(x for x in recs1 if x.employee.name == name)
        store.add_rule("weekly_hours", {"workplace": r.workplace, "name": r.employee.name, "birth": r.employee.birth or "",
                                        "hours": str(hours)}, "담당자", f"근로계약서 주 {hours}시간", {"rid": r.record_id})
    return approve


@pair_probe(since="12")
def reuse_weekly_hours(d):
    """10월 박나우 주 근무시간 칸이 비어 주휴수당 계산 근거 없음 → 근로계약서 주 30시간 위임 → 11월도 비어 있지만 규칙으로 확정."""
    return _pair(d, lambda x: _cafe_month(x, "2026-10", _blank_weekly("박나우")), _weekly_rule("박나우", 30),
                 lambda x: _cafe_month(x, "2026-11", _blank_weekly("박나우")), _expect(by_rule=("박나우",)))


@pair_probe(since="12")
def no_reuse_weekly_other_person(d):
    """11월의 박나우는 생년월일이 다른 사람(동명 신입) → 지난달 박나우의 계약 시간을 붙이면 안 됨 → 보류가 맞음."""
    def newcomer(t, h, b, tot):
        t, h, b, tot = _blank_weekly("박나우")(t, h, b, tot)
        bi = h.index("생년월일")
        next(r for r in b if r[0] == "박나우")[bi] = "06.01.15"
        return t, h, b, tot
    return _pair(d, lambda x: _cafe_month(x, "2026-10", _blank_weekly("박나우")), _weekly_rule("박나우", 30),
                 lambda x: _cafe_month(x, "2026-11", newcomer), _expect(must_hold=("박나우",), reask_names=()))


# ───────────────────────── 13회차: 두 달 탐침 2 — 메모 승인, 시급 인상, 신입

def _memo_month(memo_by_name):
    """식대를 칸에서 빼고(지급액 계에는 그대로) 비고에 '식대 20만 포함' 같은 메모 → 메모 후보 질문."""
    def edit(t, h, b, tot):
        mi = h.index("식대")
        h = h + ["비고"]
        b2 = []
        for r in b:
            r = list(r)
            memo = memo_by_name.get(r[0], "")
            if memo:
                r[mi] = "0"
            b2.append(r + [memo])
        tot = list(tot)
        tot[mi] = f"{sum(num(r[mi]) or 0 for r in b2):,}"
        return t, h, b2, tot + [""]
    return edit


def _memo_rule(name, std):
    def approve(store, recs1):
        r = next(x for x in recs1 if x.employee.name == name)
        store.add_action("add_item", {"rid": r.record_id}, {"kind": "지급", "name": std, "std": std, "value": "200000",
                                                            "basis": r.memo}, "담당자", "메모 확인")
        store.add_rule("memo_item", {"workplace": r.workplace, "std": std}, "담당자", "메모 확인", {"rid": r.record_id})
    return approve


@pair_probe(since="13")
def reuse_memo_wording_changes(d):
    """10월 하현빈 '식대 20만 포함' 승인(위임) → 11월 메모가 '밥값 200,000원 포함'으로 말만 바뀜 → 규칙으로 확정."""
    return _pair(d, lambda x: _cafe_month(x, "2026-10", _memo_month({"하현빈": "식대 20만 포함"})), _memo_rule("하현빈", "식대"),
                 lambda x: _cafe_month(x, "2026-11", _memo_month({"하현빈": "밥값 200,000원 포함"})), _expect(by_rule=("하현빈",)))


@pair_probe(since="13")
def reuse_memo_other_person(d):
    """11월엔 윤동우(식대 100,000)에게도 같은 유형 메모 '식대 10만 포함' → 같은 사업장 같은 유형이라 규칙으로 확정."""
    return _pair(d, lambda x: _cafe_month(x, "2026-10", _memo_month({"하현빈": "식대 20만 포함"})), _memo_rule("하현빈", "식대"),
                 lambda x: _cafe_month(x, "2026-11", _memo_month({"하현빈": "식대 20만 포함", "윤동우": "식대 10만 포함"})),
                 _expect(by_rule=("하현빈", "윤동우")))


@pair_probe(since="13")
def no_reuse_memo_amount_mismatch(d):
    """11월 메모가 '식대 15만 포함'인데 빠진 금액은 200,000 → 메모 금액이 차이를 못 메우므로 규칙을 붙이면 안 됨 → 보류."""
    return _pair(d, lambda x: _cafe_month(x, "2026-10", _memo_month({"하현빈": "식대 20만 포함"})), _memo_rule("하현빈", "식대"),
                 lambda x: _cafe_month(x, "2026-11", _memo_month({"하현빈": "식대 15만 포함"})),
                 _expect(must_hold=("하현빈",), reask_names=()))


@pair_probe(since="13")
def reuse_weekly_after_raise(d):
    """11월 박나우 시급 인상 10,320 → 10,500 (기본급·주휴·지급계·실수령·합계 모두 새 시급으로) → 계약 시간 규칙은 그대로 유효."""
    def raised(t, h, b, tot):
        t, h, b, tot = _blank_weekly("박나우")(t, h, b, tot)
        r = next(x for x in b if x[0] == "박나우")
        si, mi = h.index("시급"), h.index("월 근로시간")
        bi, wi, gi, ni = h.index("기본급"), h.index("주휴 수당"), h.index("지급액 계"), h.index("실수령액")
        old_b, old_w = num(r[bi]), num(r[wi])
        new_b = round(10500 * float(num(r[mi])))
        new_w = 10500 * 24
        r[si], r[bi], r[wi] = "10,500", f"{new_b:,}", f"{new_w:,}"
        diff = (new_b - old_b) + (new_w - old_w)
        for row in (r, tot):
            row[gi] = f"{num(row[gi]) + diff:,}"
            row[ni] = f"{num(row[ni]) + diff:,}"
        for k, dv in ((bi, new_b - old_b), (wi, new_w - old_w)):
            tot[k] = f"{num(tot[k]) + dv:,}"
        return t, h, b, tot
    return _pair(d, lambda x: _cafe_month(x, "2026-10", _blank_weekly("박나우")), _weekly_rule("박나우", 30),
                 lambda x: _cafe_month(x, "2026-11", raised), _expect(by_rule=("박나우",)))


# ───────────────────────── 14회차: 함정 겹치기 (combos.py)에서 찾은 것

@probe(since="14", expect="hold")
def total_on_top_typo(d):
    """합계 행이 헤더 바로 밑 + 합계 숫자 오타 → 전원 보류여야 함 (전엔 위쪽 합계 행은 검산을 건너뛰어 전원 확정)."""
    t, h, b, tot = _rows()
    gi = h.index("지급액 계")
    tot[gi] = f"{num(tot[gi]) + 1000:,}"
    return write_xlsx(d, [[t], h, tot] + b)


@probe(since="14", expect="hold")
def total_on_top_missing_row(d):
    """합계 행이 위 + 박나우 성명 칸이 빔 (그 행을 못 읽음) → 남은 4명도 조용히 확정되면 안 됨."""
    t, h, b, tot = _rows()
    b[1][0] = ""
    return write_xlsx(d, [[t], h, tot] + b)


# ───────────────────────── 15회차 (탐색 4, 밤샘 루프): 숫자·표기·라벨의 실무 변형

def _csv_with(d, rows, delim=","):
    import csv as _csv
    p = write_csv(d, [])
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        _csv.writer(f, delimiter=delim).writerows(rows)
    return p


@probe(since="15", expect="hold")
def european_thousands_semicolon(d):
    """유럽식 엑셀 설정의 세미콜론 CSV: 천 단위가 마침표 ('2.920.000') → 소수로 읽어 확정되면 안 됨."""
    t, h, b, tot = _rows()
    conv = lambda r: [x.replace(",", ".") if k >= 3 else x for k, x in enumerate(r)]
    return _csv_with(d, [[t], h] + [conv(r) for r in b] + [conv(tot)], ";")


def _refund(fmt):
    def build(d):
        t, h, b, tot = _rows()
        r = next(x for x in b if x[0] == "윤동우")
        ti, di, ni = h.index("소득세"), h.index("공제액 계"), h.index("실수령액")
        v = num(r[ti])
        r[ti] = fmt(f"{v:,}")
        for row in (r, tot):
            row[di] = f"{num(row[di]) - 2 * v:,}"
            row[ni] = f"{num(row[ni]) + 2 * v:,}"
        return write_xlsx(d, [[t], h] + b + [tot], numeric=False)
    return build


probe(since="15", expect="hold_only", who=("윤동우",), name="accounting_paren_refund")(_refund(lambda s: f"({s})"))
probe(since="15", expect="hold_only", who=("윤동우",), name="trailing_minus_refund")(_refund(lambda s: f"{s}-"))


@probe(since="15")
def decimal_zero_cents(d):
    """금액에 '.00' ('2,920,000.00') — 회계 프로그램 CSV 내보내기."""
    t, h, b, tot = _rows()
    m = lambda r: [f"{x}.00" if k >= 8 and x else x for k, x in enumerate(r)]
    return write_csv(d, [[t], h] + [m(r) for r in b] + [m(tot)])


def _total_label(label):
    def build(d):
        t, h, b, tot = _rows()
        tot = [label] + tot[1:]
        return write_xlsx(d, [[t], h] + b + [tot])
    return build


for _lab, _nm in (("합 계", "total_label_spaced"), ("총계", "total_label_chonggye")):
    probe(since="15", name=_nm)(_total_label(_lab))
probe(since="15", name="total_label_english")(_total_label("Total"))
probe(since="17", name="total_label_grand_total")(_total_label("GRAND TOTAL"))


@probe(since="17", rename={"윤동우": "SUM SOPHEA"})
def foreign_name_sum(d):
    """반대 함정: 'Sum'으로 시작하는 실제 이름 (캄보디아 성) → 합계 행으로 버리면 안 됨."""
    t, h, b, tot = _rows()
    b[-1][0] = "SUM SOPHEA"
    return write_xlsx(d, [[t], h] + b + [tot])


@probe(since="15")
def total_label_merged(d):
    """'합계'가 A~H 병합 칸에."""
    t, h, b, tot = _rows()
    def after(ws):
        r = 3 + len(b)
        ws.merge_cells(start_row=r, end_row=r, start_column=1, end_column=8)
    return write_xlsx(d, [[t], h] + b + [tot], after=after)


@probe(since="15")
def emp_code_prefix_in_name(d):
    """성명 칸에 사번이 앞에 ('A001 하현빈') → 명세서 성명은 '하현빈'이어야 함 (확정된다면)."""
    t, h, b, tot = _rows()
    for i, r in enumerate(b):
        r[0] = f"A{i + 1:03d} {r[0]}"
    return write_xlsx(d, [[t], h] + b + [tot])


@probe(since="15")
def rrn_masked_birth(d):
    """생년월일 열 대신 '주민번호' 앞자리+뒤 첫 자리 ('801003-1******')."""
    t, h, b, tot = _rows()
    bi = h.index("생년월일")
    h = list(h); h[bi] = "주민등록번호"
    for r in b:
        yy, mm, dd = r[bi].split(".")
        sex = "1" if int(yy) > 30 else "3"
        r[bi] = f"{yy}{mm}{dd}-{sex}******"
    return write_xlsx(d, [[t], h] + b + [tot])


@probe(since="15")
def title_month_no_year(d):
    """제목은 '11월분 급여대장'뿐, 연도는 지급일에만."""
    t, h, b, tot = _rows()
    return write_xlsx(d, [["카페소라결 성수 11월분 급여대장 (지급일 2026-11-25)"], h] + b + [tot])


@probe(since="15")
def title_dot_period(d):
    """제목의 귀속을 '2026.11'로, 지급일은 '2026.11.25'."""
    t, h, b, tot = _rows()
    return write_xlsx(d, [["카페소라결 성수 급여대장 (귀속 2026.11, 지급일 2026.11.25)"], h] + b + [tot])


@probe(since="15")
def bilingual_header_rows(d):
    """헤더 두 줄: 위 한글, 아래 영문 번역 (외국인 직원용)."""
    t, h, b, tot = _rows()
    en = ["Name", "Birth", "Type", "Hourly wage", "Weekly hours", "Monthly hours", "Weekly holiday hours", "Overtime hours",
          "Base pay", "Weekly holiday pay", "Overtime pay", "Meal allowance", "Gross pay", "National pension",
          "Health insurance", "Long-term care", "Employment insurance", "Income tax", "Local income tax",
          "Total deductions", "Net pay"]
    return write_xlsx(d, [[t], h, en] + b + [tot])


@probe(since="15")
def left_notes_column(d):
    """표 왼쪽 A열에 담당자 메모 ('※ 확인', '신규') — 표는 B열부터."""
    t, h, b, tot = _rows()
    notes = ["※ 확인", "", "신규", "", ""]
    return write_xlsx(d, [["", t], [""] + h] + [[n] + r for n, r in zip(notes, b)] + [[""] + tot])


@probe(since="15")
def name_linebreak_position(d):
    """성명 칸 줄바꿈 직책 ('하현빈\n점장')."""
    t, h, b, tot = _rows()
    b[0][0] = "하현빈\n점장"
    return write_xlsx(d, [[t], h] + b + [tot])


# ───────────────────────── 18회차: 성명 칸의 사번 — 반대 함정

@probe(since="18")
def emp_code_suffix_in_name(d):
    """사번이 뒤에 ('하현빈 A001', '박나우_0002')."""
    t, h, b, tot = _rows()
    b[0][0], b[1][0] = "하현빈 A001", "박나우_0002"
    return write_xlsx(d, [[t], h] + b + [tot])


def _namesakes_by_code(recs):
    """사번으로 구분된 동명이인 두 사람: 둘 다 각자 원래 금액으로 읽혀야 함 (확정이면 금액이 맞아야 함)."""
    import os
    from .probes import RAW, BASE
    from .stress import _read, _sig
    base = {r.employee.name: _sig(r) for r in _read(os.path.join(RAW, BASE + ".csv")).records}
    km = sorted((r for r in recs if r.employee.name == "김민수"), key=lambda r: r.employee.emp_no or "")
    want = [base["하현빈"], base["박나우"]]
    wrong = sum(1 for r, w in zip(km, want) if r.status.value == "확정" and _sig(r) != w)
    ok = len(recs) == 5 and len(km) == 2 and [r.employee.emp_no for r in km] == ["A001", "A002"] and not wrong and all(r.status.value == "확정" for r in recs)
    return ok, "" if ok else f"읽음 {len(recs)}, 김민수 {[(r.employee.emp_no, r.status.value) for r in km]}", wrong


@probe(since="18", validate=_namesakes_by_code)
def namesakes_by_code(d):
    """'A001 김민수' / 'A002 김민수' (생년월일 열은 통째로 빔) → 사번이 다르니 동명이인으로 구분해 둘 다 확정."""
    t, h, b, tot = _rows()
    bi = h.index("생년월일")
    b[0][0], b[1][0] = "A001 김민수", "A002 김민수"
    for r in b:
        r[bi] = ""
    return write_xlsx(d, [[t], h] + b + [tot])


@probe(since="18")
def section_rows_with_numbers(d):
    """반대 함정: 성명 열에 '2026-11 급여'·'01 상여' 같은 구분 줄 (금액 없음) → 직원으로 읽으면 안 됨."""
    t, h, b, tot = _rows()
    sec = lambda s: [s] + [""] * 7 + [""] * (len(h) - 8)
    return write_xlsx(d, [[t], h, sec("2026-11 급여")] + b[:3] + [sec("01 상여")] + b[3:] + [tot])


# ───────────────────────── 19회차: 성명 칸 줄바꿈 — 반대 함정 (좁은 칸에서 이름이 접힌 것은 이어 붙여야 함)

@probe(since="19", rename={"박나우": "남궁민수", "윤동우": "NGUYEN VAN AN"})
def name_wrapped_narrow_cell(d):
    """'남궁⏎민수', 'NGUYEN⏎VAN AN' (칸이 좁아 이름이 접힘) → '남궁민수', 'NGUYEN VAN AN'."""
    t, h, b, tot = _rows()
    b[1][0], b[4][0] = "남궁\n민수", "NGUYEN\nVAN AN"
    return write_xlsx(d, [[t], h] + b + [tot])


@probe(since="19")
def name_linebreak_paren_status(d):
    """'김영우⏎(신규)', '민하석⏎알바'."""
    t, h, b, tot = _rows()
    b[2][0], b[3][0] = "김영우\n(신규)", "민하석\n알바"
    return write_xlsx(d, [[t], h] + b + [tot])


# ───────────────────────── 20회차: 겹치기에서 찾은 것 — 한영 2줄 헤더 + 표 중간 반복 헤더

_EN = ["Name", "Birth", "Type", "Hourly wage", "Weekly hours", "Monthly hours", "Weekly holiday hours", "Overtime hours",
       "Base pay", "Weekly holiday pay", "Overtime pay", "Meal allowance", "Gross pay", "National pension",
       "Health insurance", "Long-term care", "Employment insurance", "Income tax", "Local income tax",
       "Total deductions", "Net pay"]


@probe(since="20")
def bilingual_header_repeated(d):
    """한영 2줄 헤더 + 페이지 넘김 반복 헤더(한글 줄만) → 표 하나로 5명 확정."""
    t, h, b, tot = _rows()
    return write_xlsx(d, [[t], h, _EN] + b[:3] + [h] + b[3:] + [tot])


@probe(since="20", expect="hold")
def bilingual_header_repeated_total_typo(d):
    """위 모양 + 합계 행 오타 → 전원 보류 (전엔 표가 쪼개져 위쪽 3명이 합계 검산 없이 확정)."""
    t, h, b, tot = _rows()
    gi = h.index("지급액 계")
    tot = list(tot); tot[gi] = f"{num(tot[gi]) + 1000:,}"
    return write_xlsx(d, [[t], h, _EN] + b[:3] + [h] + b[3:] + [tot])



# ───────────────────────── 21회차: 근태 보조 시트 이름 맞추기 (다른 배포 파일 겹치기에서 찾음)
#
# 말랑솔분식 파일은 '급여대장' 시트 + '근태집계' 시트(이름·시간)다. 시간은 이름으로 붙는다.
# 성명 칸에 사번·직책이 붙으면 ('E001 강채훈', '강채훈⏎매니저') 급여 표 쪽만 이름을 다듬고 근태 쪽은 안 다듬어서
# 시간이 안 붙고 보류됐다 (안전한 쪽이지만 원본은 확정). 이제 양쪽이 같은 규칙(_clean_name)으로 다듬는다.

def _mallang(edit):
    """말랑솔분식 원본 엑셀을 복사해 edit(wb) 적용."""
    import glob as _g
    import os
    from .probes import RAW
    src = [p for p in _g.glob(os.path.join(RAW, "*.xlsx")) if "말랑솔" in p][0]

    def build(d):
        import openpyxl
        wb = openpyxl.load_workbook(src)
        edit(wb)
        p = os.path.join(d, os.path.basename(src))
        wb.save(p)
        return p
    return build


def _mallang_same(who_held=()):
    """원본과 같은 금액·상태여야 함. who_held: 보류여야 하는 사람 (그 사람은 확정되면 틀린 확정)."""
    def check(recs):
        import glob as _g
        import os
        from .probes import RAW
        from .stress import _read, _sig
        src = [p for p in _g.glob(os.path.join(RAW, "*.xlsx")) if "말랑솔" in p][0]
        base = {r.employee.name: (_sig(r), r.status.value) for r in _read(src).records}
        got = {r.employee.name: (_sig(r), r.status.value) for r in recs}
        wrong = sum(1 for n, (s, st) in got.items() if st == "확정" and (n in who_held or base.get(n, (None,))[0] != s))
        want = {n: (s, "보류" if n in who_held else st) for n, (s, st) in base.items()}
        ok = got == want and not wrong
        return ok, "" if ok else f"읽음 {sorted((n, st) for n, (s, st) in got.items())}", wrong
    return check


def _code_names(sheet_codes):
    def edit(wb):
        for ws in wb.worksheets:
            codes = sheet_codes.get(ws.title, {})
            for row in ws.iter_rows():
                for c in row:
                    if isinstance(c.value, str) and c.value.strip() in codes:
                        c.value = f"{codes[c.value.strip()]} {c.value.strip()}"
    return edit


_MAL = ["강채훈", "명수석", "안예혁", "박성혁"]


@probe(since="21", validate=_mallang_same())
def attendance_sheet_coded_names(d):
    """급여대장·근태집계 두 시트 모두 'E001 강채훈' 꼴 → 이름·사번이 같으니 시간이 붙고 원본처럼 확정."""
    codes = {n: f"E{i:03d}" for i, n in enumerate(_MAL, 1)}
    return _mallang(_code_names({"급여대장": codes, "근태집계": codes}))(d)


@probe(since="21", validate=_mallang_same())
def attendance_sheet_plain_names(d):
    """급여대장만 'E001 강채훈'·'강채훈⏎매니저', 근태집계는 그냥 이름 → 같은 사람이니 시간이 붙어야 함."""
    def edit(wb):
        _code_names({"급여대장": {n: f"E{i:03d}" for i, n in enumerate(_MAL[1:], 2)}})(wb)
        for row in wb["급여대장"].iter_rows():
            for c in row:
                if c.value == "강채훈":
                    c.value = "강채훈\n매니저"
    return _mallang(edit)(d)


@probe(since="21", validate=_mallang_same(who_held=("안예혁",)))
def attendance_sheet_code_mismatch(d):
    """반대 함정: 급여대장 'E003 안예혁', 근태집계 'E009 안예혁' → 사번이 다르면 다른 사람일 수 있어 시간을 붙이지 않음 → 안예혁 보류."""
    pay = {n: f"E{i:03d}" for i, n in enumerate(_MAL, 1)}
    att = dict(pay, 안예혁="E009")
    return _mallang(_code_names({"급여대장": pay, "근태집계": att}))(d)


# ───────────────────────── 22회차: 2행1인 결재란 (다른 배포 파일 겹치기에서 찾음)
#
# 급여대장출력(2행1인 — 이름 줄 + 근무일수 줄)의 아래에 '작성자 / 확인 | 대표 | (인)' 결재란을 붙이면 '확인'을 직원으로 읽어
# 5명이 됨 (금액이 없어 보류 — 안전한 쪽). 가로표에는 '금액 없는 이름 줄은 직원 아님' 규칙이 있었는데 2행1인은 빠져 있었다.
# 이제 2행1인은 이름 줄과 (다음 사람 줄이 아니면) 그다음 줄까지 보고 금액이 하나도 없으면 직원으로 보지 않는다.

def _raw_file(key):
    import glob as _g
    import os
    from .probes import RAW
    return [p for p in _g.glob(os.path.join(RAW, "*.xlsx")) if key in p][0]


def _raw_edit(key, edit):
    def build(d):
        import os
        import openpyxl
        src = _raw_file(key)
        wb = openpyxl.load_workbook(src)
        edit(wb)
        p = os.path.join(d, os.path.basename(src))
        wb.save(p)
        return p
    return build


def _same_as_raw(key, changed=()):
    """원본과 같은 사람·금액·상태. changed: 금액을 일부러 바꾼 사람 — 읽혀만 있으면 되고 확정이면 금액이 바뀐 값이어야."""
    def check(recs):
        from .stress import _read, _sig
        base = {r.employee.name: (_sig(r), r.status.value) for r in _read(_raw_file(key)).records}
        got = {r.employee.name: (_sig(r), r.status.value) for r in recs}
        wrong = sum(1 for n, (s, st) in got.items() if st == "확정" and n not in changed and base.get(n, (None,))[0] != s)
        wrong += sum(1 for n, (s, st) in got.items() if st == "확정" and n in changed and s == base[n][0])
        ok = (set(got) == set(base) and not wrong
              and all(got[n] == base[n] for n in base if n not in changed))
        return ok, "" if ok else f"읽음 {sorted((n, st) for n, (s, st) in got.items())}", wrong
    return check


def _signoff(ws, rows):
    last = ws.max_row + 2
    for i, row in enumerate(rows):
        for j, v in enumerate(row, 1):
            ws.cell(last + i, j, v)


@probe(since="22", validate=_same_as_raw("급여대장출력"))
def two_row_signoff_footer(d):
    """2행1인 아래 결재란 '작성자: 김담당' / '확인 | 대표 | (인)' → 직원 아님, 원본 4명 그대로."""
    return _raw_edit("급여대장출력", lambda wb: _signoff(wb.worksheets[0], [["작성자: 김담당"], ["확인", "대표", "(인)"]]))(d)


@probe(since="22", validate=_same_as_raw("급여대장출력"))
def two_row_signoff_two_lines(d):
    """결재란이 두 줄 ('담당 | 팀장 | 대표' / '확인 | 검토 | 승인') → 둘째 줄이 첫 줄의 '다음 줄'로 보여도 금액이 없으니 직원 아님."""
    return _raw_edit("급여대장출력", lambda wb: _signoff(wb.worksheets[0], [["담당", "팀장", "대표"], ["확인", "검토", "승인"]]))(d)


def _zero_first(wb):
    """반대 함정: 첫 직원(임상재) 금액 칸을 모두 0으로 (무급 휴직 같은 0원 줄) → 직원으로 남아야 함."""
    import re
    ws = wb.worksheets[0]
    r = next(c.row for row in ws.iter_rows() for c in row if c.value == "임상재")
    for c in ws[r]:
        v = c.value
        if c.column > 3 and (isinstance(v, int) and not isinstance(v, bool) and v >= 1000
                             or isinstance(v, str) and re.fullmatch(r"\d{1,3}(,\d{3})+", v.strip())):
            c.value = "0" if isinstance(v, str) else 0     # 금액만 (시간 '209:00'·날짜는 그대로)


@probe(since="22", validate=_same_as_raw("급여대장출력", changed=("임상재",)))
def two_row_zero_amount_employee(d):
    """반대 함정: 2행1인에서 금액이 모두 0인 직원 → 금액 '없음'이 아니라 0원이므로 직원으로 읽어야 함."""
    return _raw_edit("급여대장출력", _zero_first)(d)
