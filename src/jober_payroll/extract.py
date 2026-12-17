"""Grid → 표 찾기 → PayrollRecord.

지원 배치(layout)
- 가로표: 헤더 1줄 (csv·단순 xlsx·pdf)
- 2단헤더: 윗줄에 근태/지급/공제 그룹, 아랫줄에 항목
- 2행1인: 직원 한 명이 두 줄 (나하고 출력형). 아랫줄에 근무일수·시간
- 전치형: 직원이 열 → 격자를 뒤집어 가로표로 읽는다
- 카드형: 라벨과 값이 짝을 이룬 명세서. 한 시트에 세로로 인쇄한 여러 장도 구분한다.

금액은 모두 원본 셀에서 읽고 SourceRef를 붙인다.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from decimal import Decimal, ROUND_HALF_UP

from . import attendance, bilingual, closing, headers as H, leave_table
from . import ledger as LG
from .context import (DEFAULT_YEAR, UNIT_LABELS, find_pay_date, find_period, find_unit,
                      find_workplace, parse_date, row_field, title_fields)
from .grid import Grid, load, source_grids
from .normalize import parse_amount, parse_hours
from .period_columns import dated_money, references as reference_amounts
from .schema import (Amount, AmountGap, Employee, IncomeType, ItemKind, LineItem,
                     PayrollRecord, SourceRef, Status)


@dataclass
class TableInfo:
    sheet: str
    layout: str
    header_row: int | None
    n_records: int
    period: str | None
    note: str = ""


@dataclass
class FileResult:
    file: str
    kind: str
    records: list[PayrollRecord] = field(default_factory=list)
    tables: list[TableInfo] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)   # 읽지 않은 시트·표와 이유
    aux: list[dict] = field(default_factory=list)       # 근태 보조 시트
    sha: str = ""                                       # 파일 내용 지문 (ver1)
    signals: list[dict] = field(default_factory=list)   # 검토 요청본 문구 (ver1): [{text, loc}]
    origin: dict | None = None                          # 작성처(사무소) 감지 결과 (offices.detect_origin)
    llm: dict | None = None                             # LLM 보조 요약 (docs/22, 켰을 때만)
    ai_provider: str | None = None                      # 웹 자료함의 최초 판독 설정
    joined_pages: set = field(default_factory=set)      # 사번으로 이어 읽은 쪽 (공제 원장·이체 목록) — 빠진 급여표로 세지 않음


# ───────────────────────── 공통 도우미

def _row_text(g: Grid, r: int) -> str:
    parts = []
    for _, v in g.row_values(r):
        if isinstance(v, (dt.date, dt.datetime)):
            parts.append(v.strftime("%Y-%m-%d"))
        else:
            parts.append(str(v).strip())
    return " ".join(parts)


def _norm_birth(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, (dt.date, dt.datetime)):
        return v.strftime("%Y-%m-%d")
    s = str(v).strip()
    m = (re.fullmatch(r"((?:19|20)\d{2})(\d{2})(\d{2})", s)
         or re.fullmatch(r"((?:19|20)\d{2})\s*년\s*(\d{1,2})\s*월\s*(\d{1,2})\s*일", s)
         or re.fullmatch(r"((?:19|20)\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})\.?", s))
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m:
        return f"{int(m.group(3)):04d}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    m = (re.fullmatch(r"(\d{2})[.\-/](\d{2})[.\-/](\d{2})", s)
         or re.fullmatch(r"(\d{2})(\d{2})(\d{2})", s))
    if m:
        yy = int(m.group(1))
        cent = 2000 if yy <= DEFAULT_YEAR % 100 else 1900
        return f"{cent + yy:04d}-{m.group(2)}-{m.group(3)}"
    return s


def _norm_date(v) -> str | None:
    if v is None:
        return None
    d, _, _ = parse_date(v)
    return d or str(v)


def _unreadable(rec, raw, cell, target, item=None):
    question = f"'{raw}' 칸이 숫자가 아님: {cell.value!r} ({cell.ref.label()})"
    rec.amount_gaps.append(AmountGap(target, question, cell.ref, item))
    rec.questions.append(question)


def _total_amount(rec, role, raw, cell, unit):
    key = {H.GROSS: "gross", H.DEDTOT: "deduction_total", H.NET: "net"}[role]
    amount = _money(cell, unit)
    setattr(rec, key, amount)
    if (amount and amount.value is None
            and parse_amount(cell.value, unit_multiplier=unit).kind in ("text", "invalid")):
        _unreadable(rec, raw, cell, key)


def _money(cell, unit) -> Amount | None:
    if cell is None:
        return None
    p = parse_amount(cell.value, unit_multiplier=unit)
    if p.kind == "dash":
        # '-'는 실무에서 대개 0. 0으로 읽되 검산(항목 합 = 합계, 지급 − 공제 = 실지급)을 그대로 거치므로
        # '-'가 0이 아니었다면 합이 안 맞아 보류된다. 값 없음(None)으로 두면 그 칸이 검산에서 빠져 오히려 위험하다.
        return Amount(Decimal(0), cell.ref, note="'-' → 0으로 읽음 (검산이 맞을 때만 확정)")
    if p.value is None:
        return Amount(None, cell.ref, note=p.note)
    v, note = p.value, [p.note] if p.note else []
    if unit != 1:
        note.append(f"{UNIT_LABELS[unit]}×{unit}")
        q = v.quantize(Decimal(1), rounding=ROUND_HALF_UP)
        if q != v and abs(q - v) < Decimal("0.000001"):
            note.append(f"부동소수 오차 보정 {v}→{q}")
            v = q
    return Amount(v, cell.ref, unit=UNIT_LABELS[unit],
                  note=", ".join(n for n in note if n) or None)


def _record_unit(rec, unit, source):
    if unit != 1:
        rec.notes.append(f"금액 단위 {UNIT_LABELS[unit]} → 원 환산 (근거 {source})")
    elif source:
        rec.questions.append(f"{source}. 원본에서 단위를 통일한 후 다시 확인")


def _hours(cell, std) -> Amount | None:
    if cell is None:
        return None
    p = parse_hours(cell.value, days=(std or "").endswith("일수"))
    return Amount(p.value, cell.ref, unit="", note=p.note or None)


def _rid(*parts) -> str:
    return hashlib.sha1("|".join(str(p) for p in parts).encode()).hexdigest()[:10]


def _is_total(text) -> bool:
    return bool(H.TOTAL_ROW_RE.search(re.sub(r"\s", "", str(text or ""))))


# 사람 이름 형식: 한글 2~6자(가운데 띄어쓰기·짧은 괄호 표시 허용) 또는 로마자 이름 (외국인 근로자)
_PERSON_RE = re.compile(r"[가-힣]{1,5}(?: ?[가-힣]{1,5})?(?:\s*\([^)]{1,8}\))?|[A-Za-z][A-Za-z .'\-]{1,40}"
                        r"|[가-힣][*＊○●Ｏ][가-힣]{1,3}")   # 가운데를 가린 이름 (김*우) — 직원으로 읽되 보류
_MASKED_RE = re.compile(r"[가-힣][*＊○●Ｏ][가-힣]")


# 성명 칸 줄바꿈 (19회차): '하현빈⏎점장'(직책) vs '남궁⏎민수'(좁은 칸에서 이름이 접힘). 직책·상태 낱말일 때만 떼고, 아니면 잇는다
_ROLE_WORDS = re.compile(r"[(\[]?(대표|원장|점장|부점장|매니저|실장|팀장|과장|차장|부장|대리|주임|사원|이사|상무|전무|"
                         r"알바|아르바이트|파트|파트타임|정규직?|계약직?|수습|인턴|신규|신입|퇴사|퇴사자|휴직|주간|야간|주말|평일|"
                         r"홀|주방|카운터|매장|배달)[)\]]?")


def _unwrap_name(s: str):
    """줄바꿈이 있는 성명 칸 → (이어 붙인 이름, 뗀 직책). 줄바꿈이 없으면 (s, '')."""
    parts = [p.strip() for p in str(s).splitlines() if p.strip()]
    if len(parts) < 2:
        return str(s).strip(), ""
    tags = [p for p in parts[1:] if _ROLE_WORDS.fullmatch(p)]
    if len(tags) == len(parts) - 1:
        return parts[0], " ".join(t.strip("()[]") for t in tags)
    if all(re.fullmatch(r"[가-힣]+", p) for p in parts):
        return "".join(parts), ""
    return " ".join(parts), ""


def _split_name_tag(s: str):
    """'하현빈(점장)' → ('하현빈', '점장'). 명세서 성명에는 괄호 속 직책·메모를 넣지 않는다.
    괄호가 동명이인 구분이었다면 성명이 같아져 동명이인 검사(생년월일·사번 구분, 없으면 보류)로 넘어간다."""
    m = re.fullmatch(r"([가-힣]{2,5})\s*\(([^)]{1,8})\)", s)
    return (m.group(1), m.group(2)) if m else (s, "")


# 성명 칸에 사번이 붙은 경우 ('A001 하현빈', '하현빈 (2024-031)', '0012_하현빈') — 18회차. 숫자가 2자리 이상 있는 덩어리만 사번으로 본다
_CODE = r"[A-Za-z]{0,4}[-_]?\d{2,10}(?:-\d{1,6})?"
_CODE_PRE_RE = re.compile(rf"\[?({_CODE})\]?(?:\s*[-_/.:]\s*|\s+)(\S.*)")      # 사이에 공백·구분 기호가 꼭 있어야 ('12월분'은 아님)
_CODE_SUF_RE = re.compile(rf"(.*\S)(?:\s*[-_/]\s*|\s+)[\(\[]?({_CODE})[\)\]]?")


def _strip_code(s: str):
    """'A001 하현빈' → ('하현빈', 'A001'). 사번을 떼고 남은 것이 사람 이름 형식일 때만, 아니면 (s, '')."""
    s = s.strip()
    for rx, ni, ci in ((_CODE_PRE_RE, 2, 1), (_CODE_SUF_RE, 1, 2)):
        m = rx.fullmatch(s)
        if not m:
            continue
        rest, code = m.group(ni).strip(), m.group(ci)
        if re.fullmatch(r"(19|20)\d{2}[-.]?\d{1,2}", code) or rest[:1] in "월일년차회주" or H.lookup(rest) or re.search(r"급여|상여|수당|소급|분$", rest):
            continue                                  # '2026-11 급여', '12 월분' 같은 날짜·제목 줄은 이름이 아님
        if re.search(r"[가-힣A-Za-z]{2}", rest) and _PERSON_RE.fullmatch(rest):
            return rest, code
    return s, ""


def _is_name(v) -> bool:
    if not isinstance(v, str):
        return False
    s = _strip_code(_unwrap_name(v)[0])[0]
    if not s or _is_total(s) or s.startswith("※"):
        return False
    if s in ("계속", "이월", "앞쪽", "전쪽", "이어서", "다음쪽"):                # 쪽 넘김 표시 ('M-085 | 계속 | 공제 …')
        return False
    if re.fullmatch(r"[\d,.\-:]+(일|시간)?", s):
        return False
    if re.search(r"[가-힣\d](팀|본부|사업부|부서)$", s) and len(s) >= 3:      # '기획팀'은 사람 이름이 아니라 부서
        return False
    return bool(_PERSON_RE.fullmatch(s)) and len(re.sub(r"[^가-힣A-Za-z]", "", s)) >= 2


def _income_type(ctx_text: str, sheet: str, col_raws: list[str]) -> IncomeType:
    """표 전체로 본 소득 구분. 직원마다 다를 수 있으므로 최종 판단은 _row_income이 한다."""
    t = f"{ctx_text} {sheet} {' '.join(col_raws)}"
    if re.search(r"강사료|사업소득|3\.3%|\(3%\)", t):
        return IncomeType.BUSINESS
    if re.search(r"일용", t):
        return IncomeType.DAILY
    return IncomeType.WAGE


_ROW_BUSINESS = re.compile(r"사업소득|3\.3\s*%|프리랜서|위촉")
_ROW_DAILY = re.compile(r"일용")
_ROW_WAGE = re.compile(r"근로소득|정규직|계약직|상용직|촉탁|^근로(?:자|\(|$)")


def _row_income_word(texts) -> set:
    """직원 줄의 짧은 글자 칸(고용구분·소득구분 등)이 말하는 소득 구분. 긴 글(비고·메모)은 보지 않는다."""
    found = set()
    for t in texts:
        t = re.sub(r"\s+", "", str(t))
        if len(t) > 16:
            continue
        if _ROW_DAILY.search(t):           # '일용근로소득'은 일용
            found.add(IncomeType.DAILY)
        elif _ROW_BUSINESS.search(t):
            found.add(IncomeType.BUSINESS)
        elif _ROW_WAGE.search(t):
            found.add(IncomeType.WAGE)
    return found


def _row_income(rec, table: IncomeType, texts) -> tuple[IncomeType, str | None]:
    """직원별 소득 구분과 물어볼 말. 사업소득은 명세서 대상에서 빠지므로, 근거가 엇갈리면 빼지 않고 보류한다.
    (팀원 시험 04·08: 강사 2명 때문에 같은 표의 정규직까지 모두 '제외'되던 것)"""
    said = _row_income_word(texts)
    insured = [i.name_raw for i in rec.items if i.name_std in ("국민연금", "건강보험")
               and i.kind == ItemKind.DEDUCTION and i.amount.value]
    if len(said) == 1:
        kind = next(iter(said))
        if kind == IncomeType.BUSINESS and insured:
            return IncomeType.WAGE, f"사업소득으로 적혀 있는데 {'·'.join(insured)}을(를) 공제함 — 근로자인지 확인 필요"
        return kind, None
    if len(said) > 1:
        return IncomeType.WAGE, f"소득 구분이 엇갈림({' / '.join(sorted(k.value for k in said))}) — 근로자인지 확인 필요"
    if table == IncomeType.BUSINESS and insured:
        return IncomeType.WAGE, f"사업소득이 섞인 표인데 이 직원은 {'·'.join(insured)}을(를) 공제함 — 근로자인지 확인 필요"
    return table, None


# ───────────────────────── 진입점

def extract_file(path: str, default_year=DEFAULT_YEAR, *, join_attendance=True) -> FileResult:
    fname = os.path.basename(path)
    res = FileResult(fname, fname.lower().rsplit(".", 1)[-1])
    try:
        grids = source_grids(path)
    except Exception as e:  # NF-5: 죽지 않고 미지원 표시
        reason = str(e)
        if res.kind == "pdf" and (type(e).__name__ == "PDFPasswordIncorrect"
                                  or type(e.__context__).__name__ == "PDFPasswordIncorrect"
                                  or reason == "PDFPasswordIncorrect"):
            reason = "암호가 걸린 PDF예요. 작성처에 열람 가능한 급여대장을 요청해 주세요."
        res.errors.append(f"파일 열기 실패: {reason or '파일 형식과 손상 여부를 확인해 주세요.'}")
        return res
    file_texts = []  # 다른 시트에서 볼 맥락 (예: 거래처 목록)
    for g in grids:
        if g.hidden_sheet:
            res.skipped.append(f"'{g.sheet}'은 숨긴 시트라 제외했어요. 급여 대상이 있다면 시트를 표시하고 다시 올려 주세요.")
            continue
        notes = list(g.notes)
        lg = LG.find(g)
        if lg:                                    # 전표·원장형 (한 줄 = 한 사람의 한 항목) → 한 사람 한 줄로 펼쳐 읽는다
            pg, lnotes = LG.pivot(g, *lg)
            if pg is not None:
                g = pg
                notes += lnotes
            else:
                res.skipped.extend(f"'{g.sheet}': {n}" for n in lnotes)
        n0 = len(res.records)
        try:
            payroll = leave_table.payroll_grid(g)
            if payroll.separate_table:
                res.skipped.append(payroll.separate_table)
            if payroll.print_layout == "stacked":
                from .patterns import _recover_one
                partial = FileResult(fname, res.kind)
                if _recover_one(payroll, partial):
                    res.records.extend(partial.records)
                    res.tables.extend(partial.tables)
                    res.skipped.extend(partial.skipped)
                else:
                    res.skipped.append(f"'{g.sheet}' 다단 급여표의 모든 직원과 합계를 대조할 수 없어요.")
            else:
                _extract_grid(payroll, res, default_year, file_texts)
            for rec in res.records[n0:]:
                rec.notes.extend(notes)
        except Exception as e:
            res.errors.append(f"시트 '{g.sheet}' 처리 실패: {type(e).__name__}: {e}")
    bilingual.match_summary(grids, res.records)
    _fill_workplace(res)
    if join_attendance:
        attendance.join(res)
    for g in grids:
        try:
            _join_id_tables(g, res)
        except Exception as e:
            res.errors.append(f"시트 '{g.sheet}' 사번 표 잇기 실패: {type(e).__name__}: {e}")
    try:
        closing.join(grids, res)
    except Exception as e:
        res.errors.append(f"공제 원장·전표 잇기 실패: {type(e).__name__}: {e}")
    _flag_differ(grids, res)
    return res


def _flag_differ(grids, res: FileResult):
    """스캔을 여러 번 읽어 갈렸거나 글자 폭과 안 맞는 금액 칸을 그 직원의 질문으로 남긴다."""
    doubt = {}
    for g in grids:
        page = next((c.ref.page for c in g.cells.values()), None)
        for text in g.ocr_differ:
            r, c = map(int, re.match(r"(\d+)행 (\d+)열", text).groups())
            doubt[page, r, c] = text
    if not doubt:
        return
    for rec in res.records:
        amounts = [rec.gross, rec.deduction_total, rec.net, *(i.amount for i in rec.items)]
        hits = dict.fromkeys(doubt.get((a.source.page, a.source.row, a.source.col)) for a in amounts if a and a.source)
        hits.pop(None, None)
        if hits:
            rec.questions.append("스캔 숫자가 읽을 때마다 다름 — 원본과 먼저 대조: " + " · ".join(list(hits)[:6]))


def _join_id_tables(g, res: FileResult):
    """성명 없이 사번만 있는 '공제·차인지급표'를 앞 표의 직원에게 사번으로 잇는다 (팀원 시험 2차 03 모양).

    - 사번이 이 파일 직원 한 명과만 맞을 때 잇는다 (이름으로는 잇지 않음). 이미 공제·실지급을 읽은 직원은 건드리지 않는다.
    - 금액은 그 표의 원본 칸 그대로 (출처 = 그 칸). 표 끝 합계 줄이 있으면 열마다 이은 줄의 합과 맞춰 본다 —
      다르면 이은 직원 모두 보류. 공제표에 없는 직원은 실지급을 못 읽은 채로 남아 검증에서 보류된다."""
    if g.transposed:
        return
    by_id = {}
    for rec in res.records:
        if rec.file == g.file and rec.employee.emp_no:
            by_id.setdefault(rec.employee.emp_no.strip(), []).append(rec)
    if not by_id:
        return
    for h in range(1, g.nrows + 1):
        lk = _row_lookups(g, h)
        if any(std == "성명" for _, std in lk.values()) or not any(std == "사번" for _, std in lk.values()):
            continue
        cols, start, _, _ = _columns(g, h)
        money = {c: d for c, d in cols.items() if d[0] in (H.DED, H.DEDTOT, H.NET)}
        if len(money) < 2:
            continue
        idc = next(c for c, d in cols.items() if d[1] == "사번")
        joined, total_row, missing = [], None, []
        for r in range(start, g.nrows + 1):
            v = g.get(r, idc)
            if v is None or not str(v).strip():
                if g.row_values(r):
                    continue
                break
            if _is_total(v):
                total_row = r
                break
            hits = by_id.get(str(v).strip(), [])
            if len(hits) != 1:
                missing.append(f"{r}행 사번 {v}")
                continue
            rec = hits[0]
            if rec.deduction_total is not None or rec.net is not None or any(i.kind == ItemKind.DEDUCTION for i in rec.items):
                continue
            unit = 1000 if rec.gross is not None and rec.gross.unit == "천원" else 1
            for c, (role, std, raw) in money.items():
                a = _money(g.cell(r, c), unit)
                if a is None:
                    continue
                if role == H.DED:
                    rec.items.append(LineItem(ItemKind.DEDUCTION, raw, std, a))
                elif role == H.DEDTOT:
                    rec.deduction_total = a
                else:
                    rec.net = a
            rec.notes.append(f"공제·실지급은 같은 파일의 사번 표({g.sheet} {h}행)에서 사번 {v}로 이어 붙임 (이름으로 잇지 않음)")
            joined.append((r, rec))
        if not joined:
            continue
        rows = {r for r, _ in joined}
        res.skipped[:] = [x for x in res.skipped if not any(f"{r}행" in x and x.startswith(f"'{g.sheet}' {r}행") for r in rows)]
        if missing:
            for _, rec in joined:
                rec.questions.append(f"사번 표({h}행~)에서 직원과 잇지 못한 줄이 있음: {', '.join(missing[:4])}")
        if total_row is not None:
            bad = []
            for c, (role, std, raw) in money.items():
                want = parse_amount(g.get(total_row, c)).value
                got = [parse_amount(g.get(r, c)).value for r, _ in joined]
                if want is None or any(x is None for x in got):
                    continue
                if sum(got, Decimal(0)) != want:
                    bad.append(f"{raw} 합 {sum(got, Decimal(0)):,.0f} ≠ 합계 줄 {want:,.0f}")
            for _, rec in joined:
                if bad:
                    rec.questions.append(f"사번 표 합계 줄과 안 맞음 ({total_row}행): " + "; ".join(bad[:3]))
                else:
                    rec.notes.append(f"사번 표 {len(joined)}줄의 열 합이 합계 줄({total_row}행)과 맞음")


def _fill_workplace(res: FileResult):
    """사업장명이 없는 시트(예: 일용직 시트)는 같은 파일의 다른 시트 사업장명을 쓴다 — 하나뿐일 때만."""
    known = {r.workplace for r in res.records if r.workplace_source}
    if len(known) != 1:
        return
    wp = known.pop()
    src = next(r.workplace_source for r in res.records if r.workplace == wp)
    for r in res.records:
        if not r.workplace_source:
            r.workplace, r.workplace_source = wp, f"같은 파일 다른 시트 ({src})"
            r.notes.append(f"사업장명은 같은 파일의 다른 시트에서 가져옴: {wp}")


def _extract_grid(g: Grid, res: FileResult, year, file_texts):
    if g.nrows == 0:
        return
    if _looks_card(g):
        from .slips import read_series
        if read_series(g, res, year):
            return
        _parse_card(g, res, year)
        return
    orig = g
    hdr_rows = _header_rows(g)
    if not hdr_rows and _looks_transposed(g):
        g = g.transpose()
        hdr_rows = _header_rows(g, allow_item_name=True)
    if not hdr_rows:
        aux = attendance.read(g)
        if aux:
            res.aux.append(aux)
            res.skipped.append(f"'{g.sheet}': 근태 보조 시트 · 직원과 귀속월 대조 대상 {len(aux['rows'])}행")
        else:
            res.skipped.append(f"'{g.sheet}': 직원 표 헤더(성명·금액 열)를 못 찾음 — 목록/보조 시트로 보고 건너뜀")
        return
    # 표 바깥 글자 (전치형은 뒤집기 전 격자 기준)
    if g.transposed:
        lc = _label_col(orig)
        first = next(r for r in range(1, orig.nrows + 1) if H.lookup(orig.get(r, lc)))
    else:
        first = hdr_rows[0]
    top = [(f"제목({_title_row(orig, r)})", title_fields([v for _, v in orig.row_values(r)]) or _row_text(orig, r))
           for r in range(1, first) if orig.row_values(r)]
    foot = []
    for r in range(1, orig.nrows + 1):
        t = _row_text(orig, r)
        if t.startswith("※"):
            foot.append((f"각주({orig.sheet} {r}행)", t))
    # 페이지 넘김처럼 같은 헤더가 표 중간에 다시 나오면 (바로 위에 블록 제목이 없을 때) 새 표가 아니라 이어지는 표.
    # 블록 제목이 있으면('[시급제]', '10월 소급분') 따로 표로 둔다 — 제목이 귀속월 등 맥락일 수 있다.
    # 헤더 바로 밑 줄이 같은 열을 다른 말로 부르는 헤더(한영 2줄 헤더 'Base pay' 등)면 별도 표가 아니라 같은 헤더의 둘째 줄 (20회차).
    # 전엔 둘째 줄을 새 표로 봐서, 표 중간에 반복된 첫 줄 헤더를 이어지는 표로 알아보지 못하고 표가 쪼개졌다
    # → 합계 행이 없는 위쪽 조각 직원들이 합계 검산 없이 확정됐다.
    repeats = set()
    if not g.transposed:
        # 다음 쪽의 제목 순서가 같아도 열이 이동하면 기존 항목 위치를 재사용할 수 없다.
        sig = lambda r: tuple((c, H.norm(v) if isinstance(v, str) else v) for c, v in g.row_values(r))
        kept = []
        for h in hdr_rows:
            if kept and h == kept[-1] + 1 and (_same_header_meaning(g, kept[-1], h)
                                               or bilingual.header(g, kept[-1])[0]
                                               or _alt_header(g, kept[-1], h)):
                repeats.add(h)
            elif kept and any(sig(h) == sig(k) for k in kept) and not _block_title(g, h, kept[-1]):
                repeats.add(h)
            else:
                kept.append(h)
        hdr_rows = kept
    first_block = []
    for i, h in enumerate(hdr_rows):
        end = (hdr_rows[i + 1] - 1) if i + 1 < len(hdr_rows) else g.nrows
        block = [] if g.transposed else _block_title(g, h, hdr_rows[i - 1] if i else 0)
        scoped_top = top
        if i == 0:
            first_block = block
        elif block and first_block:
            # 한 시트에 월별 표가 여럿이면 첫 표 바로 위의 월·지급일은 그 표에서만 쓴다.
            # 별도 행에 있는 공통 사업장명이나 단위는 다음 표에도 필요하다.
            old, now = find_period(first_block, year)[0], find_period(block, year)[0]
            if old and now and old != now:
                dated = {t for loc, t in first_block if find_period([(loc, t)], year)[0] or find_pay_date([(loc, t)], year)[0]}
                scoped_top = [(loc, t) for loc, t in top if t not in dated]
        _parse_table(g, h, end, block, scoped_top, foot, res, year, skip=frozenset(x for x in repeats if h < x <= end),
                     leading=g.transposed and len(hdr_rows) == 1 and h > 1)


# ───────────────────────── 표 찾기

def _alt_header(g, a, b) -> bool:
    """b줄이 a줄과 같은 자리에 사번·성명 같은 식별 열을 되풀이하고 나머지는 다른 금액 열인 머리글 — 지급 줄/공제 줄 머리글 (2행1인)."""
    la, lb = _row_lookups(g, a), _row_lookups(g, b)
    ids = [c for c, (role, std) in lb.items() if std == "성명"]
    return bool(ids) and all(H.norm(g.get(a, c)) == H.norm(g.get(b, c)) for c in ids) and \
        sum(1 for c in lb if H.norm(g.get(a, c)) != H.norm(g.get(b, c))) >= 2


def _same_header_meaning(g, a, b) -> bool:
    """두 헤더 줄이 같은 열마다 같은 표준 항목을 가리키는가 (번역·다른 표기 줄). 5열 이상 겹치고 90% 이상 일치할 때만."""
    la = {c: d[1] for c, d in _row_lookups(g, a).items()}
    lb = {c: d[1] for c, d in _row_lookups(g, b).items()}
    both = set(la) & set(lb)
    return len(both) >= 5 and sum(la[c] == lb[c] for c in both) >= 0.9 * len(both)


def _row_lookups(g, r):
    out = {}
    for c, v in g.row_values(r):
        if isinstance(v, str):
            hit = H.lookup(v)
            if not hit and g.kind in ("xlsx", "xls", "xlsm", "csv"):
                hit = dated_money(v)
            if hit:
                out[c] = hit
    return out


def _header_rows(g, allow_item_name=False):
    rows = []
    for r in range(1, g.nrows + 1):
        lk = _row_lookups(g, r)
        has_name = any(std == "성명" for _, std in lk.values())
        if not has_name and allow_item_name:
            has_name = any(isinstance(v, str) and H.norm(v) in ("항목", "구분") for _, v in g.row_values(r))
        money = sum(1 for role, _ in lk.values() if role in (H.PAY, H.DED, H.GROSS, H.NET, H.DEDTOT))
        groups = sum(1 for _, v in g.row_values(r) if isinstance(v, str) and H.group_role(v))
        if not has_name and money >= 2 and not g.transposed:
            has_name = _name_col_by_content(g, r) is not None
        if has_name and (money >= 2 or (groups >= 2 and len(lk) >= 3)):
            rows.append(r)
    return rows


def _name_col_by_content(g, h):
    """성명 헤더를 못 알아볼 때, 아래 직원 행의 **내용**으로 이름 열을 찾는다 (2026-11-30).

    후보: 헤더 칸이 사전·낱말 규칙에 없는 열. 금액이 있는 행(직원 행)에서
    - 값의 80% 이상이 사람 이름 형식이고 (_is_name)
    - 서로 다른 값이 2개 이상 (부서·구분처럼 몇 가지 값이 반복되는 열을 거른다)
    인 열이 **딱 하나**일 때만 그 열을 성명으로 본다. 둘 이상이면 고르지 않는다.
    """
    data = [r for r in range(h + 1, min(g.nrows, h + 80) + 1) if _row_has_money(g, r)]
    if len(data) < 2:
        return None
    cands = []
    for c, v in g.row_values(h):
        if not isinstance(v, str) or H.lookup(v):
            continue
        vals = [g.get(r, c) for r in data]
        vals = [x.strip() for x in vals if isinstance(x, str) and x.strip()]
        names = [x for x in vals if _is_name(x)]
        if len(names) >= 2 and len(names) >= 0.8 * len(data) and len(set(names)) >= max(2, len(names) // 4 + 1):
            cands.append(c)
    return cands[0] if len(cands) == 1 else None


def _label_col(g):
    """전치형(직원이 열)의 항목 이름 열. A열이 아닐 수도 있다 (앞에 빈 열·번호 열) → 금액 항목 이름이
    가장 많은 열을 고른다. 4개 미만이면 전치형이 아님."""
    def hits(c):
        return sum(1 for r in range(1, g.nrows + 1)
                   if isinstance(g.get(r, c), str) and H.lookup(g.get(r, c))
                   and H.lookup(g.get(r, c))[0] in (H.PAY, H.DED, H.GROSS, H.NET, H.DEDTOT))
    best = max(range(1, g.ncols + 1), key=hits, default=None)
    return best if best is not None and hits(best) >= 4 else None


def _looks_transposed(g):
    return _label_col(g) is not None


def _looks_card(g):
    norms = {H.norm(v) for r in range(1, min(g.nrows, 30) + 1) for _, v in g.row_values(r) if isinstance(v, str)}
    return "지급항목" in norms and "공제항목" in norms


def _title_row(g, row):
    """두 번째 구역의 첫 줄도 실제 PDF 쪽·행이나 문서 문단 번호로 안내한다."""
    if g.section_title and (cell := g.cell(row, 1)):
        if cell.ref.page and cell.ref.row:
            return f"{cell.ref.page}쪽 {cell.ref.row}행"
        if (cell.ref.cell or "").startswith("문단 "):
            return cell.ref.cell
    return f"{g.sheet} {row}행"


def _block_title(g, h, prev_h):
    """헤더 바로 위의 제목 및 이름·값 쌍 (예: '[2] 시간강사 강사료', '11월분 (2026. 12. 10 지급)').
    빈 줄을 만나면 멈춘다 (빈 줄 위는 시트 제목)."""
    out = []
    r = h - 1
    while r > prev_h:
        vals = g.row_values(r)
        if not vals:
            break
        if title := title_fields([v for _, v in vals]):
            out.insert(0, (f"블록 제목({_title_row(g, r)})", title))
            r -= 1
            continue
        if len(vals) == 1 and isinstance(vals[0][1], str) and not _is_total(vals[0][1]):
            if _PAGE_NO_RE.fullmatch(vals[0][1].strip()):   # '- 2 -', '2/3', 'p.2' 같은 쪽 번호는 제목이 아님
                r -= 1
                continue
            out.insert(0, (f"블록 제목({_title_row(g, r)})", vals[0][1].strip()))
            r -= 1
            continue
        break
    return out


_PAGE_NO_RE = re.compile(r"[-–—\s]*\d{1,3}[-–—\s]*|\d{1,3}\s*/\s*\d{1,3}|(?:p\.?|page)\s*\d{1,3}|\d{1,3}\s*쪽", re.I)


def _columns(g, h):
    """열 정의와 배치를 정한다. 반환: (cols, data_start, layout, cont_cols)"""
    lk_h = _row_lookups(g, h)
    lk_n = _row_lookups(g, h + 1) if h + 1 <= g.nrows else {}
    groups_in_h = sum(1 for _, v in g.row_values(h) if isinstance(v, str) and H.group_role(v))
    has_name_next = any(std == "성명" for _, std in lk_n.values())

    def group_map(row):
        gm, cur = {}, None
        for c in range(1, g.ncols + 1):
            v = g.get(row, c)
            if isinstance(v, str) and v.strip():
                cur = H.group_role(v)  # 그룹 라벨이 아니면 None으로 끊김
            gm[c] = cur
        return gm

    cols, cont = {}, {}
    if groups_in_h >= 2 and len(lk_n) >= 3:
        layout, start = "2단헤더", h + 2
        gm = group_map(h)
        for c in range(1, g.ncols + 1):
            raw = g.get(h + 1, c)
            if raw is None:
                raw = g.get(h, c)
                if isinstance(raw, str) and H.group_role(raw):
                    continue
            if raw is None:
                continue
            cols[c] = _coldef(raw, gm.get(c), lk_n.get(c))
    else:
        gm = group_map(h - 1) if h > 1 and not g.transposed else {}
        for c, v in g.row_values(h):
            cols[c] = _coldef(v, gm.get(c), lk_h.get(c))
        if h > 1 and not g.transposed:
            # 위아래로 병합된 헤더 칸 (2단 헤더에서 '실수령액'처럼 두 줄을 차지): 엑셀은 값을 위 줄에만 둔다.
            # 이 줄이 비고 위 줄 글자가 아는 헤더 이름(묶음 이름 아님)일 때만 쓴다 — 제목 줄은 헤더 이름이 아니라 걸리지 않음.
            for c, v in g.row_values(h - 1):
                if (c not in cols and g.get(h, c) is None and isinstance(v, str) and H.lookup(v)
                        and not H.group_role(v) and not title_fields([x for _, x in g.row_values(h - 1)])):
                    cols[c] = _coldef(v, None)
        # 아랫줄도 머리글인데 사번·이름 같은 식별 열을 같은 자리에 되풀이하는 경우 (지급 줄 머리글 / 공제 줄 머리글) — 팀원 시험 2차 07
        repeat_ids = has_name_next and all(
            H.norm(g.get(h, c)) == H.norm(g.get(h + 1, c))
            for c, (_, std) in lk_n.items() if std == "성명") and len(lk_n) >= 4
        if len(lk_n) >= 2 and (not has_name_next or repeat_ids) and not _row_has_money(g, h + 1):
            layout, start = "2행1인", h + 2
            # 되풀이 머리글 줄의 아는 금액 열이 모두 공제(또는 모두 지급)면 그 줄의 모르는 열도 같은 묶음으로 본다
            kinds = {role for c, (role, _) in lk_n.items() if role in (H.PAY, H.DED)}
            cgroup = next(iter(kinds)) if repeat_ids and len(kinds) == 1 else None
            if repeat_ids:
                cont = _MoneyCont()
            for c, v in g.row_values(h + 1):
                if repeat_ids and H.norm(v) == H.norm(g.get(h, c)):
                    continue                          # 되풀이한 식별 열은 첫 줄 것을 쓴다
                cont[c] = _coldef(v, cgroup)
        else:
            layout, start = "가로표", h + 1
    label_row = h if layout == "2단헤더" else h - 1
    if label_row >= 1 and not g.transposed:
        for c in list(cols):
            above = g.get(label_row, c)
            if isinstance(above, str) and H.norm(above) in H.PREV_MONTH_LABELS:
                cols[c] = (H.INFO, None, f"{above} {cols[c][2]}")     # 지난달 값: 표시만, 이번 달 계산·검산에 안 씀
    if g.transposed:
        layout = "전치형"
        for c, d in cols.items():
            if d[1] is None and H.norm(d[2]) in ("항목", "구분"):
                cols[c] = (H.ID, "성명", d[2])
    elif g.kind == "pdf":
        layout = "PDF " + layout
    _drop_rule_duplicates(cols)
    return cols, start, layout, cont


def _drop_rule_duplicates(cols):
    """낱말 규칙으로 맞춘 열이 다른 열과 같은 표준명이 되면 낱말 쪽을 버린다 (어느 쪽이 맞는지 모름 → 산술 추론으로)."""
    seen = Counter(d[1] for d in cols.values() if d[1])
    for c, d in list(cols.items()):
        if d[1] and seen[d[1]] > 1 and H.how(d[2]) == "낱말":
            cols[c] = (None, None, d[2])


def _row_has_money(g, r):
    return sum(1 for _, v in g.row_values(r) if parse_amount(v).value is not None and parse_amount(v).value > 1000) >= 2


def _coldef(raw, group, hit=None):
    if group in (H.PAY, H.DED) and H.norm(raw) in H.GROUP_TOTAL_WORDS:      # 지급 묶음의 '합계' = 지급총액, 공제 묶음 = 공제총액
        return (H.GROSS, "지급총액", str(raw)) if group == H.PAY else (H.DEDTOT, "공제총액", str(raw))
    hit = hit or H.lookup(raw)
    if group == H.PAY and (not hit or hit[0] == H.ATT):
        # 지급 묶음 아래 짧은 이름: '연장'(→ 연장시간으로 읽히던 것)·'기본'은 금액 열이다 — '수당'·'급'을 붙여 사전에 있으면 그 항목
        for suf in ("수당", "급"):
            h2 = H.lookup(str(raw).strip() + suf)
            if h2 and h2[0] == H.PAY:
                return (H.PAY, h2[1], str(raw))
        if hit:                                   # 지급 묶음 안의 근태 이름인데 수당 이름이 없으면 묶음을 믿고 지급 항목(이름 미정)
            return (H.PAY, None, str(raw))
    if hit:
        role, std = hit
        if group == H.DED and role == H.PAY:  # 그룹이 공제인데 지급 이름이면 그룹을 믿는다
            role = H.DED
        return (role, std, str(raw))
    if group in (H.PAY, H.DED, H.ATT):
        return (group, None, str(raw))
    return (None, None, str(raw))


# ───────────────────────── 표 → 레코드

_PERIOD_HEADS = {"귀속연월", "귀속월", "귀속년월", "귀속", "귀속기간"}
_PAYDATE_HEADS = {"지급일", "지급일자", "급여지급일"}


def _row_period_cols(g, h, start, end, name_col, year):
    """표 안의 귀속연월·지급일 열 → 모든 직원 행이 같은 값일 때만 ((YYYY-MM, 근거), (날짜, 근거)). 하나라도 다르거나 비면 None."""
    if g.transposed:
        return None, None
    found = {}
    for c, v in g.row_values(h):
        n = H.norm(v) if isinstance(v, str) else ""
        if n in _PERIOD_HEADS:
            found["p"] = c
        elif n in _PAYDATE_HEADS:
            found["d"] = c
    rows = [r for r in range(start, end + 1) if _is_name(g.get(r, name_col))]
    out = [None, None]
    for i, k in enumerate(("p", "d")):
        if k not in found or not rows:
            continue
        vals = {str(g.get(r, found[k]) or "").strip() for r in rows}
        if len(vals) != 1 or not next(iter(vals)):
            continue
        v = next(iter(vals))
        ref = g.cell(rows[0], found[k]).ref.label()
        if k == "p":
            m = re.fullmatch(r"(20\d{2})\s*[-./년]\s*(\d{1,2})\s*월?", v)
            if m and 1 <= int(m.group(2)) <= 12:
                out[0] = (f"{m.group(1)}-{int(m.group(2)):02d}", f"표 안 '{g.get(h, found[k])}' 열 ({ref} 등 {len(rows)}행 모두 '{v}')")
        else:
            d, assumed, _ = parse_date(v, year)
            if d and not assumed:
                out[1] = (d, f"표 안 '{g.get(h, found[k])}' 열 ({ref} 등 {len(rows)}행 모두 '{v}')")
    return out[0], out[1]


def _comparison_column(name):
    return isinstance(name, str) and re.fullmatch(
        r"(?:직?전월|전년|지난달|평균|증감|비교)(?:분|계|분계|합계|대비|금액)?", H.norm(name)) is not None


def _parse_table(g, h, end, block, top, foot, res: FileResult, year, skip=frozenset(), *, leading=False):
    cols, start, layout, cont = _columns(g, h)
    pairs, warning = bilingual.header(g, h) if h + 1 in skip else ({}, None)
    if pairs and not warning:
        for c, (role, std) in pairs.items():
            cols[c] = (role, std, str(g.get(h, c)))
    refs = reference_amounts(g, h + 1 if layout == "2단헤더" else h)
    for c in refs:
        if c in cols:
            cols[c] = (H.INFO, "비교용 금액", cols[c][2])
    if refs:
        res.skipped.append(f"'{g.sheet}' {h}행 머리글 · 전월·누계 등 비교용 금액 {len(refs)}열을 당월 급여에서 제외")
    name_col = next((c for c, d in cols.items() if d[1] == "성명"), None)
    names = [c for c, d in cols.items() if d[1] == "성명" or H.lookup(d[2]) == (H.ID, "성명")]
    if name_col is None and names:
        name_col = names[0]
    name_by_content = None
    if name_col is None and not g.transposed:
        name_col = _name_col_by_content(g, h)
        if name_col is not None:
            raw = cols.get(name_col, (None, None, str(g.get(h, name_col))))[2]
            cols = dict(cols); cols[name_col] = (H.ID, "성명", raw)
            name_by_content = f"성명 열 추론: '{raw}' 열 — 직원 행 값이 사람 이름 형식이고 이런 열이 하나뿐"
    if name_col is None:
        res.skipped.append(f"'{g.sheet}' {h}행 표: 성명 열 없음")
        return
    rule_notes = [f"헤더 낱말 규칙: '{d[2]}' → {d[1]}" for c, d in sorted(cols.items())
                  if d[1] and c != name_col and H.how(d[2]) == "낱말"]
    if name_col is not None and H.how(cols[name_col][2]) == "낱말":
        rule_notes.insert(0, f"헤더 낱말 규칙: '{cols[name_col][2]}' → 성명")
    if name_by_content:
        rule_notes.insert(0, name_by_content)
    if pairs and not warning:
        rule_notes.append(f"한영 열 제목 {h}~{h + 1}행 대조 · 같은 항목 {len(pairs)}열")
    sheet_label = [(f"시트명", g.sheet)] if g.kind == "xlsx" else []
    texts = block + sheet_label + top + foot + [("파일명", g.file)]
    raw_names = [d[2] for d in cols.values()]
    income = _income_type(" ".join(t for _, t in (block or top)), g.sheet, raw_names)
    ctx_all = " ".join([g.sheet or ""] + [t for _, t in block + top])
    if "연말정산" in ctx_all and not any(d[0] in (H.PAY, H.GROSS, H.NET) for d in cols.values()):
        # 연말정산 내역표 (기납부·결정·차감 세액만): 급여의 근거 자료이지 급여가 아니다 — 직원별 급여 레코드로 읽지 않음
        res.skipped.append(f"'{g.sheet}' {h}행 표: 연말정산 근거 표 (지급·실지급 열 없음) — 급여로 읽지 않음, 급여 시트의 정산 공제로 반영")
        return
    period, period_src, period_assumed = find_period(texts, year)
    pay_date, pay_src = find_pay_date(block + top + foot, year)
    col_p, col_d = _row_period_cols(g, h, start, end, name_col, year)
    if col_p and (period is None or period_assumed):          # 표 안 '귀속연월' 열이 모든 직원 행에서 같은 값이면 그것이 근거
        period, period_src, period_assumed = col_p[0], col_p[1], False
    if col_d and pay_date is None:
        pay_date, pay_src = col_d
    unit, unit_src = find_unit(texts)
    workplace, wp_src = find_workplace(top + texts, g.file)
    provisional = [t for _, t in foot if re.search(r"임시|확인\s*전|가집계", t)]

    totals = []   # 합계·소계 행 (직원으로 읽지 않고, 아래 _check_totals에서 검산에 쓴다)

    def build(cols):
        """표의 데이터 행 → [(격자 행, 레코드)], 건너뛴 행 메모."""
        out, skipped = [], []
        missing_names = []
        totals.clear()
        section = None
        # 전치형은 원본 열 번호가 이 격자의 행 번호다. 유일한 항목 열 왼쪽에도
        # 직원이 있을 수 있다. 셀을 옮기지 않고 같은 항목에 맞는 열만 본다.
        r = 1 if leading else start
        while r <= end:
            if leading and r == h:
                r = start
                continue
            vals = g.row_values(r)
            if not vals or r in skip:   # skip: 표 중간에 반복된 헤더 줄
                r += 1
                continue
            name_v = g.get(r, name_col)
            reference = g.transposed and _comparison_column(name_v)
            if reference and not any(g.get(r, c) for c, d in cols.items() if d[1] in ("생년월일", "사번")):
                skipped.append(f"'{g.sheet}' {r}열: '{name_v}' 참고 열은 직원으로 읽지 않음")
                r += 1
                continue
            if len(vals) > 1 and (_is_total(name_v) or (
                    name_v is None and any(_is_total(v) for _, v in vals if isinstance(v, str)))):
                totals.append(r)
                r += 1
                continue
            if g.transposed:
                amounts = [parse_amount(g.get(r, c)).value for c, d in cols.items() if d[0] in _MONEY_ROLES]
                if not _is_name(name_v):
                    if sum(v not in (None, 0) for v in amounts) >= 3:
                        missing_names.append(r)
                        skipped.append(f"'{g.sheet}' {r}열: 급여 금액은 있지만 직원 이름을 확인할 수 없음")
                    r += 1
                    continue
                if not any(v is not None for v in amounts) and not any(
                        (r, c) in g.uncached for c, d in cols.items() if d[0] in _MONEY_ROLES):
                    r += 1
                    continue
            if len(vals) == 1 and isinstance(vals[0][1], str):
                t = vals[0][1].strip()
                if not _is_total(t) and not t.startswith("※") and not _row_text(g, r + 1 if r + 1 <= g.nrows else r).startswith("No"):
                    section = t
                r += 1
                continue
            if "2행1인" in layout and out and not _is_name(name_v):
                rec_prev = out[-1][1]
                n_cont = getattr(rec_prev, "_cont_rows", 0) + 1
                rec_prev._cont_rows = n_cont
                if n_cont == 2 and any(parse_amount(v).value not in (None, 0) for _, v in vals):
                    # 2행1인인데 셋째 줄에도 금액 (docs/22 도전 세트 C1: 3행 블록을 2행으로 읽어 공제 줄을 덮어씀 → 틀린 확정).
                    # 어느 열 정의로 읽을지 모르므로 이 직원은 보류한다 (금액은 고치지 않음)
                    rec_prev.questions.append(f"직원 한 명이 2줄보다 긴 블록으로 보임 ({g.sheet} {r}행에도 금액) — "
                                              "셋째 줄 이후 금액이 어느 항목인지 확인 필요")
                _apply_cont(g, r, cont, rec_prev)
                r += 1
                continue
            if not _is_name(name_v):
                nums = sum(1 for c, v in vals if c != name_col and parse_amount(v).value not in (None, 0))
                if isinstance(name_v, str) and name_v.strip() and not _is_total(name_v) and nums:
                    skipped.append(f"'{g.sheet}' {r}행: 성명 칸 '{name_v.strip()[:20]}'이(가) 사람 이름 형식이 아님 "
                                   f"— 직원 행으로 보지 않음 (숫자 {nums}칸)")
                elif _row_has_money(g, r):
                    skipped.append(f"'{g.sheet}' {r}행: 금액은 있으나 성명 칸이 비어 있음")
                r += 1
                continue
            # 2행1인은 금액이 이름 줄 또는 다음 줄 (다음 줄이 다른 사람 이름이면 이 줄만) — 21회차 다른 파일 겹치기에서 찾음
            span = [r] + ([r + 1] if "2행1인" in layout and r + 1 <= g.nrows
                          and not _is_name(g.get(r + 1, name_col)) else [])
            if "전치형" not in layout and not any(
                    parse_amount(g.get(rr, c)).value is not None
                    for rr in span for c, d in cols.items() if d[0] in (H.PAY, H.DED, H.GROSS, H.DEDTOT, H.NET)):
                # 이름처럼 보여도 금액 칸이 하나도 없는 줄 (예: 결재란 '확인 | 대표 | (인)') → 직원 행이 아님.
                # 전치형은 열이 직원이라 제외
                skipped.append(f"'{g.sheet}' {r}행: '{str(name_v).strip()[:20]}' 줄에 금액이 하나도 없음 — 직원 행으로 보지 않음")
                r += 1
                continue
            rec = _build_record(g, r, cols, name_col, layout, income, unit, unit_src, section,
                                workplace, wp_src, period, period_src, period_assumed, pay_date, pay_src, year)
            if reference:
                rec.questions.append(f"성명 칸의 '{name_v}'이 직원 이름인지 비교용 표시인지 확인 필요")
            if r < h and (not (rec.employee.birth or rec.employee.emp_no)
                          or not all(a and a.value is not None for a in (rec.gross, rec.deduction_total, rec.net))):
                rec.questions.append("항목 열 왼쪽의 자료 — 직원 식별 정보와 세 합계를 원본에서 확인 필요")
            if len(names) > 1 and len({str(g.get(r, c)).strip() for c in names if g.get(r, c)}) > 1:
                rec.questions.append("직원 성명 후보가 여러 열에 서로 다르게 적혀 있음 — 급여 대상자 열을 확인하고 원본 수정 필요")
            if provisional:
                rec.questions.append(f"원본 각주가 임시값이라고 밝힘: '{provisional[0][:40]}'")
            out.append((r, rec))
            r += 1
        if missing_names:
            positions = ", ".join(f"{c}열" for c in missing_names[:5])
            for _, rec in out:
                rec.questions.append(f"성명을 확인할 수 없는 급여 금액이 있음 ({g.sheet} {positions}) — 빠진 직원이 있는지 원본 대조 필요")
        return out, skipped

    built, skipped = build(cols)
    # 사전에 없는 금액 열 → ① 원본 수식(=SUM(..), =지급계-공제계)이 말해 주는 역할 ② 모든 행의 산술 관계로
    # 역할을 추론해 다시 읽는다 (금액은 그대로 원본 셀)
    by_formula = {} if g.transposed else formula_roles(g, cols, [r for r, _ in built], name_col)
    if by_formula:
        cols = dict(cols)
        for c, (role, std, raw, why) in by_formula.items():
            cols[c] = (role, std, raw)
    inferred = infer_columns(g, cols, [r for r, _ in built], name_col, unit)
    inferred = {**by_formula, **inferred}
    if inferred:
        cols = dict(cols)
        for c, (role, std, raw, why) in inferred.items():
            cols[c] = (role, std, raw)
        built, skipped = build(cols)
        for r, rec in built:
            _mark_inferred(g, r, rec, inferred, unit)
    # 표에 생년월일·사번 열이 있고 다른 직원은 채웠는데 이 행만 비어 있음 → 실제 직원인지 확인 (가짜·테스트 줄 방지).
    # 열이 통째로 비어 있으면 '이 행만'이 아니므로 묻지 않는다 (성명으로 식별, 동명이인이면 judge가 보류).
    id_cols = {d[1] for d in cols.values()} & {"생년월일", "사번"}
    from_col = lambda rec: rec.employee.birth if "생년월일" in id_cols else None
    from_no = lambda rec: rec.employee.emp_no if "사번" in id_cols else None
    # 성명 칸에서 뗀 사번(18회차)은 '표의 식별 열'이 아니므로 다른 직원에게 식별 정보를 요구하는 근거로 쓰지 않는다
    if id_cols and any(from_col(rec) or from_no(rec) for _, rec in built):
        for _, rec in built:
            if not rec.employee.birth and not rec.employee.emp_no:
                rec.questions.append("표에 생년월일·사번 열이 있는데 이 행만 비어 있음 — 실제 직원인지, 식별 정보가 빠졌는지 확인")
    # 직원마다 소득 구분이 적힌 표인데 이 줄에만 없음 → 표 전체 구분(사업소득)으로 조용히 빼지 않는다
    if any(getattr(rec, "_income_said", False) for _, rec in built):
        for _, rec in built:
            if not rec._income_said and rec.income_type == IncomeType.BUSINESS:
                rec.income_type = IncomeType.WAGE
                rec.questions.append("다른 직원은 소득 구분이 적혀 있는데 이 직원은 없음 — 근로자인지 확인 필요")
    _negative_deduction_convention(built)
    _check_block_month(block, period, built)
    _check_totals(g, cols, built, totals, layout, unit)
    _check_scale(built, unit, unit_src)
    _check_fraction(built)
    if not g.transposed:
        _formula_evidence(g, cols, built)
    _check_marks(g, cols, built, name_col)
    conflicts = [str(c) for c, d in sorted(cols.items()) if c not in refs and H.conflict(d[2])]
    for _, rec in built:
        rec.notes.extend(rule_notes)
        if conflicts:
            rec.questions.append("원본 열 제목의 구분이 충돌함 (" + ", ".join(conflicts[:6])
                                 + "열) — 세금 종류와 공제 전후를 구분한 원본 필요")
        if warning:
            rec.questions.append(warning)
        if g.kind == "ocr":       # OCR은 숫자를 잘못 읽을 수 있다 → 검산이 맞아도 자동 확정하지 않음
            rec.questions.append("스캔본(OCR)으로 읽은 금액 — 원본 이미지와 대조 확인 필요 (OCR은 숫자를 잘못 읽을 수 있음)")
    res.skipped.extend(skipped)
    recs = [rec for _, rec in built]
    res.records.extend(recs)
    res.tables.append(TableInfo(g.sheet, layout, h, len(recs), period,
                                note=(f"단위 {UNIT_LABELS[unit]}" if unit != 1 else "") + (f" · {income.value}" if income != IncomeType.WAGE else "")
                                + (f" · 열 역할 추론 {len(inferred)}개" if inferred else "")))


# ───────────────────────── 합계 행 검산
#
# 원본 표의 합계·소계 행은 직원으로 읽지 않지만 버리지도 않는다: 금액 열마다 "직원 행의 합 = 합계 행"을 대조한다.
# - 맞으면 근거 메모만 남긴다 (행을 빠뜨리지 않았다는 파일 단위 증거).
# - 다르면 그 구간 직원 전원을 보류한다: 빠진 직원 행(퇴사자·성명 칸 빈 행)이나 잘못 읽은 금액이 있다는 뜻인데
#   어느 행이 틀렸는지는 모르기 때문이다. 금액을 고치지는 않는다.
# 소계 → 총계 구조를 위해, 직전 합계 행 이후 구간의 합 또는 처음부터의 누적 합 중 하나와 맞으면 일치로 본다.
_MONEY_ROLES = (H.PAY, H.DED, H.GROSS, H.DEDTOT, H.NET)


def _check_totals(g, cols, built, totals, layout, unit):
    if not totals or not built or "2행1인" in layout:
        return
    axis, items = ("열", "행") if g.transposed else ("행", "열")
    money = [c for c, d in sorted(cols.items()) if d[0] in _MONEY_ROLES]
    val = lambda r, c: parse_amount(g.get(r, c), unit_multiplier=unit).value
    prev = 0
    for t in sorted(totals):
        seg = [(r, rec) for r, rec in built if prev < r < t]
        cum = [(r, rec) for r, rec in built if r < t]
        prev = t
        if not cum:
            # 합계 행이 표 맨 위(헤더 바로 밑)에 있는 양식 → 아래 직원 전체와 대조 (14회차: 전엔 건너뛰어
            # 합계 오타·빠진 행이 있어도 조용히 확정됐다)
            seg, cum = [], [(r, rec) for r, rec in built if r > t]
            if not cum:
                continue
        if seg and len(seg) < len(cum):
            # 전체 합계가 마지막 부서 합과 우연히 같아도 앞 부서를 빠뜨리지 않는다.
            marks = g.row_texts.get(t) or [v for _, v in g.row_values(t) if isinstance(v, str)]
            if any(re.search(r"총합계|(?:전사|전체|총괄)합계|합계\(전체|^총계(?:$|\()", re.sub(r"\s", "", mark))
                   for mark in marks):
                seg = []
        ok, bad = [], []
        for c in money:
            tv = val(t, c)
            if tv is None:
                continue
            col = lambda rows: sum((val(r, c) or Decimal(0)) for r, _ in rows)
            if not any(val(r, c) is not None for r, _ in cum):
                continue
            if (seg and col(seg) == tv) or col(cum) == tv:
                ok.append(c)
            else:
                bad.append((c, tv, col(seg or cum)))
        target = seg or cum
        # 한 직원의 여러 줄을 펼친 격자에서 줄 번호가 달라져도 실제 합계가 있던 행을 안내한다.
        row_no = t
        if g.row_texts and not g.transposed:
            source_rows = [cell.ref.row for c, _ in g.row_values(t) if (cell := g.cell(t, c)) and cell.ref.row]
            if source_rows:
                row_no = min(source_rows)
        where = f"'{g.sheet}' {row_no}{axis}" if g.sheet else f"{row_no}{axis}"
        if bad:
            what = ", ".join(f"'{cols[c][2]}' 합계 {_w(tv)}원 · 직원 합 {_w(sv)}원" for c, tv, sv in bad[:3])
            more = f" 외 {len(bad) - 3}{items}" if len(bad) > 3 else ""
            for _, rec in target:
                rec.questions.append(f"합계 {axis}({where})과 직원 금액 합이 다름 — {what}{more}. "
                                     f"빠진 직원 {axis}이나 잘못 읽은 금액이 있는지 원본 대조 필요")
        elif ok:
            for _, rec in target:
                rec.notes.append(f"합계 {axis} 대조({where}): 금액 {len(ok)}{items} 모두 직원 합과 일치")


def _negative_deduction_convention(built):
    """ERP 내보내기처럼 표 전체가 공제를 음수로 적는 관례(국민연금 -146,630 … 공제계 -391,530, 실수령 = 지급 + 공제)면
    부호를 바꿔 읽는다 (△ 표기처럼 표기 정리 — 값의 크기는 그대로). 조건:
    ① 공제가 있는 직원 전원이 공제 항목 ≤ 0 · 공제총액 < 0 (한 사람만 음수인 환급 같은 표는 건드리지 않음)
    ② 그중 2명 이상에서 지급총액 + 공제총액 = 실지급액 (관례 확인).
    바꾼 뒤에도 보통 검산(지급 − 공제 = 실지급)을 그대로 거치므로, 관례와 안 맞는 사람은 보류된다."""
    def ded(rec):
        return [i for i in rec.items if i.kind == ItemKind.DEDUCTION and i.amount.value]
    has = [rec for _, rec in built if ded(rec)]
    if len(has) < 2:
        return
    fits = 0
    for rec in has:
        dt_, g_, n_ = rec.deduction_total, rec.gross, rec.net
        if not (dt_ and dt_.value is not None and dt_.value < 0) or any(i.amount.value > 0 for i in ded(rec)):
            return
        if g_ and g_.value is not None and n_ and n_.value is not None and g_.value + dt_.value == n_.value:
            fits += 1
    if fits < 2:
        return
    for rec in has:
        for i in ded(rec):
            i.amount = replace(i.amount, value=-i.amount.value, note=", ".join(x for x in (i.amount.note, "음수 공제 표기 → 부호 바꿈") if x))
        rec.deduction_total = replace(rec.deduction_total, value=-rec.deduction_total.value,
                                      note=", ".join(x for x in (rec.deduction_total.note, "음수 공제 표기 → 부호 바꿈") if x))
        rec.notes.append("원본이 공제를 음수로 적는 표 (지급 + 공제 = 실수령) → 공제 부호를 바꿔 읽음")


def _check_block_month(block, period, built):
    """표 바로 위 블록 제목이 다른 달('10월 소급분')이나 소급·전월분을 말하면 그 표 직원은 보류하고 묻는다.
    귀속월을 추측해 바꾸지 않는다 — 소급분을 어느 달 명세서에 어떻게 적을지는 실무 판단."""
    if not block or not period:
        return
    pm = int(period[5:7])
    for label, text in block:
        # '11월 귀속 / 12월 10일 지급'의 12월은 지급일이지 다른 귀속월이 아니다
        text = re.sub(r"(?:20\d\d\s*년\s*)?\d{1,2}\s*월\s*(?:\d{1,2}\s*일\s*)?지급", "", text) if "귀속" in text else text
        text = re.sub(r"지급\s*일자?\s*[:：]?\s*(?:20\d\d\s*년\s*)?\d{1,2}\s*월", "", text)
        months = {int(m) for m in re.findall(r"(?<!\d)(\d{1,2})\s*월", text) if 1 <= int(m) <= 12}
        other = sorted(months - {pm})
        if other or re.search(r"소급|전월분|지난\s*달", text):
            why = f"다른 달({', '.join(f'{m}월' for m in other)})" if other else "소급·전월분"
            for _, rec in built:
                rec.questions.append(f"표 위 블록 제목 '{text[:30]}'이 {why}을 말함 — 귀속월 {period} 정기 급여로 봐도 되는지 확인 "
                                     "(소급분·전월분이면 명세서 귀속월·항목 표기가 달라짐)")
            return


# 단위·자릿수 상식 검사: 모든 금액이 같은 배율로 틀리면(천원 표기인데 원으로 적힘, OCR 자릿수) 검산은 그대로 맞는다.
# 월 지급총액이 이 선을 넘으면 값은 고치지 않고 보류해 원본과 대조하게 한다.
MONTHLY_GROSS_CEILING = Decimal(100_000_000)


def _check_scale(built, unit, unit_src):
    for _, rec in built:
        a = rec.gross or rec.net
        if a is None or a.value is None or a.value < MONTHLY_GROSS_CEILING:
            continue
        why = (f"제목·각주의 '{UNIT_LABELS[unit]}' 표기({unit_src})로 {unit}배 했는데 원본 금액이 이미 원 단위일 수 있음"
               if unit != 1 else "자릿수를 잘못 적었거나 읽었을 수 있음")
        rec.questions.append(f"월 지급액 {_w(a.value)}원이 1억 원 이상 — {why}. 금액 단위를 원본과 확인")


def _check_fraction(built):
    """원 단위 아래 소수가 있는 금액 (16회차). 유럽식 설정의 CSV는 천 단위를 마침표로 적어 '614.040'이 614.04가 되는데,
    모든 금액이 같은 비율로 줄어 검산은 그대로 맞는다 → 값은 그대로 두고 묻는다. '.00'·부동소수 잡음은 정수라 해당 없음."""
    for _, rec in built:
        amts = [("지급총액", rec.gross), ("공제총액", rec.deduction_total), ("실지급액", rec.net)]
        amts += [(i.name_raw, i.amount) for i in rec.items]
        frac = [(n, a) for n, a in amts if a is not None and a.value is not None and a.value != a.value.to_integral_value()]
        if frac:
            n, a = frac[0]
            rec.questions.append(f"금액에 원 단위 아래 소수가 있음 — '{n}' {a.value} ({a.source.label()}) 외 {len(frac) - 1}칸. "
                                 f"천 단위 구분을 마침표로 적은 파일(예: 2.920.000)일 수 있어 원본과 금액 단위 확인")


def _w(v) -> str:
    return f"{v:,.0f}" if v == v.to_integral_value() else f"{v:,}"


# ───────────────────────── 원본 수식 = 근거 (2026-12-02)
#
# xlsx는 값(캐시값)을 읽고, 수식은 '이 금액이 어디서 왔나'의 근거로만 쓴다. 금액을 수식으로 다시 계산해 만들지 않는다.
# ① 열 역할: 처음 보는 열이 =SUM(지급 항목들)이면 지급총액, =지급총액-공제총액이면 실지급액.
#    지급총액 수식이 더하는 처음 보는 열은 지급 항목 (이름은 몰라 성격 확인 질문은 그대로).
# ② 수식 덮어쓰기: 같은 열의 다른 직원은 수식인데 이 칸만 숫자 → 손으로 고친 금액일 수 있어 보류.
# ③ 근거 메모: 합계 열의 수식을 표준명으로 풀어 검토자 메모에 남긴다.
_REF = r"[A-Z]{1,3}\d+"
_TERM_RE = re.compile(rf"([+-]?)(SUM\((?:{_REF}(?::{_REF})?)(?:,{_REF}(?::{_REF})?)*\)|{_REF})")


def _flat(raw) -> str:
    """헤더 안 줄바꿈·겹친 공백을 한 칸으로 ('지급\n합계' → '지급 합계')."""
    return " ".join(str(raw).split())


def _col_letters(ref):
    m = re.fullmatch(r"([A-Z]{1,3})(\d+)", ref)
    n = 0
    for ch in m.group(1):
        n = n * 26 + ord(ch) - 64
    return n, int(m.group(2))


def parse_row_formula(f, row):
    """같은 행만 더하고 빼는 수식 → (더하는 열 집합, 빼는 열 집합). 다른 모양(곱셈·상수·다른 시트·다른 행)은 None."""
    if not f or not f.startswith("="):
        return None
    body = f[1:].replace("$", "").replace(" ", "").upper()
    terms = _TERM_RE.findall(body)
    if not terms or "".join(sg + t for sg, t in terms).lstrip("+") != body.lstrip("+"):
        return None
    plus, minus = set(), set()
    for sign, t in terms:
        refs = []
        if t.startswith("SUM("):
            for part in t[4:-1].split(","):
                a, _, b = part.partition(":")
                (c1, r1), (c2, r2) = _col_letters(a), _col_letters(b or a)
                if r1 != row or r2 != row:
                    return None
                refs.extend(range(min(c1, c2), max(c1, c2) + 1))
        else:
            c, r = _col_letters(t)
            if r != row:
                return None
            refs.append(c)
        (minus if sign == "-" else plus).update(refs)
    return plus, minus


def _col_formula(g, c, rows):
    """그 열의 직원 행 수식이 모두 같은 모양(같은 열들)이면 (더하는 열, 빼는 열). 수식 행이 없거나 모양이 갈리면 None."""
    shapes = set()
    for r in rows:
        cell = g.cell(r, c)
        if cell is None or not cell.formula:
            continue
        p = parse_row_formula(cell.formula, r)
        if p is None:
            return None
        shapes.add((frozenset(p[0]), frozenset(p[1])))
    return (set(next(iter(shapes))[0]), set(next(iter(shapes))[1])) if len(shapes) == 1 else None


def formula_roles(g, cols, rows, name_col):
    """역할을 모르는 열 → {열: (role, std, raw, 근거)} (원본 수식 근거). 새로 정해진 역할로 다시 시도한다."""
    if not rows or not any(c.formula for c in g.cells.values()):
        return {}
    cols = dict(cols)
    found = {}
    std_of = {H.GROSS: "지급총액", H.DEDTOT: "공제총액", H.NET: "실지급액"}
    label = lambda c: f"'{_flat(cols[c][2])}'"
    progress = True
    while progress:
        progress = False
        has = {d[0] for d in cols.values()}
        for c, d in sorted(cols.items()):
            if c == name_col:
                continue
            f = _col_formula(g, c, rows)
            if d[0] is None and f:
                plus, minus = f
                roles_p = {cols.get(x, (None,))[0] for x in plus}
                roles_m = {cols.get(x, (None,))[0] for x in minus}
                role = None
                if not minus and len(plus) >= 2 and roles_p == {H.PAY} and H.GROSS not in has:
                    role = H.GROSS
                elif not minus and len(plus) >= 2 and roles_p == {H.DED} and H.DEDTOT not in has:
                    role = H.DEDTOT
                elif len(plus) == 1 and len(minus) == 1 and roles_p == {H.GROSS} and roles_m == {H.DEDTOT} and H.NET not in has:
                    role = H.NET
                if role:
                    why = f"원본 수식 {g.cell(next(r for r in rows if g.cell(r, c) and g.cell(r, c).formula), c).formula}: " \
                          + " + ".join(label(x) for x in sorted(plus)) + "".join(f" − {label(x)}" for x in sorted(minus))
                    cols[c] = (role, std_of[role], d[2])
                    found[c] = (role, std_of[role], d[2], f"'{_flat(d[2])}' → {_ROLE_LABEL[role]} ({why})")
                    progress = True
                    break
            if d[0] in (H.GROSS, H.DEDTOT) and f and not f[1]:
                item_role = H.PAY if d[0] == H.GROSS else H.DED
                for x in sorted(f[0]):
                    dx = cols.get(x)
                    if dx is not None and dx[0] is None and x != name_col:
                        cols[x] = (item_role, None, dx[2])
                        found[x] = (item_role, None, dx[2],
                                    f"'{_flat(dx[2])}' → {_ROLE_LABEL[item_role]} (원본 '{_flat(d[2])}' 수식이 이 열을 더함)")
                        progress = True
                if progress:
                    break
    return found


def _formula_evidence(g, cols, built):
    rows = [r for r, _ in built]
    money = [c for c, d in sorted(cols.items()) if d[0] in _MONEY_ROLES]
    notes = []
    for c in money:
        d = cols[c]
        f = _col_formula(g, c, rows)
        if f and d[0] in (H.GROSS, H.DEDTOT, H.NET):
            name = lambda x: _flat(cols.get(x, (None, None, f"{x}열"))[2])
            notes.append(f"원본 수식 근거: '{_flat(d[2])}' = " + " + ".join(name(x) for x in sorted(f[0]))
                         + "".join(f" − {name(x)}" for x in sorted(f[1])))
    for r, rec in built:
        rec.notes.extend(notes)
    # 수식 덮어쓰기: 같은 열 직원 중 수식인 칸이 2개 이상이고 과반인데, 이 칸은 숫자를 직접 입력.
    # - 그 행에 수식 재료(참조 칸)가 비어 있으면 수식이 원래 안 맞는 사람 (예: 월급제의 기본급) → 묻지 않는다.
    # - 합계 열: 검산이 값을 이미 확인하므로 보류하지 않고 '수식대로면 얼마' 설명 메모만 (합계 차이 질문의 이유가 된다).
    # - 항목 열: 검산으로는 안 잡히므로 보류하고 묻는다.
    recs = dict(built)
    for c in money:
        f_rows = [r for r in rows if g.cell(r, c) is not None and g.cell(r, c).formula]
        k_rows = [r for r in rows if g.cell(r, c) is not None and not g.cell(r, c).formula
                  and parse_amount(g.get(r, c)).value is not None]
        if not (len(f_rows) >= 2 and len(f_rows) > len(k_rows)):
            continue
        fr = f_rows[0]
        ftext = g.cell(fr, c).formula
        refs = [ci for ci, ri in (_col_letters(m) for m in re.findall(r"[A-Z]{1,3}\d+", ftext.replace("$", "").upper())) if ri == fr]
        shape = parse_row_formula(ftext, fr)
        lab = _flat(cols[c][2])
        for r in k_rows:
            if any(parse_amount(g.get(r, x)).value is None for x in refs):
                continue
            v = parse_amount(g.get(r, c)).value
            where = f"'{lab}' 칸({g.cell(r, c).ref.cell})은 수식이 아니라 직접 입력"
            if cols[c][0] in (H.GROSS, H.DEDTOT, H.NET):
                if shape:
                    exp = sum((parse_amount(g.get(r, x)).value for x in shape[0]), Decimal(0)) \
                          - sum((parse_amount(g.get(r, x)).value for x in shape[1]), Decimal(0))
                    tail = "같음" if exp == v else f"차이 {_w(v - exp)}원"
                    recs[r].notes.append(f"{where} — 같은 열 수식대로면 {_w(exp)}원, 입력값 {_w(v)}원 ({tail})")
                else:
                    recs[r].notes.append(f"{where} (같은 열 다른 직원 {len(f_rows)}명은 수식)")
            else:
                recs[r].questions.append(
                    f"'{lab}' 칸({g.cell(r, c).ref.cell})만 수식이 아니라 숫자를 직접 입력함 — 같은 열 다른 직원 "
                    f"{len(f_rows)}명은 수식({ftext}). 손으로 고친 금액인지 원본 작성자에게 확인")


# ───────────────────────── 엑셀 표시: 숨김·취소선·색 (2026-12-02)
#
# 사무소는 퇴사자·지난달 행을 지우지 않고 숨기거나 취소선을 긋고, 이번 달 고친 칸을 색으로 칠한다.
# 어느 쪽으로도 조용히 넣거나 빼지 않는다 → 그 직원을 보류하고 묻는다. 값은 그대로 읽는다.
_COLOR_NAME = [((0, 20), "빨간"), ((20, 45), "주황"), ((45, 70), "노란"), ((70, 170), "초록"),
               ((170, 260), "파란"), ((260, 330), "보라"), ((330, 361), "빨간")]


def _color_word(key):
    if key is None:
        return ""
    kind, _, v = key.partition(":")
    if kind != "rgb" or len(v) != 8:
        return "강조색"
    import colorsys
    r, g_, b = (int(v[i:i + 2], 16) / 255 for i in (2, 4, 6))
    h, l, sat = colorsys.rgb_to_hls(r, g_, b)
    if sat < 0.15:
        return "회색"
    hue = h * 360
    return next(n for (a, b2), n in _COLOR_NAME if a <= hue < b2)


def _check_marks(g, cols, built, name_col):
    if g.kind != "xlsx" or not built:
        return
    table_cols = [name_col] + [c for c, d in sorted(cols.items()) if d[0] in _MONEY_ROLES]
    label = lambda c: "성명" if c == name_col else _flat(cols[c][2])
    for r, rec in built:
        if r in g.hidden_rows:
            axis = "열" if g.transposed else "행"
            rec.questions.append(f"원본 엑셀에서 숨긴 {axis} — 이 직원을 이번 달 명세서에 포함할지 확인 (퇴사자·지난달 {axis}을 숨겨 두는 경우가 많음)")
        cells = [(c, g.cell(r, c)) for c in table_cols if g.cell(r, c) is not None]
        struck = [c for c, cell in cells if cell.strike]
        if struck and (name_col in struck or len(struck) * 2 >= len(cells)):
            rec.questions.append("원본에서 취소선을 그은 행 — 이 직원을 빼라는 표시인지 확인")
        elif struck:
            rec.questions.append("원본에서 취소선을 그은 금액 칸: " + ", ".join(f"'{label(c)}'" for c in struck[:3])
                                 + " — 지운 금액인지 확인")
        hid = [c for c, cell in cells if c in g.hidden_cols and c != name_col
               and parse_amount(cell.value).value not in (None, 0)]
        if hid:
            axis = "행" if g.transposed else "열"
            rec.questions.append(f"원본 엑셀에서 숨긴 {axis}의 금액을 읽음: " + ", ".join(f"'{label(c)}'" for c in hid[:3])
                                 + f" — 이번 달 금액에 포함하는 {axis}인지 확인")
    # 색: 같은 열 직원 칸 대부분과 다른 색(기본이 아닌 색)만 '표시'로 본다 (열 전체를 꾸민 색은 표시가 아님)
    if len(built) < 2:
        return
    marks = {}
    for c in table_cols:
        hit = {}
        for attr, what in (("color", "글씨"), ("fill", "칸")):
            vals = {r: getattr(g.cell(r, c), attr) for r, _ in built if g.cell(r, c) is not None}
            cnt = Counter(vals.values())
            for r, v in vals.items():
                if v is not None and cnt[v] * 2 <= len(built):
                    hit.setdefault(r, []).append(f"{_color_word(v)} {what}")
        for r, ws in hit.items():
            marks.setdefault(r, []).append(f"'{label(c)}'({'·'.join(ws)})")
    for r, rec in built:
        if r in marks:
            m = marks[r]
            rec.questions.append("원본에서 색으로 표시된 칸: " + ", ".join(m[:3]) + (f" 외 {len(m) - 3}칸" if len(m) > 3 else "")
                                 + " — 이번 달 고친 금액인지 확인")


# ───────────────────────── 처음 보는 금액 열의 역할 추론 (산술 제약)
#
# 헤더 사전에 없는 열을 문자 유사도로 맞추지 않는다 (GPT 실험: '금액'→'입금액' 오채택).
# 대신 표의 **모든 직원 행**에서 합계 관계가 정확히 맞는 역할이 **하나뿐**일 때만 받아들인다.
# 금액은 여전히 원본 셀에서 읽고, 바뀌는 것은 "이 열이 무엇인가"뿐이다.

_ROLE_LABEL = {H.GROSS: "지급총액", H.DEDTOT: "공제총액", H.NET: "실지급액", H.PAY: "지급 항목", H.DED: "공제 항목"}


def _cell_won(g, r, c, unit):
    a = _money(g.cell(r, c), unit)
    return a.value if a else None


def _column_hypotheses(g, rows, cols, c, unit):
    """열 c가 될 수 있는 역할 목록 [(role, 근거 문장)]. 모든 비교 행에서 정확히 일치해야 한다."""
    by_role = {}
    for cc, (role, _, _) in cols.items():
        by_role.setdefault(role, []).append(cc)

    def total(r, role):
        vals = [_cell_won(g, r, cc, unit) for cc in by_role.get(role, [])]
        return sum((v for v in vals if v is not None), Decimal(0)), any(v is not None for v in vals)

    def one(r, role):
        cs = by_role.get(role, [])
        return _cell_won(g, r, cs[0], unit) if len(cs) == 1 else None

    has = {role: len(by_role.get(role, [])) == 1 for role in (H.GROSS, H.DEDTOT, H.NET)}
    u = {r: (_cell_won(g, r, c, unit) or Decimal(0)) for r in rows}
    nonzero = sum(1 for v in u.values() if v != 0)
    need = min(2, len(rows))  # 합계 열은 우연 일치를 막으려고 2행 이상 근거
    out = []

    def all_rows(f):
        n = 0
        for r in rows:
            exp = f(r)
            if exp is None:
                continue
            if exp != u[r]:
                return 0
            n += 1
        return n

    if not has[H.GROSS] and by_role.get(H.PAY):
        n = all_rows(lambda r: total(r, H.PAY)[0] if total(r, H.PAY)[1] else None)
        if n >= need and nonzero >= need:
            out.append((H.GROSS, f"지급 항목합과 {n}/{len(rows)}행 일치"))
    if not has[H.DEDTOT] and by_role.get(H.DED):
        n = all_rows(lambda r: total(r, H.DED)[0] if total(r, H.DED)[1] else None)
        if n >= need and nonzero >= 1:
            out.append((H.DEDTOT, f"공제 항목합과 {n}/{len(rows)}행 일치"))
    if not has[H.NET]:
        def net_exp(r):
            gv = one(r, H.GROSS) if has[H.GROSS] else (total(r, H.PAY)[0] if total(r, H.PAY)[1] else None)
            tv = one(r, H.DEDTOT) if has[H.DEDTOT] else total(r, H.DED)[0]
            return None if gv is None or tv is None else gv - tv
        n = all_rows(net_exp)
        if n >= need and nonzero >= need:
            out.append((H.NET, f"{'지급총액' if has[H.GROSS] else '지급 항목합'} − "
                               f"{'공제총액' if has[H.DEDTOT] else '공제 항목합'}과 {n}/{len(rows)}행 일치"))
    for item_role, tot_role, word in ((H.PAY, H.GROSS, "지급"), (H.DED, H.DEDTOT, "공제")):
        if not has[tot_role]:
            continue
        # 이 열을 더하기 전엔 안 맞던 행이 더한 뒤 모두 맞아야 한다
        ok, fixed = True, 0
        for r in rows:
            t = one(r, tot_role)
            if t is None:
                continue
            s, _ = total(r, item_role)
            if s + u[r] != t:
                ok = False
                break
            if u[r] != 0:
                fixed += 1
        if ok and fixed >= 1:
            out.append((item_role, f"이 열을 더하면 {word} 항목합 = {word}총액 ({fixed}행에서 차이가 정확히 메워짐)"))
    return out


def infer_columns(g, cols, rows, name_col, unit):
    """역할을 모르는 금액 열 → {열: (role, std, raw, 근거)}. 확정된 역할을 반영해 다시 시도한다 (합계 열 → 항목 순)."""
    if not rows:
        return {}
    cols = dict(cols)

    def numeric_unknown(c, d):
        if d[0] is not None or c == name_col:
            return False
        vals = [g.cell(r, c) for r in rows]
        if any(cell is not None and parse_amount(cell.value).kind == "text" for cell in vals):
            return False  # 글자가 섞인 열(비고 등)은 금액 열로 보지 않는다
        return any((_cell_won(g, r, c, unit) or 0) != 0 for r in rows)

    unknown = [c for c, d in cols.items() if numeric_unknown(c, d)]
    found = {}
    progress = True
    while progress and unknown:
        progress = False
        single = {}
        for c in unknown:
            hyps = _column_hypotheses(g, rows, cols, c, unit)
            if len(hyps) == 1:  # 후보 0개 = 모름, 2개 이상 = 해석 충돌 → 사람에게
                single[c] = hyps[0]
        claims = {}
        for c, (role, _) in single.items():
            claims.setdefault(role, []).append(c)
        for c in unknown:
            if c not in single or len(claims[single[c][0]]) > 1:
                continue  # 같은 역할을 두 열이 동시에 주장하면 (예: 같은 값의 열 둘) 어느 쪽도 고르지 않는다
            role, why = single[c]
            std = {H.GROSS: "지급총액", H.DEDTOT: "공제총액", H.NET: "실지급액"}.get(role)
            raw = cols[c][2]
            cols[c] = (role, std, raw)
            found[c] = (role, std, raw, f"'{raw}' → {_ROLE_LABEL[role]} ({why})")
            unknown.remove(c)
            progress = True
            break
        if not progress and len(unknown) >= 2:
            pair = _pair_hypothesis(g, rows, cols, unknown, unit)
            if pair:
                for c, role, why in pair:
                    std = {H.GROSS: "지급총액", H.DEDTOT: "공제총액", H.NET: "실지급액"}.get(role)
                    raw = cols[c][2]
                    cols[c] = (role, std, raw)
                    found[c] = (role, std, raw, f"'{raw}' → {_ROLE_LABEL[role]} ({why})")
                    unknown.remove(c)
                progress = True
    return found


def _pair_hypothesis(g, rows, cols, unknown, unit):
    """한 열씩으로는 안 풀릴 때 두 열을 함께 시험한다. 모든 행에서 맞는 짝이 **딱 하나**일 때만 채택.
    - 항목 + 그 합계: 지급(공제) 항목합 + a = b   (합계 열이 아직 없을 때)
    - 항목 둘:        지급(공제) 항목합 + a + b = 합계   (합계 열이 있을 때)"""
    by_role = {}
    for cc, (role, _, _) in cols.items():
        by_role.setdefault(role, []).append(cc)

    def val(r, c):
        return _cell_won(g, r, c, unit) or Decimal(0)

    def known_sum(r, role):
        return sum((val(r, c) for c in by_role.get(role, [])), Decimal(0))

    def total(r, role):
        cs = by_role.get(role, [])
        return _cell_won(g, r, cs[0], unit) if len(cs) == 1 else None

    def nonzero(c):
        return sum(1 for r in rows if val(r, c) != 0)

    hits = []
    for item_role, tot_role, word in ((H.PAY, H.GROSS, "지급"), (H.DED, H.DEDTOT, "공제")):
        has_total = len(by_role.get(tot_role, [])) == 1
        for i, a in enumerate(unknown):
            for b in unknown[i + 1:] if has_total else unknown:
                if a == b or nonzero(a) < 1 or nonzero(b) < 1:
                    continue
                if has_total:   # a, b 둘 다 항목
                    ok = all(total(r, tot_role) is None or known_sum(r, item_role) + val(r, a) + val(r, b) == total(r, tot_role)
                             for r in rows)
                    if ok:
                        hits.append([(a, item_role, f"다른 처음 보는 열 '{cols[b][2]}'과 함께 더하면 {word} 항목합 = {word}총액"),
                                     (b, item_role, f"다른 처음 보는 열 '{cols[a][2]}'과 함께 더하면 {word} 항목합 = {word}총액")])
                elif nonzero(b) >= min(2, len(rows)):  # a = 항목, b = 합계
                    if all(known_sum(r, item_role) + val(r, a) == val(r, b) for r in rows):
                        hits.append([(a, item_role, f"이 열을 더한 {word} 항목합 = '{cols[b][2]}' ({len(rows)}/{len(rows)}행)"),
                                     (b, tot_role, f"{word} 항목합 + '{cols[a][2]}'과 {len(rows)}/{len(rows)}행 일치")])
    return hits[0] if len(hits) == 1 else None


def _mark_inferred(g, r, rec, inferred, unit):
    for c, (role, std, raw, why) in inferred.items():
        v = _cell_won(g, r, c, unit)
        if v is None:
            continue
        if role == H.PAY and v != 0:
            # 지급 항목은 이름을 모르면 계산방법이 필요한 수당(연장·주휴 등)인지 판단할 수 없다 → 사람 확인
            rec.questions.append(f"열 역할 추론: {why} — 처음 보는 지급 항목이라 성격 확인 필요 "
                                 "(연장·야간·휴일·주휴처럼 시간에 따라 달라지는 수당이면 계산방법 기재 필요)")
        else:
            rec.notes.append(f"열 역할 추론: {why}")


class _MoneyCont(dict):
    """둘째 줄이 금액 줄이라고 머리글이 직접 밝힌 경우 (지급 줄 머리글 / 공제 줄 머리글이 따로 있음)."""


def _apply_cont(g, r, cont, rec):
    for c, (role, std, raw) in cont.items():
        cell = g.cell(r, c)
        if cell is None:
            continue
        if isinstance(cont, _MoneyCont) and role in (H.PAY, H.DED, H.GROSS, H.DEDTOT, H.NET):
            unit = 1000 if any(x is not None and x.unit == "천원" for x in (rec.gross, rec.net)) else 1
            a = _money(cell, unit)
            if a is None:
                continue
            if role in (H.PAY, H.DED):
                rec.items.append(LineItem(ItemKind.PAY if role == H.PAY else ItemKind.DEDUCTION, raw, std, a))
            else:
                attr = {H.GROSS: "gross", H.DEDTOT: "deduction_total", H.NET: "net"}[role]
                if getattr(rec, attr) is None:
                    setattr(rec, attr, a)
                else:
                    rec.questions.append(f"둘째 줄 '{raw}' {cell.value!r} ({cell.ref.label()})와 첫 줄 값이 둘 다 있음 — 어느 쪽인지 확인")
            continue
        if role in (H.PAY, H.DED, H.GROSS, H.DEDTOT, H.NET):
            # 둘째 줄 열이 금액 항목인데 시간으로 넣으면 공제가 근태로 둔갑한다 (docs/22 C1). 읽지 않고 보류 사유로
            p = parse_amount(cell.value)
            if p.value not in (None, 0):
                rec.questions.append(f"둘째 줄의 금액 항목 '{raw}' {cell.value!r} ({cell.ref.label()})을 읽지 못함 — "
                                     "2줄 블록의 금액 줄인지 확인 필요")
            continue
        a = _hours(cell, std)
        if a and a.value is not None and std:
            rec.attendance[std] = a


def _clean_name(raw):
    """성명 칸 → (성명, 사번 같은 코드, 직책·메모). 급여 표와 근태 보조 시트가 같은 규칙으로 이름을 다듬는다."""
    unwrapped, wrap_tag = _unwrap_name(str(raw).strip())
    no_code, code = _strip_code(unwrapped)
    name, tag = _split_name_tag(no_code)
    return name, code, tag or wrap_tag


def _build_record(g, r, cols, name_col, layout, income, unit, unit_src, section,
                  workplace, wp_src, period, period_src, period_assumed, pay_date, pay_src, year):
    raw_name = str(g.get(r, name_col)).strip()
    name, code, tag = _clean_name(raw_name)
    emp = Employee(name=name)
    rec = PayrollRecord(record_id="", file=g.file, layout=layout, workplace=workplace,
                        workplace_source=wp_src or "", period=period, period_source=period_src,
                        pay_date=pay_date, pay_date_source=pay_src, employee=emp,
                        income_type=income, section=section,
                        row_source=g.cell(r, name_col).ref)
    if tag:
        rec.notes.append(f"성명 칸 '{raw_name}' → 성명 '{name}' ('{tag}'는 직책·메모로 보고 명세서 성명에서 뺌)")
    if code:
        rec.notes.append(f"성명 칸 '{raw_name}' → 성명 '{name}' (앞뒤의 '{code}'는 사번으로 보고 명세서 성명에서 뺌)")
        emp.emp_no = code          # 사번 열이 따로 있으면 아래에서 그 값으로 덮어씀
        rec.name_code = code       # 근태 보조 시트와 맞출 때 쓴다 (사번 열 값과 다를 수 있음)
    if _MASKED_RE.search(emp.name):
        rec.questions.append(f"성명 일부가 가려져 있음('{emp.name}') — 명세서에는 실명이 필요하므로 원본 작성자에게 실명 확인")
    _record_unit(rec, unit, unit_src)
    row_fields = {}
    for c, (role, std, raw) in cols.items():
        if role == H.CTX:
            cell = g.cell(r, c)
            ref = cell.ref if cell else g.empty_ref(r, c)
            rec.context_refs.setdefault(std, []).append(ref)
            row_fields.setdefault(std, []).append((raw, cell, ref.label(), c in g.hidden_cols))
    for std, cells in row_fields.items():
        if std == "귀속기간":
            rec.period, rec.period_source = row_field(std, cells, period, period_src)
        elif std == "지급일":
            rec.pay_date, rec.pay_date_source = row_field(std, cells, pay_date, pay_src)
        elif std == "사업장명":
            rec.workplace, rec.workplace_source = row_field(std, cells, workplace, wp_src)
    if period_assumed and "귀속기간" not in row_fields:
        rec.notes.append(f"귀속연도 가정: {period_src}")
    keys = {}
    secondary = False
    for c, (role, std, raw) in cols.items():
        cell = g.cell(r, c)
        if cell is None or c == name_col:
            continue
        v = cell.value
        if role == H.ID:
            if std in ("생년월일", "사번"):
                value = _norm_birth(v) if std == "생년월일" else str(v).strip()
                if value and value not in ("-", "—", "–"):
                    keys.setdefault(std, []).append((value, cell.ref))
            elif std == "직위":
                emp.position = str(v).strip()
            elif std == "부서":
                emp.dept = str(v).strip()
            elif std == "입사일":
                emp.join_date = _norm_date(v)
            elif std == "퇴사일":
                emp.leave_date = _norm_date(v)
            elif std == "급여형태":
                emp.pay_type = str(v).strip()
            elif std == "메모":
                rec.memo = str(v).strip()
        elif role == H.ATT:
            if std in ("시급", "일당", "시간당강사료"):
                a = _money(cell, unit)
            elif std == "근무일자":
                rec.notes.append(f"근무일자: {v}")
                continue
            else:
                a = _hours(cell, std)
            if a and a.value is not None:
                rec.attendance[std or raw] = a
        elif role in (H.PAY, H.DED):
            a = _money(cell, unit)
            if a is None:
                continue
            if a.value is None:
                kind = parse_amount(v, unit_multiplier=unit).kind
                if kind == "exempt":
                    rec.notes.append(f"'{raw}' 칸에 '{v}' ({cell.ref.label()}) — 금액 없음으로 읽음")
                elif kind in ("text", "invalid"):
                    item = LineItem(ItemKind.PAY if role == H.PAY else ItemKind.DEDUCTION, raw, std, a)
                    _unreadable(rec, raw, cell, f"{item.kind.value}:{raw}", item)
                continue  # '-'·빈칸은 항목 없음 (0으로 만들지 않음)
            rec.items.append(LineItem(ItemKind.PAY if role == H.PAY else ItemKind.DEDUCTION, raw, std, a))
        elif role in (H.GROSS, H.DEDTOT, H.NET):
            _total_amount(rec, role, raw, cell, unit)
        elif role == H.CTX:
            continue
        elif role == H.INFO:
            if std == "비교용 금액":
                continue
            if std in ("참고용 생년월일", "참고용 사번"):
                secondary = True
                continue
            rec.notes.append(f"{raw}: {v}")
        else:
            p = parse_amount(v)
            if p.value is not None and p.value != 0:
                rec.questions.append(f"분류 못 한 열 '{raw}' = {v} ({cell.ref.label()}) — 지급/공제 어느 쪽인지 확인 필요")
    for key, candidates in keys.items():
        values = {value for value, _ in candidates}
        if len(values) > 1:
            refs = [ref for _, ref in candidates]
            rec.identity_conflicts[key] = refs
            locations = ", ".join(ref.label() for ref in refs[:4])
            rec.questions.append(f"직원 식별 정보가 서로 다름 — {key} 원본 {locations}. 작성처에 현재 직원의 정보 확인 필요")
            if key == "사번":
                emp.emp_no = rec.name_code = None
        elif key == "생년월일":
            emp.birth = candidates[0][0]
        else:
            emp.emp_no = candidates[0][0]
    if secondary and not (emp.emp_no or emp.birth or rec.identity_conflicts):
        rec.questions.append("직원 식별 정보가 없고 참고용 열만 있음 — 현재 직원의 생년월일 또는 사번 확인 필요")
    # 수식만 있고 계산 결과가 저장되지 않은 칸 (프로그램이 만든 뒤 엑셀에서 저장한 적 없는 파일) — 빈칸으로 조용히 넘기지 않는다
    for c, (role, std, raw) in cols.items():
        if role in _MONEY_ROLES and (r, c) in g.uncached:
            ref = g.uncached_refs.get((r, c)) or g.empty_ref(r, c)
            rec.formula_refs.setdefault(std or raw, []).append(ref)
    if rec.formula_refs:
        labels = [f"{name} {ref.short()}" for name, refs in rec.formula_refs.items() for ref in refs]
        rec.questions.insert(0, "수식의 계산 결과가 파일에 저장되어 있지 않은 칸: " + ", ".join(labels)
                                + " — 엑셀에서 열어 저장한 뒤 다시 올려 주세요")
    # 헤더가 없는 칸의 숫자 → 빠진 지급·공제 항목일 수 있으니 확정하지 않는다
    for c, v in g.row_values(r):
        if c in cols or c == name_col:
            continue
        p = parse_amount(v)
        if p.value is not None and p.value != 0:
            ref = g.cell(r, c).ref.label()
            rec.questions.append(f"헤더 없는 칸에 숫자 {v!r} ({ref}) — 빠진 지급·공제 항목인지, 메모·계산용 숫자인지 확인")
    texts = [v for c, v in g.row_values(r) if c != name_col and isinstance(v, str) and (c not in cols or cols[c][1] != "메모")]
    income, ask = _row_income(rec, income, texts + list(getattr(g, "row_texts", {}).get(r, ())))
    rec._income_said = bool(_row_income_word(texts + list(getattr(g, "row_texts", {}).get(r, ()))))
    if ask:
        rec.questions.append(ask)
    elif income != rec.income_type:
        rec.notes.append(f"소득 구분: 직원 줄의 표시에 따라 {income.value} (표 전체로는 {rec.income_type.value})")
    rec.income_type = income
    # 일용: 항목 열 없이 지급총액만 있는 경우 → 일급 항목을 합계 셀에서 만든다
    if income == IncomeType.DAILY and not rec.pay_items() and rec.gross and rec.gross.value is not None:
        rec.items.insert(0, LineItem(ItemKind.PAY, "지급총액(일급)", "일급", rec.gross, synthetic=True))
    rec.record_id = _rid(g.file, g.sheet, rec.row_source.label(), rec.period)
    return rec


# ───────────────────────── 카드형 (시트 = 직원 1명)

def _parse_card(g: Grid, res: FileResult, year):
    from .sheets import pending_note
    pos = {}
    for (r, c), cell in g.cells.items():
        if isinstance(cell.value, str):
            pos.setdefault(H.norm(cell.value), (r, c))
    # 라벨이 다른 이름('근로자명', 'Employee name')이어도 표준명으로 찾을 수 있게 (원래 글자가 먼저)
    for (r, c), cell in g.cells.items():
        if isinstance(cell.value, str) and len(cell.value) <= 40:
            hit = H.lookup(cell.value)
            if hit and hit[0] in (H.ID, H.CTX, H.NET):
                pos.setdefault(H.norm(hit[1]), (r, c))
    title = [(f"제목({g.sheet} 1행)", _row_text(g, 1))]
    texts = title + [("파일명", g.file)]
    unit, unit_src = find_unit(texts + [(f"{g.sheet} {r}행", _row_text(g, r)) for r in range(2, g.nrows + 1)
                                       if _row_text(g, r).startswith("※") or "단위" in _row_text(g, r)])
    period, psrc, passumed = find_period(texts, year)
    workplace, wsrc = find_workplace(texts, g.file)

    def right(label):
        p = pos.get(H.norm(label))
        if not p:
            return None
        return g.cell(p[0], p[1] + 1)

    name_cell = right("성명")
    if name_cell is None:
        res.skipped.append(f"'{g.sheet}': 카드형이나 성명 없음")
        return
    emp = Employee(name=str(name_cell.value).strip())
    b = right("생년월일")
    emp.birth = _norm_birth(b.value) if b else None
    s = right("사번")
    if s is not None and not (isinstance(s.value, str) and H.lookup(s.value)):
        emp.emp_no = str(s.value)
    p = right("직위")
    emp.position = str(p.value) if p else None
    j = right("입사일")
    emp.join_date = _norm_date(j.value) if j else None
    pd_cell = right("지급일")
    pay_date = parse_date(pd_cell.value, year)[0] if pd_cell else None

    rec = PayrollRecord(record_id=_rid(g.file, g.sheet, period), file=g.file, layout="카드형",
                        workplace=workplace, workplace_source=wsrc or "", period=period,
                        period_source=psrc, pay_date=pay_date,
                        pay_date_source=f"'{g.sheet}'!{pd_cell.ref.cell}" if pd_cell else None,
                        employee=emp, row_source=name_cell.ref)
    if g.print_layout == "card" or g.section_title:
        if not pd_cell:
            rec.pay_date, rec.pay_date_source = find_pay_date(title, year)
    if g.print_layout == "card":
        rec.questions.append(f"PDF 개인 명세서 대조 — {g.sheet}의 직원과 좌우 지급·공제 항목을 확인해 주세요.")
    elif g.section_title:
        rec.questions.append(f"연속 인쇄한 명세서의 직원별 구역 확인 — 원본 {g.section_title} 아래 직원과 금액을 확인")
    _record_unit(rec, unit, unit_src)
    for label, std in (("근무일수", "근무일수"), ("연장근로시간", "연장시간"), ("야간·휴일", "야간·휴일시간")):
        c = right(label)
        if c is not None:
            a = _hours(c, std)
            if a and a.value is not None:
                rec.attendance[std] = a

    for head, kind in (("지급항목", ItemKind.PAY), ("공제항목", ItemKind.DEDUCTION)):
        hr, hc = pos[head]
        basis_col = hc + 2 if H.norm(g.get(hr, hc + 2)) == "산출근거" else None
        r = hr + 1
        while r <= g.nrows:
            lab = g.get(r, hc)
            if lab is None or (isinstance(lab, str) and len(values := g.row_values(r)) == 2 and pending_note(values)):
                r += 1
                continue
            hit = H.lookup(lab)
            cell = g.cell(r, hc + 1)
            if hit and hit[0] in (H.GROSS, H.DEDTOT, H.NET):
                _total_amount(rec, hit[0], lab, cell, unit)
                r += 1
                continue
            if isinstance(lab, str) and lab.startswith("위 금액"):
                break
            amt = _money(cell, unit)
            if amt is not None and (amt.value is not None or (hit and hit[0] in (H.PAY, H.DED)
                    and parse_amount(cell.value, unit_multiplier=unit).kind in ("text", "invalid"))):
                std = hit[1] if hit else None
                li = LineItem(kind, str(lab), std, amt)
                if basis_col and g.get(r, basis_col):
                    li.calc_basis = str(g.get(r, basis_col)).strip()
                    li.basis_evidence = f"원본 '산출근거' 열 그대로 ({g.cell(r, basis_col).ref.label()})"
                if amt.value is None:
                    _unreadable(rec, lab, cell, f"{kind.value}:{lab}", li)
                else:
                    rec.items.append(li)
            r += 1
    # 실지급액이 공제 쪽 열에 있음
    if rec.net is None:
        c = right("실지급액")
        _total_amount(rec, H.NET, "실지급액", c, unit)
    _check_scale([(1, rec)], unit, unit_src)
    _check_fraction([(1, rec)])
    res.records.append(rec)
    res.tables.append(TableInfo(g.sheet, "카드형", 1, 1, period))
