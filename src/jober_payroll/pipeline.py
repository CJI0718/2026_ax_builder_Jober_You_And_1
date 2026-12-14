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


def process_file(path: str, store=None, *, patterns=True) -> FileResult:
    """추출 → (ver1) 담당자 조치·위임 규칙 적용 → 검산·판정. 교차 대조·확인 처리는 finish()에서."""
    from .review import apply_pre, file_sha
    res = extract_file(path)
    if patterns:
        from .patterns import recover
        recover(path, res)
    from .llm.config import enabled as _llm_on      # 탈부착 LLM 보조 (docs/22). 꺼져 있으면 아무것도 하지 않음
    if _llm_on():
        from .llm.assist import assist
        try:
            assist(path, res)
        except Exception as e:                       # LLM 쪽이 실패해도 규칙 엔진 결과는 그대로
            res.skipped.append(f"LLM 보조 실패: {type(e).__name__}: {e}")
    sha = file_sha(path)
    res.sha = sha
    for r in res.records:
        r.file_sha = sha
    from .review import draft_signals, _grids
    from .offices import detect_origin
    res.signals = draft_signals(path)
    try:
        res.origin = detect_origin(_grids(path), res.file)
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


def _sig(rec: PayrollRecord):
    return {(i.name_std or i.name_raw, i.kind.value): i.amount.value for i in rec.items if i.amount.value}


def cross_check(results: list[FileResult]):
    """VF-7: 같은 사업장·귀속월·성명이 다른 파일에 또 있으면 금액을 대조한다 (예: 같은 장부의 xlsx와 pdf)."""
    idx = {}
    for res in results:
        for rec in res.records:
            idx.setdefault((rec.workplace, rec.period, rec.employee.name), []).append(rec)
    for key, recs in idx.items():
        files = {r.file for r in recs}
        if len(files) < 2:
            continue
        base = recs[0]
        for other in recs[1:]:
            a, b = _sig(base), _sig(other)
            same = a == b and (base.net and other.net and base.net.value == other.net.value)
            msg = (f"교차 대조: '{other.file if base is not other else base.file}'와 항목 {len(a)}개·실지급액 모두 일치"
                   if same else f"교차 대조 불일치: '{other.file}'와 금액이 다름")
            for r, o in ((base, other), (other, base)):
                r.notes.append(msg.replace(f"'{other.file}'", f"'{o.file}'"))
                if not same:
                    r.questions.append(f"같은 직원이 '{o.file}'에 다른 금액으로 있음")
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
