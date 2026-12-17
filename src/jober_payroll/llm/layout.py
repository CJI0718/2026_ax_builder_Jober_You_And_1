"""배치표(layout spec) → 납작한 격자 → 기존 규칙 엔진 (docs/22).

LLM은 금액을 쓰지 않는다. "직원 한 명이 몇 행 블록인지, 블록 안 (행, 열) 칸이 어떤 항목인지"만 적는다.
이 모듈이 그 배치표대로 원본 셀(출처 그대로)을 한 줄 1인 표로 옮겨 붙인 뒤, 기존 extract._extract_grid에 넣는다.
그래서 금액 읽기·합계 검산·수식 근거·판정은 규칙 엔진이 하던 그대로 돈다.

배치표 형식 (JSON):
{
  "views": ["pdftable:p1:t0", "pdftable:p2:t0"],   # 같은 배치를 적용할 보기들
  "first_data_row": 6,                               # 첫 직원 블록이 시작하는 행 (보기 기준)
  "block_height": 4,                                 # 직원 1명이 차지하는 행 수 (가로표면 1)
  "fields": [                                        # 블록 안 칸 → 항목
    {"dr": 2, "c": 2, "label": "성명", "role": "id", "std": "성명"},
    {"dr": 0, "c": 3, "label": "기본급", "role": "pay", "std": "기본급"},
    {"dr": 0, "c": 13, "label": "지급총액", "role": "gross"}, ...
  ],
  "start_rows": {"pdftable:p1:t0": [6, 10, 15]},     # (선택) 간격이 일정하지 않을 때 보기별 직원 시작 행. 있으면 first_data_row 대신 씀
  "context": ["2026년 11월 귀속 급/상여대장"]           # (선택) 표 바깥 글자 중 귀속월·사업장 근거
}
한 칸에 값이 여러 개면 field에 "part": 0,1,… (칸을 '/'와 줄바꿈으로 나눈 몇 번째인지). '기본급 5,200,000'처럼 이름이 붙은 값은 금액만 읽는다.
role: id · att · pay · ded · gross · dedtot · net · info · ignore
std : 표준 항목 이름 (std_items 코드 또는 성명·사번·부서·직위·생년월일). 모르면 null → 규칙 엔진의 산술 추론·담당자 선택으로.
"""
from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass, field, replace

from .. import headers as H
from ..extract import FileResult, TableInfo, _extract_grid
from ..grid import Cell, Grid
from ..schema import Status
from ..std_items import BY_CODE

ROLES = {"id": H.ID, "att": H.ATT, "pay": H.PAY, "ded": H.DED, "gross": H.GROSS, "dedtot": H.DEDTOT,
         "net": H.NET, "info": H.INFO, "ignore": None}
ID_STD = {"성명", "사번", "부서", "직위", "생년월일", "입사일", "퇴사일", "급여형태", "메모", "No"}
TOTAL_STD = {H.GROSS: "지급총액", H.DEDTOT: "공제총액", H.NET: "실지급액"}
MAX_BLOCK = 30
SPEC_KEYS = ("views", "first_data_row", "block_height", "start_rows", "fields", "context",
             "last_data_row", "header_row", "header_rows")
FIELD_KEYS = ("dr", "c", "part", "label", "role", "std")
MONEY = ("pay", "ded", "gross", "dedtot", "net")
SETTLE_STD = {"건강보험정산", "장기요양정산"}
MULTI_OK = {"기타지급", "기타공제"}


class SpecError(ValueError):
    pass


@dataclass
class Applied:
    records: list = field(default_factory=list)
    skipped: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    grids: list = field(default_factory=list)       # 납작하게 편 격자 (디버그·화면용)
    tables: list = field(default_factory=list)      # 시트·페이지와 실제 인원 (검토 화면용)
    money_blocks: int = 0                            # 금액(1,000 이상)이 있는 블록 수
    total_blocks: int = 0                            # 그중 합계 블록
    unread: list = field(default_factory=list)       # 금액이 있는데 직원·합계 어디에도 안 들어간 행


def validate(spec: dict, views: dict) -> list[str]:
    """배치표 형식 오류를 문장으로 돌려준다 (빈 목록 = 통과). LLM에게 그대로 되돌려 고치게 한다."""
    errs = []
    if not isinstance(spec, dict):
        return ["배치표는 JSON 객체여야 함"]
    odd = [k for k in spec if k not in SPEC_KEYS]
    if odd:         # 없는 이름을 조용히 무시하면 모델이 이름을 바꿔 가며 호출을 낭비한다 (팀원 시험 08)
        errs.append(f"모르는 키 {odd[:5]} — 쓸 수 있는 키는 {list(SPEC_KEYS)}. 직원 시작 행이 불규칙하면 start_rows")
    vs = spec.get("views") or []
    if not vs or not isinstance(vs, list) or not all(isinstance(v, str) for v in vs):
        return errs + ["views: 보기 id 목록이 필요"]
    if len(set(vs)) != len(vs):
        errs.append("views: 같은 보기를 두 번 읽을 수 없음")
    for v in vs:
        if v not in views:
            errs.append(f"views: 없는 보기 '{v}'")
    h = spec.get("block_height")
    if type(h) is not int or not 1 <= h <= MAX_BLOCK:
        errs.append(f"block_height: 1~{MAX_BLOCK} 정수")
    sr = spec.get("start_rows")
    if sr:
        if isinstance(sr, list) and isinstance(vs, list) and len(vs) == 1:
            sr = {vs[0]: sr}
        if not isinstance(sr, dict) or set(sr) != set(vs) or not all(
                isinstance(x, list) and x and all(type(r) is int and r >= 1 for r in x) for x in sr.values()):
            errs.append('start_rows: {"보기id": [행, ...]} 형식이고 views의 모든 보기가 있어야 함')
        elif any(v in views and max(rows) > views[v].nrows for v, rows in sr.items()):
            errs.append("start_rows: 보기의 마지막 행을 넘은 시작 행이 있음")
    elif type(spec.get("first_data_row")) is not int or spec["first_data_row"] < 1:
        errs.append("first_data_row: 1 이상 정수 (또는 start_rows)")
    elif vs and all(v in views and spec["first_data_row"] > views[v].nrows for v in vs):
        errs.append("first_data_row: 보기의 마지막 행을 넘음")
    # 예전 도구 호출에 붙은 표 범위는 검증만 한다. last_data_row로 원본 뒷부분을 자르지 않는다.
    if any(k in spec for k in ("header_row", "header_rows", "last_data_row")):
        top = spec.get("first_data_row")
        if len(vs) != 1 or vs[0] not in views or type(top) is not int:
            errs.append("표 범위는 첫 직원 행을 지정한 단일 보기에서만 쓸 수 있음")
        else:
            rows = spec.get("header_rows", [])
            if "header_row" in spec:
                rows = [spec["header_row"]] + rows if isinstance(rows, list) else None
            if not isinstance(rows, list) or any(type(x) is not int or not 1 <= x < top for x in rows):
                errs.append("헤더 행은 첫 직원 행보다 앞이어야 함")
            last = spec.get("last_data_row", views[vs[0]].nrows)
            if type(last) is not int or not top <= last <= views[vs[0]].nrows:
                errs.append("마지막 행이 보기 범위 밖임")
    if spec.get("context") is not None and (not isinstance(spec["context"], list)
                                             or not all(isinstance(t, str) for t in spec["context"])):
        errs.append("context: 제목·단위 글자 목록이 필요")
    fields = spec.get("fields") or []
    if not fields or not isinstance(fields, list):
        return errs + ["fields: 비어 있지 않은 칸 목록이 필요"]
    names = 0
    occupied = {}
    for i, f in enumerate(fields):
        if not isinstance(f, dict):
            errs.append(f"fields[{i}]: 객체여야 함"); continue
        role = f.get("role")
        odd = [k for k in f if k not in FIELD_KEYS]
        if odd:
            errs.append(f"fields[{i}]: 모르는 키 {odd[:5]} — 쓸 수 있는 키는 {list(FIELD_KEYS)}")
        if f.get("part") is not None and (type(f["part"]) is not int or not 0 <= f["part"] <= 9):
            errs.append(f"fields[{i}]: part는 0부터 시작하는 정수")
        if not isinstance(role, str) or role not in ROLES:
            errs.append(f"fields[{i}]: role '{role}'은(는) {sorted(ROLES)} 중 하나")
        if type(f.get("dr")) is not int or (isinstance(h, int) and not 0 <= f["dr"] < h):
            errs.append(f"fields[{i}]: dr은 0~block_height-1")
        if type(f.get("c")) is not int or f["c"] < 1:
            errs.append(f"fields[{i}]: c는 1 이상 열 번호")
        elif all(vid in views and f["c"] > views[vid].ncols for vid in vs):
            errs.append(f"fields[{i}]: 모든 보기에서 표 범위를 벗어난 열")
        elif role in MONEY and type(f.get("dr")) is int:
            key, part = (f["dr"], f["c"]), f.get("part")
            seen = occupied.setdefault(key, [])
            if seen and (part is None or None in seen or part in seen):
                errs.append(f"fields[{i}]: 같은 원본 칸의 금액을 두 번 사용함. 한 칸에 금액이 여럿이면 part를 구분")
            seen.append(part)
        std = f.get("std")
        if std is not None and not isinstance(std, str):
            errs.append(f"fields[{i}]: std는 표준명 또는 null")
            continue
        if role in ("pay", "ded") and std and std not in BY_CODE:
            errs.append(f"fields[{i}]: std '{std}'는 표준 항목에 없음 (모르면 null)")
        if role in ("pay", "ded") and std in BY_CODE:
            want = "지급" if role == "pay" else "공제"
            if BY_CODE[std].kind != want:
                errs.append(f"fields[{i}]: std '{std}'는 {BY_CODE[std].kind} 항목인데 role이 {role}")
        if role == "id" and std not in ID_STD:
            errs.append(f"fields[{i}]: id 열의 std는 {sorted(ID_STD)} 중 하나")
        if role == "id" and std == "성명":
            names += 1
            if H.other_person(f.get("label")):
                errs.append(f"fields[{i}]: 검토자·예금주 등 다른 사람을 직원으로 지정할 수 없음")
            top = spec.get("first_data_row")
            if type(top) is int and h == 1 and top > 1 and type(f.get("c")) is int and not sr:
                for vid in vs:
                    g = views.get(vid)
                    if not g or g.kind not in ("xlsx", "xls", "csv"):
                        continue
                    if H.other_person(g.get(top - 1, f["c"])):
                        errs.append(f"fields[{i}]: 원본 {top - 1}행 {f['c']}열은 직원이 아닌 다른 사람의 열")
                    actual = [c for c, label in g.row_values(top - 1) if H.lookup(label) == (H.ID, "성명")]
                    if actual and f["c"] not in actual:
                        errs.append(f"fields[{i}]: 원본의 성명 열 {actual}과 맞지 않음")
                    elif len(actual) > 1:
                        errs.append(f"fields[{i}]: 원본의 직원 성명 열이 여러 개임")
        if not isinstance(f.get("label"), str) or not f["label"].strip():
            errs.append(f"fields[{i}]: label(원본 헤더 글자)이 필요")
    # 검산 합계로는 못 잡는 '이름 연결' 실수를 형식 검사에서 막는다 (1차 실측: 정산 열을 본 항목으로 연결)
    stds = {}
    for i, f in enumerate(fields):
        if not isinstance(f, dict):
            continue
        std, lab = f.get("std"), str(f.get("label") or "")
        if f.get("role") in ("pay", "ded") and isinstance(std, str) and std:
            if "정산" in lab.replace(" ", "") and std not in SETTLE_STD:
                errs.append(f"fields[{i}]: '{lab}'는 정산 열 — std는 {sorted(SETTLE_STD)} 또는 null")
            stds.setdefault(std, []).append(lab)
    for std, labs in stds.items():
        if len(labs) > 1 and std not in MULTI_OK:
            errs.append(f"std '{std}'가 여러 칸({', '.join(labs)})에 붙음 — 한 칸만 그 표준명, 나머지는 다른 표준명 또는 null")
    if names != 1:
        errs.append(f"성명 칸(role=id, std=성명)이 정확히 1개여야 함 (지금 {names}개)")
    return errs


def _fields_with_context(g, spec):
    """한 행이 직원 한 명일 때, 귀속 정보와 중복된 식별 열까지 원본 헤더대로 옮긴다."""
    fields = [dict(f) for f in spec["fields"]]
    first = spec.get("first_data_row")
    if (g.kind not in ("xlsx", "xls", "csv") or spec["block_height"] != 1
            or spec.get("start_rows") or not first or first < 2):
        return fields
    row = list(g.row_values(first - 1))
    # 제안된 열 하나만 넘기면 생년월일이 두 개여도 원본 내 충돌을 발견할 수 없다.
    identity = {c: (str(text).strip(), hit) for c, text in row if (hit := H.lookup(text)) and
                hit in ((H.ID, "사번"), (H.ID, "생년월일"), (H.INFO, "참고용 사번"), (H.INFO, "참고용 생년월일"))}
    if identity:
        if any(f["c"] in identity and (f["role"] not in ("id", "info", "ignore")
               or f.get("std") == "성명") for f in fields):
            raise SpecError("생년월일·사번 열을 이름이나 금액으로 사용할 수 없음")
        explicit = {hit[1] for _, hit in identity.values() if hit[0] == H.ID}
        fields = [f for f in fields if f["c"] not in identity
                  and not (f["role"] == "id" and f.get("std") in explicit)]
        for c, (label, (role, std)) in identity.items():
            fields.append({"c": c, "dr": 0, "role": "id" if role == H.ID else "info", "label": label, "std": std})
    labels = {c: (str(text).strip(), hit[1]) for c, text in row if (hit := H.row_context(text))}
    if not labels:
        return fields
    if any(f["c"] in labels and f["role"] not in ("info", "ignore") for f in fields):
        raise SpecError("귀속월·지급일·사업장 열을 다른 직원 정보나 금액으로 사용할 수 없음")
    fields = [f for f in fields if f["c"] not in labels]
    for c, (label, std) in labels.items():
        fields.append({"c": c, "dr": 0, "role": "info", "label": label, "std": std, "_from_header": True})
    return fields


def _overrides(fields) -> dict:
    """label(고유하게 만든 것) → (역할, 표준명)."""
    out = {}
    for f in fields:
        role = H.CTX if f.get("_from_header") else ROLES[f["role"]]
        if role is None:
            continue
        std = f.get("std") or TOTAL_STD.get(role)
        out[f["_label"]] = (role, std)
    return out


@contextlib.contextmanager
def header_overrides(mapping: dict):
    """이 블록 안에서만 헤더 사전 앞에 배치표의 '원문 → 역할' 을 끼운다. 끝나면 원래대로 (탈부착)."""
    token = H._OVERRIDE.set(dict(mapping))
    try:
        yield
    finally:
        H._OVERRIDE.reset(token)


def _unique_labels(fields):
    seen = {}
    for f in fields:
        lab = str(f["label"]).strip()
        seen[lab] = seen.get(lab, 0) + 1
        f["_label"] = lab if seen[lab] == 1 else f"{lab} #{seen[lab]}"


_CTX_WORDS = re.compile(r"귀속|지급일|급여일|사업장|회사명|상호|단위\s*[:：]"
                        r"|Entity|Attribution|Payroll\s+Month|Pay(?:ment)?\s+Date|Currency", re.I)


def flatten(g: Grid, spec: dict, vid: str | None = None) -> Grid:
    """보기 격자 → 제목 줄 + 헤더 1줄 + 직원 1줄씩. 셀은 원본 Cell(출처 포함)을 그대로 옮긴다."""
    fields = [f for f in spec["fields"] if ROLES[f["role"]] is not None]
    out = Grid(g.file, g.sheet, kind=g.kind, section_title=g.section_title)
    r = 0
    # 맥락 = 배치표가 고른 글자 + 보기 밖 글자(PDF 표 위아래) + 첫 블록 위의 '한 칸짜리' 줄(제목·단위).
    # 여러 칸짜리 헤더 줄은 넣지 않는다 — 넣으면 규칙 엔진이 그 줄을 헤더로 잡을 수 있다.
    starts = _starts(g, spec, vid)
    first = starts[0] if starts else spec["first_data_row"]
    from ..context import title_fields
    titles = []
    for rr in range(1, first):
        values = [v for _, v in g.row_values(rr)]
        if len(values) == 1 and isinstance(values[0], str):
            titles.append(values[0])
        elif fields_text := title_fields(values):
            titles.append(fields_text)
        else:
            titles += [v for v in values if isinstance(v, str) and (":" in v or "：" in v)
                       and len(v) <= 80 and _CTX_WORDS.search(v)]
    # 배치표에 없는 단위 각주도 옮긴다. 각주 위치와 관계없이 표 전체가 같은 배율이어야 한다.
    titles += [str(v).strip() for rr in range(first, g.nrows + 1) for _, v in g.row_values(rr)
               if isinstance(v, str) and v.lstrip().startswith("※") and "단위" in v]
    original = list(getattr(g, "context", []) or []) + titles
    chosen = list(spec.get("context") or [])
    if chosen:
        # 과거 배치표의 귀속월이나 모델이 지어낸 단위를 현재 월에 붙이지 않는다.
        evidence = original + [" ".join(str(v) for _, v in g.row_values(rr)) for rr in range(1, g.nrows + 1)]
        chosen = [t for t in chosen if t.strip() and any(t.strip() == text.strip() for text in evidence)]
    ctx = []
    for t in original + chosen:
        if t not in ctx:
            ctx.append(t)
    # 다단표를 펼칠 때도 원문과 일대일로 대응하는 제목만 실제 주소를 유지한다.
    title_cells = {}
    if g.section_title:
        for row in range(1, first):
            if len(g.row_values(row)) == 1 and (cell := g.cell(row, 1)):
                title_cells.setdefault(str(cell.value), []).append(cell.ref)
    for t in ctx:
        r += 1
        refs = title_cells.get(str(t), [])
        out.cells[(r, 1)] = Cell(str(t), refs[0] if len(refs) == 1 else _ctx_ref(g, t))
    r += 1
    hdr = r
    for i, f in enumerate(fields, 1):
        out.cells[(hdr, i)] = Cell(f["_label"], _ctx_ref(g, f["label"]))
        if f["c"] in g.hidden_cols:
            out.hidden_cols.add(i)
    from ..context import find_unit
    unit, _ = find_unit([("제목", t) for t in ctx])
    out.unread = list(_earlier_rows(g, fields, first, spec["block_height"], unit))
    out.money_blocks = len(out.unread)
    out.total_blocks = 0
    for top, H_ in _blocks(g, spec, starts, unit):      # 마지막 블록은 짧아도 읽는다 (끝의 구분 빈 줄이 없는 경우, 6차 실측 C3)
        if _has_money(g, top, H_, unit):
            out.money_blocks += 1
            if starts and top not in starts and _total_cell(g, top, H_) is None:
                out.unread.append(top)
                continue
        row = {}
        for i, f in enumerate(fields, 1):
            cell = _pick(g.cell(top + f["dr"], f["c"]), f) if f["dr"] < H_ else None
            if cell is not None and str(cell.value).strip() != "":
                row[i] = cell
        if row:
            name_i = next((i for i, f in enumerate(fields, 1) if f["role"] == "id" and f.get("std") == "성명"), None)
            if name_i and name_i not in row:
                # 합계 블록: 성명 칸이 비고 블록 어딘가에 '합계'가 있으면 성명 칸에 '합계'를 둬서
                # 규칙 엔진이 직원이 아니라 합계 행으로 보고 열 합계 검산에 쓰게 한다 (금액은 그대로)
                mark = _total_cell(g, top, H_)
                if mark is not None:
                    row[name_i] = Cell("합계", mark.ref)
                    out.total_blocks += 1
            r += 1
            for i, cell in row.items():
                out.cells[(r, i)] = cell
            # 배치표에 안 넣은 칸의 글자도 소득 구분('사업소득(3.3%)' 등) 판단에 쓰게 넘긴다
            out.row_texts[r] = [v for rr in range(top, top + H_) for _, v in g.row_values(rr) if isinstance(v, str)]
            if any(rr in g.hidden_rows for rr in range(top, top + H_)):
                out.hidden_rows.add(r)
            for i, f in enumerate(fields, 1):
                if f.get("_from_header") and i not in row:
                    out.cells[(r, i)] = Cell(None, g.empty_ref(top, f["c"]))
                if (top + f["dr"], f["c"]) in g.uncached:
                    out.uncached[(r, i)] = g.uncached[(top + f["dr"], f["c"])]
                    out.uncached_refs[(r, i)] = g.empty_ref(top + f["dr"], f["c"])
    out.nrows, out.ncols = r, len(fields)
    return out


def _starts(g, spec, vid) -> list:
    sr = spec.get("start_rows")
    if not sr:
        return []
    return sorted({r for r in (sr if isinstance(sr, list) else sr[vid]) if r <= g.nrows})


def _blocks(g, spec, starts, unit=1):
    """(시작 행, 줄 수). start_rows가 있으면 그 행들, 그 사이의 다른 행(소계·합계·빠뜨린 줄)은 한 줄짜리로."""
    h = spec["block_height"]
    if not starts:
        return [(t, h) for t in range(spec["first_data_row"], g.nrows + 1, h)]
    out, used = [], set()
    for s, nxt in zip(starts, starts[1:] + [g.nrows + 1]):
        n = min(h, nxt - s)
        out.append((s, n))
        used |= set(range(s, s + n))
    runs = []          # 직원 블록 밖의 금액 줄을 이어진 것끼리 묶는다
    for r in range(starts[0], g.nrows + 1):
        if r not in used and _has_money(g, r, 1, unit):
            if runs and r == runs[-1][-1] + 1:
                runs[-1].append(r)
            else:
                runs.append([r])
    for run in runs:   # 합계도 직원 블록과 같은 줄 수면 한 덩어리(지급합계/공제합계/차인합계), 아니면 소계·총계가 한 줄씩
        out += [(run[0], h)] if h > 1 and len(run) == h else [(r, 1) for r in run]
    return sorted(out)


def tokens(v) -> list[str]:
    """한 칸의 여러 값: '195,750 / 154,210', '기본급 5,200,000⏎직책수당 300,000' → 조각들."""
    return [t.strip() for t in re.split(r"[/\n]", str(v))]


_NAMED = re.compile(r"(.*[^\d,\s△▲\-])\s+([△▲\-]?\s*\d[\d,]*\s*원?)")


def _pick(cell, f):
    """배치표 칸 → 읽을 값. part가 있으면 그 조각만, '기본급 5,200,000'이면 금액만. 출처(ref)는 원본 칸 전체 글자를 남긴다."""
    if cell is None or not isinstance(cell.value, str):
        return cell if f.get("part") in (None, 0) else None
    ts = tokens(cell.value)
    if f.get("part") is not None:
        if f["part"] >= len(ts):
            return None
        v = ts[f["part"]]
    elif f["role"] in MONEY and "\n" in cell.value:
        nums = [t for t in ts if re.search(r"\d", t)]
        v = nums[0] if len(nums) == 1 else cell.value       # 숫자 조각이 하나뿐일 때만 (여럿이면 part가 필요)
    else:
        v = cell.value
    if f["role"] in MONEY:
        m = _NAMED.fullmatch(v)
        if m:
            v = m.group(2)
    if v == cell.value:
        return cell
    return replace(cell, value=v, ref=replace(cell.ref, raw_text=cell.value))


def _has_money(g, top, h, unit=1):
    from ..normalize import parse_amount
    return any(abs(parse_amount(v, unit_multiplier=unit).value or 0) >= 1000
               for rr in range(top, min(top + h, g.nrows + 1)) for _, v in g.row_values(rr))


def _earlier_rows(g, fields, first, h, unit=1):
    """첫 직원보다 위에 이름과 복수의 금액이 같은 배치로 있는지 확인. 제목의 연도만으로는 잡지 않는다."""
    from ..normalize import parse_amount
    name = next(f for f in fields if f["role"] == "id" and f.get("std") == "성명")
    money = [f for f in fields if f["role"] in MONEY]
    for top in range(1, first - h + 1):
        value = g.get(top + name["dr"], name["c"])
        if not isinstance(value, str) or not value.strip() or _total_cell(g, top, h):
            continue
        coords = {(f["dr"], f["c"]) for f in money
                  if abs(parse_amount(g.get(top + f["dr"], f["c"]), unit_multiplier=unit).value or 0) >= 1000}
        if len(coords) >= 2:
            yield top


def _total_cell(g, top, h):
    import re
    for rr in range(top, top + h):
        for c, v in g.row_values(rr):
            if isinstance(v, str) and re.search(r"합\s*계|총\s*계|소\s*계", v):
                return g.cell(rr, c)
    return None


def _ctx_ref(g, text):
    from ..schema import SourceRef
    return SourceRef(g.file, sheet=g.sheet, raw_text=str(text)[:80])


def _source_questions(g, spec):
    """모델이 제안한 제목과 별개로 실제 헤더와 범례를 검사한다."""
    top = spec.get("first_data_row")
    if (g.kind not in ("xlsx", "csv", "xls") or spec["block_height"] != 1
            or spec.get("start_rows") or not top or top < 2):
        return []
    from ..period_columns import split
    codes, conflicts, mismatches = [], [], []
    for f in spec["fields"]:
        if f["role"] not in MONEY:
            continue
        raw = str(g.get(top - 1, f["c"]) or "").strip()
        if H.conflict(raw):
            conflicts.append(str(f["c"]))
            continue
        hit = H.lookup(raw)
        if hit and hit[1] in ("소득세", "지방소득세") and hit != (f["role"], f.get("std")):
            mismatches.append(str(f["c"]))
            continue
        if f["role"] not in ("pay", "ded"):
            continue
        tag, base = split(raw)
        if tag and re.fullmatch(r"[a-z]+[\w.-]*\d[\w.-]*", base):
            raw = base
        if re.fullmatch(r"[a-zA-Z]+[\w.-]*\d[\w.-]*", raw) and not H.lookup(raw):
            codes.append((raw, f))
    questions = []
    if codes:
        from ..patterns import legend
        meanings = {k: H.lookup(v) for k, v in legend(g).items()}
        missing = []
        for code, field in codes:
            actual = meanings.get(code)
            if not actual:
                missing.append(code)
            elif actual != (field["role"], field.get("std")):
                mismatches.append(str(field["c"]))
        if missing:
            questions.append("원본 코드에 항목명 범례가 없음 (" + ", ".join(missing[:8])
                             + ") — 합계가 일치해도 코드별 지급·공제 항목명을 작성처와 대조 필요")
    if conflicts:
        questions.append("원본 열 제목의 구분이 충돌함 (" + ", ".join(conflicts[:6])
                         + "열) — 세금 종류와 공제 전후를 구분한 원본 필요")
    if mismatches:
        questions.append("원본의 항목명과 AI 분류가 다름 (" + ", ".join(mismatches[:6])
                         + "열) — 세금 종류와 코드별 지급·공제 구분을 확인하고 명확한 원본으로 교체 필요")
    return questions


def apply(spec: dict, views: dict, year: int = 2026, *, rule=None) -> Applied:
    """배치표를 적용해 레코드를 만든다 (판정 전). 형식 오류면 SpecError."""
    errs = validate(spec, views)
    if errs:
        raise SpecError("; ".join(errs))
    from .. import bilingual, sheets
    source = views[spec["views"][0]]
    if (len(spec["views"]) > 1 and source.kind in sheets.EXCEL and spec["block_height"] == 1
            and not spec.get("start_rows") and not rule):
        # 첫 시트의 좌표를 다른 시트에 그대로 쓰지 않는다. 실제 헤더를 아래에서 다시 찾는다.
        spec = {**spec, "views": spec["views"][:1]}
    proof = None
    if not rule:
        from ..patterns import refine
        spec, proof = refine(spec, views)
        if proof:
            errs = validate(spec, views)
            if errs:
                raise SpecError("; ".join(errs))
    # 세로 명세서는 AI가 '지급 합계' 라벨과 오른쪽 숫자를 모두 총액으로 보는 경우가 있다.
    # 원본의 반복 라벨을 대조한 뒤에도 총액 후보가 둘 이상 남으면 어느 쪽도 임의로 채택하지 않는다.
    for role, label in TOTAL_STD.items():
        if sum(f["role"] == role for f in spec["fields"]) > 1:
            raise SpecError(f"{label}은 한 칸만 선택")
    out = Applied()
    for vid in spec["views"]:
        if views[vid].separate_table:
            out.skipped.append(views[vid].separate_table)
        fields = _fields_with_context(views[vid], spec)
        paired_note, paired_warning = bilingual.apply_fields(views[vid], spec, fields)
        period_note = None
        if spec["block_height"] == 1 and not spec.get("start_rows") and spec.get("first_data_row"):
            from ..period_columns import retarget
            try:
                fields, period_note = retarget(views[vid], spec["first_data_row"], fields)
            except ValueError as exc:
                raise SpecError(str(exc)) from exc
        questions = _source_questions(views[vid], {**spec, "fields": fields}) if not rule else []
        shared_amounts = not rule and any(f["role"] in MONEY and f.get("part") is not None for f in fields)
        _unique_labels(fields)
        with header_overrides(_overrides(fields)):
            flat = flatten(views[vid], {**spec, "fields": fields}, vid)
            out.unread.extend(f"{vid} {r}행" for r in flat.unread if r not in views[vid].hidden_rows)
            out.grids.append((vid, flat))
            out.money_blocks += flat.money_blocks
            out.total_blocks += flat.total_blocks
            res = FileResult(flat.file, "llm")
            try:
                _extract_grid(flat, res, year, [])
            except Exception as e:      # 규칙 엔진이 죽으면 이 보기만 실패로 남긴다
                out.errors.append(f"{vid}: {type(e).__name__}: {e}")
                continue
            # 금액이 있는데 직원·합계로 읽지 않은 줄: 빠진 직원일 수 있다 → 전원 보류. 숨긴 행이면 알리기만 한다
            seen = [r for r in flat.unread if r not in views[vid].hidden_rows]
            for r in sorted(set(flat.unread) - set(seen)):
                out.skipped.append(f"{vid}: {r}행은 숨긴 행이라 직원으로 읽지 않음 (금액 있음)")
            for rec in res.records:
                if seen:
                    rec.questions.append(f"금액이 있는데 직원으로 읽지 않은 줄이 있음 ({', '.join(map(str, seen[:5]))}행) — 빠진 직원인지 확인")
                if proof:
                    rec.notes.append(proof)
                if paired_note:
                    rec.notes.append(paired_note)
                if paired_warning:
                    rec.questions.append(paired_warning)
                if shared_amounts:
                    rec.questions.append("한 칸에 여러 값이 있음 — 금액 합이 맞아도 각 금액의 항목과 순서가 원본과 같은지 확인")
                if period_note:
                    rec.notes.append(period_note)
                rec.questions.extend(q for q in questions if q not in rec.questions)
                if not rule:
                    rec.notes.append(f"LLM 배치표로 읽음 (보기 {vid}, 블록 {spec['block_height']}행) — 금액은 원본 셀 그대로")
                rec.layout = rule or f"LLM배치 {rec.layout}"
            out.records.extend(res.records)
            if res.records:
                months = {r.period for r in res.records}
                header = spec.get("first_data_row", 0) - 1 if not spec.get("start_rows") else None
                out.tables.append(TableInfo(views[vid].sheet, res.records[0].layout, header or None, len(res.records),
                                            next(iter(months)) if len(months) == 1 else None,
                                            proof or "AI 배치표 · 원본의 직원과 열 연결을 대조해 주세요."))
            out.skipped.extend(f"{vid}: {s}" for s in res.skipped)
            out.errors.extend(f"{vid}: {e}" for e in res.errors)
    if not rule and source.kind == "pdf" and out.records:
        from ..pdf_blocks import check_model
        check_model(out, views)
    if not rule and source.kind in sheets.EXCEL and len(views) > 1 and out.records:
        from .. import references
        missing = []
        for vid, g in views.items():
            if vid in spec["views"] or not (rows := sheets.possible_rows(g)):
                continue
            if references.auxiliary(g, out.records):
                continue
            next_spec = sheets.adjacent(spec, source, g, vid)
            other = None
            if next_spec:
                try:
                    other = apply(next_spec, {vid: g}, year)
                except SpecError:
                    pass
            if not other or not sheets.complete(other, g, rows):
                missing.append((g, rows))
                continue
            out.records.extend(other.records)
            for rec in other.records:
                rec.notes.append(f"'{source.sheet}'과 같은 회사와 열 제목 확인 · '{g.sheet}'의 귀속월·단위·원본 행으로 재검산")
            out.grids.extend(other.grids)
            out.tables.extend(other.tables)
            out.money_blocks += other.money_blocks
            out.total_blocks += other.total_blocks
            out.skipped.extend(other.skipped)
        for g, rows in missing:
            out.money_blocks += len(rows)
            out.unread.extend(f"grid:{g.sheet} {r}행" for r in rows)
            sheets.warn(out.records, out.skipped, g.sheet, rows)
    if source.kind in sheets.EXCEL:
        bilingual.match_summary(views.values(), out.records)
    return out


def evaluate(spec: dict, views: dict, year: int = 2026) -> dict:
    """배치표 → 레코드 → 검산·판정. LLM에게 돌려줄 요약(보상 신호)."""
    from ..verify import sums_passed, verify_all
    try:
        ap = apply(spec, views, year)
    except SpecError as e:
        return {"ok": False, "spec_errors": str(e)}
    verify_all(ap.records)
    recs = []
    for r in ap.records:
        bad = [f"{c.name}: {c.detail}" for c in r.checks if c.ok is False]
        recs.append({"name": r.employee.name, "row": r.row_source.label() if r.row_source else None,
                     "status": r.status.value, "period": r.period, "workplace": r.workplace,
                     "items": len(r.items), "failed_checks": bad[:3], "questions": r.questions[:3]})
    n = len(ap.records)
    conf = sum(1 for r in ap.records if r.status == Status.CONFIRMED)
    # 일부 합계만 맞고 실지급액은 놓친 후보를 cascade가 성공 처리하지 않도록 한다.
    # 공제총액 열이 없으면 verify.run_checks가 공제 항목합으로 실지급까지 검산한다.
    sums_ok = sum(sums_passed(r) for r in ap.records)
    # 커버리지: 금액이 있는 블록 중 직원·합계로 읽힌 비율. 검산은 '읽은 사람'만 보므로 덜 읽은 배치표를 못 잡는다
    # (9차 실측: C3에서 5명 중 1명만 읽고도 '검산 전원 통과')
    cov = round(min(1.0, (n + ap.total_blocks) / ap.money_blocks), 3) if ap.money_blocks else 0.0
    return {"ok": True, "n": n, "confirmed": conf, "sums_ok": sums_ok, "coverage": cov,
            "unread_money_rows": ap.unread[:12], "money_blocks": ap.money_blocks, "total_blocks": ap.total_blocks, "records": recs,
            "skipped": ap.skipped[:10], "errors": ap.errors[:5],
            "score": score(n, conf, sums_ok)}


def score(n, conf, sums_ok) -> float:
    """간단한 점수: 읽은 직원 수가 0이면 0. 검산 통과·확정 비율."""
    if not n:
        return 0.0
    return round(0.5 * sums_ok / n + 0.5 * conf / n, 3)
