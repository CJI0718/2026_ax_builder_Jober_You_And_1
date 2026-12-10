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
  "context": ["2026년 11월 귀속 급/상여대장"]           # (선택) 표 바깥 글자 중 귀속월·사업장 근거
}
role: id · att · pay · ded · gross · dedtot · net · info · ignore
std : 표준 항목 이름 (std_items 코드 또는 성명·사번·부서·직위·생년월일). 모르면 null → 규칙 엔진의 산술 추론·담당자 선택으로.
"""
from __future__ import annotations

import contextlib
from dataclasses import dataclass, field

from .. import headers as H
from ..extract import FileResult, _extract_grid
from ..grid import Cell, Grid
from ..schema import Status
from ..std_items import BY_CODE

ROLES = {"id": H.ID, "att": H.ATT, "pay": H.PAY, "ded": H.DED, "gross": H.GROSS, "dedtot": H.DEDTOT,
         "net": H.NET, "info": H.INFO, "ignore": None}
ID_STD = {"성명", "사번", "부서", "직위", "생년월일", "입사일", "퇴사일", "급여형태", "메모", "No"}
TOTAL_STD = {H.GROSS: "지급총액", H.DEDTOT: "공제총액", H.NET: "실지급액"}
MAX_BLOCK = 30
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
    money_blocks: int = 0                            # 금액(1,000 이상)이 있는 블록 수
    total_blocks: int = 0                            # 그중 합계 블록


def validate(spec: dict, views: dict) -> list[str]:
    """배치표 형식 오류를 문장으로 돌려준다 (빈 목록 = 통과). LLM에게 그대로 되돌려 고치게 한다."""
    errs = []
    if not isinstance(spec, dict):
        return ["배치표는 JSON 객체여야 함"]
    vs = spec.get("views") or []
    if not vs or not isinstance(vs, list):
        errs.append("views: 보기 id 목록이 필요")
    for v in vs:
        if v not in views:
            errs.append(f"views: 없는 보기 '{v}'")
    h = spec.get("block_height")
    if not isinstance(h, int) or not 1 <= h <= MAX_BLOCK:
        errs.append(f"block_height: 1~{MAX_BLOCK} 정수")
    if not isinstance(spec.get("first_data_row"), int) or spec["first_data_row"] < 1:
        errs.append("first_data_row: 1 이상 정수")
    fields = spec.get("fields") or []
    if not fields:
        errs.append("fields: 비어 있음")
    names = 0
    labels = set()
    for i, f in enumerate(fields):
        if not isinstance(f, dict):
            errs.append(f"fields[{i}]: 객체여야 함"); continue
        role = f.get("role")
        if role not in ROLES:
            errs.append(f"fields[{i}]: role '{role}'은(는) {sorted(ROLES)} 중 하나")
        if not isinstance(f.get("dr"), int) or (isinstance(h, int) and not 0 <= f["dr"] < h):
            errs.append(f"fields[{i}]: dr은 0~block_height-1")
        if not isinstance(f.get("c"), int) or f["c"] < 1:
            errs.append(f"fields[{i}]: c는 1 이상 열 번호")
        std = f.get("std")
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
        lab = str(f.get("label") or "").strip()
        if not lab:
            errs.append(f"fields[{i}]: label(원본 헤더 글자)이 필요")
        labels.add(lab)
    # 검산 합계로는 못 잡는 '이름 연결' 실수를 형식 검사에서 막는다 (1차 실측: 정산 열을 본 항목으로 연결)
    stds = {}
    for i, f in enumerate(fields):
        if not isinstance(f, dict):
            continue
        std, lab = f.get("std"), str(f.get("label") or "")
        if f.get("role") in ("pay", "ded") and std:
            if "정산" in lab.replace(" ", "") and std not in SETTLE_STD:
                errs.append(f"fields[{i}]: '{lab}'는 정산 열 — std는 {sorted(SETTLE_STD)} 또는 null")
            stds.setdefault(std, []).append(lab)
    for std, labs in stds.items():
        if len(labs) > 1 and std not in MULTI_OK:
            errs.append(f"std '{std}'가 여러 칸({', '.join(labs)})에 붙음 — 한 칸만 그 표준명, 나머지는 다른 표준명 또는 null")
    if names != 1:
        errs.append(f"성명 칸(role=id, std=성명)이 정확히 1개여야 함 (지금 {names}개)")
    return errs


def _overrides(fields) -> dict:
    """label(고유하게 만든 것) → (역할, 표준명)."""
    out = {}
    for f in fields:
        role = ROLES[f["role"]]
        if role is None:
            continue
        std = f.get("std") or TOTAL_STD.get(role)
        out[f["_label"]] = (role, std)
    return out


@contextlib.contextmanager
def header_overrides(mapping: dict):
    """이 블록 안에서만 헤더 사전 앞에 배치표의 '원문 → 역할' 을 끼운다. 끝나면 원래대로 (탈부착)."""
    saved = dict(H._OVERRIDE)
    H._OVERRIDE.clear()
    H._OVERRIDE.update(mapping)
    try:
        yield
    finally:
        H._OVERRIDE.clear()
        H._OVERRIDE.update(saved)


def _unique_labels(fields):
    seen = {}
    for f in fields:
        lab = str(f["label"]).strip()
        seen[lab] = seen.get(lab, 0) + 1
        f["_label"] = lab if seen[lab] == 1 else f"{lab} #{seen[lab]}"


def flatten(g: Grid, spec: dict) -> Grid:
    """보기 격자 → 제목 줄 + 헤더 1줄 + 직원 1줄씩. 셀은 원본 Cell(출처 포함)을 그대로 옮긴다."""
    fields = [f for f in spec["fields"] if ROLES[f["role"]] is not None]
    out = Grid(g.file, g.sheet, kind=g.kind)
    r = 0
    # 맥락 = 배치표가 고른 글자 + 보기 밖 글자(PDF 표 위아래) + 첫 블록 위의 '한 칸짜리' 줄(제목·단위).
    # 여러 칸짜리 헤더 줄은 넣지 않는다 — 넣으면 규칙 엔진이 그 줄을 헤더로 잡을 수 있다.
    titles = [str(v[0][1]) for v in (g.row_values(rr) for rr in range(1, spec["first_data_row"]))
              if len(v) == 1 and isinstance(v[0][1], str)]
    ctx = []
    for t in list(spec.get("context") or []) + list(getattr(g, "context", []) or []) + titles:
        if t not in ctx:
            ctx.append(t)
    for t in ctx:
        r += 1
        out.cells[(r, 1)] = Cell(str(t), _ctx_ref(g, t))
    r += 1
    hdr = r
    for i, f in enumerate(fields, 1):
        out.cells[(hdr, i)] = Cell(f["_label"], _ctx_ref(g, f["label"]))
    H_ = spec["block_height"]
    top = spec["first_data_row"]
    out.money_blocks = out.total_blocks = 0
    while top <= g.nrows:          # 마지막 블록은 짧아도 읽는다 (끝의 구분 빈 줄이 없는 경우, 6차 실측 C3)
        if _has_money(g, top, H_):
            out.money_blocks += 1
        row = {}
        for i, f in enumerate(fields, 1):
            cell = g.cell(top + f["dr"], f["c"])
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
        top += H_
    out.nrows, out.ncols = r, len(fields)
    return out


def _has_money(g, top, h):
    from ..normalize import parse_amount
    return any((parse_amount(v).value or 0) >= 1000 for rr in range(top, min(top + h, g.nrows + 1)) for _, v in g.row_values(rr))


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


def apply(spec: dict, views: dict, year: int = 2026) -> Applied:
    """배치표를 적용해 레코드를 만든다 (판정 전). 형식 오류면 SpecError."""
    errs = validate(spec, views)
    if errs:
        raise SpecError("; ".join(errs))
    spec = {**spec, "fields": [dict(f) for f in spec["fields"]]}
    _unique_labels(spec["fields"])
    out = Applied()
    with header_overrides(_overrides(spec["fields"])):
        for vid in spec["views"]:
            flat = flatten(views[vid], spec)
            out.grids.append((vid, flat))
            out.money_blocks += flat.money_blocks
            out.total_blocks += flat.total_blocks
            res = FileResult(flat.file, "llm")
            try:
                _extract_grid(flat, res, year, [])
            except Exception as e:      # 규칙 엔진이 죽으면 이 보기만 실패로 남긴다
                out.errors.append(f"{vid}: {type(e).__name__}: {e}")
                continue
            for rec in res.records:
                rec.notes.append(f"LLM 배치표로 읽음 (보기 {vid}, 블록 {spec['block_height']}행) — 금액은 원본 셀 그대로")
                rec.layout = f"LLM배치 {rec.layout}"
            out.records.extend(res.records)
            out.skipped.extend(f"{vid}: {s}" for s in res.skipped)
            out.errors.extend(f"{vid}: {e}" for e in res.errors)
    return out


def evaluate(spec: dict, views: dict, year: int = 2026) -> dict:
    """배치표 → 레코드 → 검산·판정. LLM에게 돌려줄 요약(보상 신호)."""
    from ..verify import verify_all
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
    sums_ok = sum(1 for r in ap.records if r.checks and not any(c.ok is False for c in r.checks))
    # 커버리지: 금액이 있는 블록 중 직원·합계로 읽힌 비율. 검산은 '읽은 사람'만 보므로 덜 읽은 배치표를 못 잡는다
    # (9차 실측: C3에서 5명 중 1명만 읽고도 '검산 전원 통과')
    cov = round(min(1.0, (n + ap.total_blocks) / ap.money_blocks), 3) if ap.money_blocks else 0.0
    return {"ok": True, "n": n, "confirmed": conf, "sums_ok": sums_ok, "coverage": cov,
            "money_blocks": ap.money_blocks, "total_blocks": ap.total_blocks, "records": recs,
            "skipped": ap.skipped[:10], "errors": ap.errors[:5],
            "score": score(n, conf, sums_ok)}


def score(n, conf, sums_ok) -> float:
    """간단한 점수: 읽은 직원 수가 0이면 0. 검산 통과·확정 비율."""
    if not n:
        return 0.0
    return round(0.5 * sums_ok / n + 0.5 * conf / n, 3)
