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
