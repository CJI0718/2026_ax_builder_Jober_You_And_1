"""파일·폴더 단위 실행: 추출 → 검증 → 판정 → (같은 장부 xlsx·pdf 교차 대조).

사용: python -m jober_payroll.pipeline data/raw
"""
from __future__ import annotations

import io
import json
import os
import sys
from collections import Counter
from decimal import Decimal

from .extract import FileResult, extract_file
from .schema import PayrollRecord, Status
from .verify import legal_checklist, verify_all, won

SUPPORTED = (".xlsx", ".xlsm", ".csv", ".pdf", ".xls", ".docx", ".hwpx", ".hwp",
             ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp")


def process_file(path: str, store=None, *, patterns=True, ai_provider=None, cache_only=False) -> FileResult:
    """추출 → (ver1) 담당자 조치·위임 규칙 적용 → 검산·판정. 교차 대조·확인 처리는 finish()에서."""
    from .review import apply_pre, file_sha
    from . import attendance
    res = extract_file(path, join_attendance=False)
    res.ai_provider = ai_provider
    if patterns:
        from .patterns import recover
        recover(path, res)
    from .llm import config
    # CLI는 환경 설정, 웹은 이 파일을 처음 받은 시점의 선택을 쓴다. 명시적 차단은 항상 우선한다.
    web_ai = ai_provider in config.PROVIDERS and ai_provider != "off" and config._env("JOBER_LLM") in (None, "1")
    if not res.errors and (web_ai or (ai_provider is None and config.enabled())):
        from .llm.assist import assist
        try:
            if ai_provider is None:
                assist(path, res)
            else:
                assist(path, res, cfg=config.load(ai_provider, cache_only=cache_only))
        except Exception as e:                       # LLM 쪽이 실패해도 규칙 엔진 결과는 그대로
            res.skipped.append(f"LLM 보조 실패: {type(e).__name__}: {e}")
    # 패턴 복구·AI 적용으로 직원이 바뀔 수 있어 최종 원본 행들에 한 번만 연결한다.
    attendance.join(res)
    sha = file_sha(path)
    res.sha = sha
    for r in res.records:
        r.file_sha = sha
    from .review import draft_signals, _grids
    from .offices import detect_origin
    from .formats import IMAGE_EXT
    grids = None
    if res.kind in ("xlsx", "xlsm", "xls", "csv", "docx", "hwpx", "hwp", "pdf", *IMAGE_EXT) and res.records:
        from .sheets import check_coverage, check_pending
        from .formula_links import check_formula_links
        grids = _grids(path)
        check_pending(res, grids)
        if res.kind in ("docx", "hwp", "hwpx") and any(g.print_layout == "paragraph" for g in grids):
            for rec in res.records:
                rec.questions.append("문단으로 작성된 급여대장 — 탭이나 세로줄로 구분한 직원별 항목 순서를 대조해 주세요.")
        if res.kind in ("pdf", *IMAGE_EXT):
            from .printed import flag_pages
            flag_pages(grids, res)
        if res.kind in ("xlsx", "xlsm", "xls"):
            check_coverage(res, grids)
            check_formula_links(res.records, grids)
    res.signals = draft_signals(path)
    try:
        res.origin = detect_origin(grids if grids is not None else _grids(path), res.file)
    except Exception:
        res.origin = None
    apply_pre(res.records, store)
    verify_all(res.records)
    return res


def finish(results: list[FileResult], store=None):
    """파일 간 교차 대조 → 확인 처리(ack) → 최종 판정 (법정 기재사항 6/6 아니면 확정하지 않음)."""
    from .review import apply_post
    from .audit import audit_all
    cross_check(results)
    apply_post([r for res in results for r in res.records], store)
    audit_all([r for res in results for r in res.records],   # docs/20: 공제 검산·유형 신호·달력 (판정은 바꾸지 않음)
              profiles=getattr(store, "profiles", None) if store is not None else None)


def process_folder(root: str, store=None) -> list[FileResult]:
    files = sorted(f for f in os.listdir(root) if f.lower().endswith(SUPPORTED) and not f.startswith("~$"))
    results = [process_file(os.path.join(root, f), store) for f in files]
    finish(results, store)
    return results


def cross_check(results: list[FileResult]):
    """파일 간 행 대조. 성명은 후보 검색에만 쓰고, 동명이인과 두 번째 이후 파일도 구분한다."""
    from collections import defaultdict
    from itertools import combinations
    from .comparison import difference, group_key, identity, items

    groups = defaultdict(lambda: defaultdict(list))
    for res in results:
        for rec in res.records:
            if all(group_key(rec)):
                groups[group_key(rec)][rec.file].append(rec)
    for files in groups.values():
        for left, right in combinations(files.values(), 2):
            for a in left:
                for b in right:
                    match = identity(a, b)
                    if match == "different":
                        continue
                    if match == "unknown" and (len(left) > 1 or len(right) > 1):
                        continue
                    issue = difference(a, b)
                    for r, other in ((a, b), (b, a)):
                        other_file = f"'{other.file}'"
                        if match == "conflict":
                            question = f"다른 장부와 직원 식별 근거가 충돌함 ({other_file}) — 생년월일과 사번 대조 필요"
                        elif not issue:
                            detail = " · 동일인 여부 미확인" if match == "unknown" else ""
                            r.notes.append(f"교차 대조: {other_file}와 성명·항목 {sum(items(r).values())}개·합계 모두 일치{detail}")
                            continue
                        elif match == "unknown":
                            question = f"동일인 여부 미확인 — {other_file}에 같은 이름의 다른 내역이 있음 ({issue})"
                        else:
                            question = f"같은 직원이 {other_file}에 다른 금액으로 있음 ({issue})" if issue != "지급일" else (
                                f"같은 직원이 {other_file}에 다른 지급일로 있음")
                        if question not in r.questions:
                            r.questions.append(question)
                            r.notes.append(f"교차 대조 확인 필요 · {question}")
                            r.status = Status.REVIEW


def summarize(res: FileResult) -> dict:
    c = Counter(r.status.value for r in res.records)
    periods = sorted({r.period for r in res.records if r.period})
    wps = sorted({r.workplace for r in res.records})
    return {"file": res.file, "kind": res.kind, "workplaces": wps, "periods": periods,
            "n": len(res.records), "확정": c.get("확정", 0), "보류": c.get("보류", 0), "제외": c.get("제외", 0),
            "layouts": sorted({t.layout for t in res.tables}), "errors": res.errors, "skipped": res.skipped}


def _amt(a):
    if a is None:
        return None
    return {"value": None if a.value is None else str(a.value), "source": a.source.label(),
            "unit": a.unit, "note": a.note, "edit": a.edit}


def record_to_dict(rec: PayrollRecord) -> dict:
    e = rec.employee
    return {
        "record_id": rec.record_id, "file": rec.file, "layout": rec.layout,
        "workplace": rec.workplace, "workplace_source": rec.workplace_source,
        "period": rec.period, "period_source": rec.period_source,
        "pay_date": rec.pay_date, "pay_date_source": rec.pay_date_source,
        "employee": vars(e), "income_type": rec.income_type.value, "section": rec.section,
        "items": [{"kind": i.kind.value, "name_raw": i.name_raw, "name_std": i.name_std,
                   "amount": _amt(i.amount), "calc_basis": i.calc_basis, "basis_evidence": i.basis_evidence, "synthetic": i.synthetic} for i in rec.items],
        "gross": _amt(rec.gross), "deduction_total": _amt(rec.deduction_total), "net": _amt(rec.net),
        "attendance": {k: _amt(v) for k, v in rec.attendance.items()},
        "memo": rec.memo, "status": rec.status.value, "confirmed_by": rec.confirmed_by,
        "reviewer_actions": [{k: a[k] for k in ("id", "at", "by", "op", "args", "reason")} for a in rec.actions],
        "delegated": rec.delegated, "resolved": rec.resolved, "questions": rec.questions, "notes": rec.notes,
        "checks": [vars(c) for c in rec.checks],
        "legal": [dict(zip(("no", "item", "state", "detail"), x)) for x in legal_checklist(rec)],
        "audits": [vars(a) for a in rec.audits],
    }


def main(root):
    results = process_folder(root)
    tot = Counter()
    for res in results:
        s = summarize(res)
        tot.update({k: s[k] for k in ("n", "확정", "보류", "제외")})
        print(f"{s['file'][:38]:40} {','.join(s['layouts']):14} n={s['n']:2} 확정={s['확정']:2} 보류={s['보류']:2} 제외={s['제외']:2}"
              + (f"  ERR={s['errors']}" if s["errors"] else ""))
    print(f"\n합계 n={tot['n']} 확정={tot['확정']} 보류={tot['보류']} 제외={tot['제외']}")


if __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
    main(sys.argv[1] if len(sys.argv) > 1 else "data/raw")
