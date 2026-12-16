"""인식 결과를 거래처·귀속월과 담당자별로 묶는다. 레코드의 판정은 바꾸지 않는다."""
from collections import Counter, defaultdict
from decimal import Decimal
import re

from jober_payroll import delivery, review
from jober_payroll.schema import Status
from jober_payroll.verify import won


def check_amounts(rec):
    """실패한 검산의 양변과 최근 합계 수정을 보여 준다. 한쪽이 정답이라고 가정하지 않는다."""
    if len(rec.checks) != 3:
        return []
    pay = sum((i.amount.value for i in rec.pay_items() if i.amount.value is not None), Decimal(0))
    ded = sum((i.amount.value for i in rec.deduction_items() if i.amount.value is not None), Decimal(0))
    gross = rec.gross.value if rec.gross else None
    total = rec.deduction_total.value if rec.deduction_total else None
    used = total if total is not None else ded
    net = gross - used if gross is not None else None
    explanation = (f"지급총액 {won(gross)}원 − {'공제총액' if total is not None else '공제 항목합'} {won(used)}원"
                   if gross is not None else "")
    out = []
    for check, (target, label, expected, basis) in zip(rec.checks, (
            ("gross", "지급총액", pay, "읽은 지급 항목의 합계"),
            ("deduction_total", "공제총액", ded, "읽은 공제 항목의 합계"),
            ("net", "실지급액", net, explanation))):
        a = getattr(rec, target)
        if (check.ok is None or not a or a.value is None or expected is None
                or check.ok and not a.edit):
            continue
        out.append(dict(target=target, label=label, amount=a, expected=expected, basis=basis,
                        diff=a.value - expected, passed=check.ok))
    return sorted(out, key=lambda x: x["passed"])


def pdf_issue(result):
    """급여 표를 찾았지만 누락 가능성이 있는 경우 PC와 모바일에 같은 복구 방법을 표시한다."""
    if not result or result.kind != "pdf":
        return ""
    for note in result.skipped:
        if note.startswith(("PDF 급여 표 확인 필요 — ", "PDF 급여 표의 원본 범위 확인 필요 — ")):
            return note.split(" — ", 1)[1] + ". 모든 쪽을 포함한 PDF나 원본 엑셀을 올려 주세요."
    return ""


def upload_issue(result):
    """직원 표를 쓰지 못한 원인과 원본에서 고칠 부분을 알려 준다."""
    if result and not result.records and (getattr(result, "llm", None) or {}).get("retry_after"):
        return ("AI 서비스가 일시적으로 바빠 직원 표를 읽지 못했어요. "
                "잠시 후 같은 파일로 다시 시도하거나 항목명이 적힌 원본 엑셀을 올려 주세요.")
    if result and not result.records and any("비교용 금액" in s and "당월 급여에서 제외" in s
                                             for s in result.skipped):
        return ("전월·누계 등 비교용 금액을 제외하니 이번 달 급여를 확인할 수 없어요. "
                "당월 지급·공제·실지급액이 표시된 원본을 다시 올려 주세요.")
    if result and not result.records and (getattr(result, "llm", None) or {}).get("notice"):
        return result.llm["notice"]
    return pdf_issue(result)


def reading(result, records=None):
    """화면에는 채택한 배치와 확인할 것만 보인다. 모델 응답·오류 전문은 노출하지 않는다."""
    info = result.llm or {}
    if info.get("mode") == "titles":
        if info.get("adopted"):
            return "열 제목 판독", "승인된 제목으로 항목을 구분하고 원본 금액을 검산했어요. 각 열을 확인해 주세요."
        if info.get("notice"):
            return "판독 보류", info["notice"]
    blocked = set()
    for r in result.records if records is None else records:
        if r.status == Status.REVIEW:
            for question in r.questions:
                kind = review.classify(question)
                if kind.code in review.HEADER_ASK:
                    blocked.add(kind.code)
    if blocked:
        if blocked == {"unknown_tax"}:
            return "세금 항목 확인", "공제 합계만으로는 세금 종류를 알 수 없어요. 작성처에 세목을 확인해 주세요."
        return "열 제목 확인", "합계가 맞아도 항목 구분이 불분명해요. 사무소에 열 제목이 명확한 수정본을 요청해 주세요."
    if info.get("adopted"):
        if info.get("unclassified"):
            return ("항목명 확인", f"표준 항목을 정하지 못한 지급·공제 칸이 {info['unclassified']}개 있어요. "
                    "합계가 맞아도 각 항목이 원본의 어느 열인지 확인해 주세요.")
        if info.get("source") in ("캐시", "앞선 시도"):
            return "저장된 배치표", "이전에 읽은 양식과 대조하고 이번 파일의 원본 칸을 다시 읽었어요."
        if info.get("solved_by") == "masked":
            return "ReAct · 다단표", "항목명과 한 직원분의 칸 배치만으로 구조를 확인했어요. 원본의 순서와 금액을 대조해 주세요."
        name = {"decisions": "Decisions", "react": "ReAct", "titles": "항목명 재검토"}.get(info.get("solved_by"), "AI")
        if info.get("mode") == "cascade":
            name = "Cascade · " + name
        if info.get("label_review") == "같은 원본 열의 빈 항목명 보완":
            return name, "같은 원본 열을 두 번 확인해 미분류 항목명을 제안했어요. 원본 제목과 대조해 주세요."
        return name, "AI가 연결한 열을 사용했어요. 금액은 원본에서 읽고 프로그램이 검산했어요."
    if not result.records:
        return "인식 보류", upload_issue(result) or "직원 표를 찾지 못했어요. 형식과 원본을 확인해 주세요."
    if info:
        return "기본 규칙 유지", "AI가 제안한 배치표를 채택하지 않았어요. 원본에서 직원 수를 확인해 주세요."
    for table in result.tables:
        if table.layout == "PDF 항목별 금액":
            return "규칙 · PDF 항목별 금액", (f"총 {len(result.tables)}쪽에서 {len(result.records)}명의 금액 앞에 적힌 "
                                         "항목명을 읽었어요. 각 쪽의 사번과 금액을 확인해 주세요.")
        if table.layout in ("코드 범례", "세로 명세", "다단 급여대장", "한 칸 여러 금액", "번호가 있는 직원 블록", "연속 명세서"):
            return "규칙 · " + table.layout, table.note
    return "기본 규칙", "원본의 표 제목과 항목명을 기준으로 직원별 칸을 찾았어요."


def review_title(rec):
    """직원마다 다른 오류가 전체 자료에 반복되는 안내에 가려지지 않게 한다."""
    order = {"source_identity": 0, "nonnumeric": 0, "no_formula_result": 0, "pay_sum": 1, "ded_sum": 1, "net": 2,
             "header_scope": 1, "header_mismatch": 1, "unknown_tax": 2,
             "no_gross": 2, "prorate": 3, "hours": 3, "negative": 3, "total_row": 6,
             "color_mark": 7, "block_layout": 7, "slip_scope": 7, "legal": 8}
    q = min(rec.questions, key=lambda item: order.get(review.classify(item).code, 4))
    kind = review.classify(q)
    if kind.code in {"pay_sum", "ded_sum"} and (m := re.search(r"([\d,]+원) 다름", q)):
        return ("지급" if kind.code == "pay_sum" else "공제") + " 합계 차이 " + m[1]
    return kind.label


def topics(records):
    """직원별로 같은 유형의 질문이 반복돼도 화면에는 한 줄만 보인다."""
    groups = {}
    for rec in records:
        if rec.status != Status.REVIEW:
            continue
        for q in rec.questions:
            kind = review.classify(q)
            owner = review.OWNER_OFFICE if kind.code in rec.escalated else kind.owner
            # 분류하지 못한 질문은 서로 다른 문제를 '기타' 하나로 뭉치지 않는다.
            label = kind.label if kind.code != "other" else q.split(" — ")[0]
            if kind.code == "inferred_pay" and (header := re.search(r"'([^']+)'", q)):
                label += " · " + header[1]
            key = (owner, kind.code, label)
            group = groups.setdefault(key, {"owner": owner, "kind": kind, "label": label,
                                            "records": {}, "count": 0, "example": q})
            group["count"] += 1
            group["records"][rec.record_id] = rec
    return sorted(groups.values(), key=lambda x: (x["owner"] == review.OWNER_OFFICE,
                                                   -len(x["records"]), x["label"]))


def needs_office(rec, question):
    k = review.classify(question)
    return k.owner == review.OWNER_OFFICE or k.code in rec.escalated


def queue_key(rec):
    """한 건을 해결해 보류에서 빠져도 앞뒤 거래처의 순서가 바뀌지 않는다."""
    ref = rec.row_source
    return (rec.workplace or "", rec.period or "", rec.file, getattr(ref, "page", None) or 0, getattr(ref, "sheet", None) or "",
            getattr(ref, "row", None) or 0, rec.record_id)


def review_queue(records, pending, office=False):
    """직원별 검토가 가능한 보류 건. 파일 두 개의 범위 선택은 거래처 목록에서 먼저 처리한다."""
    rows = [r for r in records if r.status == Status.REVIEW and (r.workplace, r.period) not in pending
            and (not office or any(needs_office(r, q) for q in r.questions))]
    return sorted(rows, key=queue_key)


def clients(results, locked, log, repeated=(), *, history_issue=False, pending=None):
    """세무대리인이 확인할 거래처를 먼저 정렬하고 발송과 보류를 따로 집계한다."""
    grouped = defaultdict(list)
    done = delivery.completed(log)
    for key, result in results.items():
        for r in result.records:
            grouped[r.workplace, r.period or "미상"].append((key, r))
    rows = []
    for (wp, period), entries in grouped.items():
        scope = (pending or {}).get((wp, period))
        active = [r for _, r in entries if r.status != Status.EXCLUDED]
        dates = sorted({r.pay_date for r in active if r.pay_date})
        held = [r for _, r in entries if r.status == Status.REVIEW]
        confirmed = [(k, r) for k, r in entries if r.status == Status.CONFIRMED]
        overlap = sum(r.record_id in repeated for _, r in entries)
        versions = {delivery.version(r) for k, r in confirmed if k not in locked and r.record_id not in repeated}
        files = sorted({r.file for _, r in entries})
        groups = topics(held)
        office = [g for g in groups if g["owner"] == review.OWNER_OFFICE]
        focus = next(iter(office or groups), None)
        draft = any(key in locked for key, _ in entries)
        ready = 0 if scope or history_issue else len(versions - done.keys())
        sent = len({delivery.version(r) for _, r in confirmed} & done.keys())
        # 판독이 확정되어도 발송 이력·자료 범위·중복·확정본 확인이 남은 내역은 따로 보여 준다.
        deferred = len(confirmed) - ready - sent
        reasons = []
        if deferred:
            if scope:
                reasons.append("직원 명단 비교")
            if history_issue:
                reasons.append("발송 이력 확인")
            if any(r.record_id in repeated for _, r in confirmed):
                reasons.append("중복 내역 대조")
            if any(k in locked for k, _ in confirmed):
                reasons.append("사무소 확정본 확인")
            if not reasons:
                reasons.append("같은 명세서 대조")
        state = ("check" if scope else "office" if office else "check" if held or draft or overlap or (history_issue and confirmed) else "ready" if ready
                 else "sent" if sent else "excluded")
        rows.append({"wp": wp, "period": period, "files": files, "n": len(entries),
                     "scope": scope, "dates": dates, "missing_date": sum(not r.pay_date for r in active),
                     "hold": len(held), "ready": ready, "sent": sent, "locked": draft,
                     "deferred": deferred, "defer_reason": " · ".join(reasons),
                     "office": len(office), "focus": focus, "state": state, "repeated": overlap,
                     "ins": sum(any(a.state == "확인 필요" and a.layer in ("공제검산", "유형신호", "법정하한")
                                    for a in r.audits) for _, r in entries)})
    order = ["office", "check", "ready", "sent", "excluded"]
    rows.sort(key=lambda x: (order.index(x["state"]), -x["hold"], x["wp"], x["period"]))
    counts = Counter(r["state"] for r in rows)
    counts["clients"] = len({r["wp"] for r in rows})
    counts["todo"] = counts["check"] + counts["office"]
    # 한 장부에 보류와 발송 가능한 명세서, 이미 보낸 명세서가 동시에 있을 수 있다.
    counts["with_ready"] = sum(bool(r["ready"]) for r in rows)
    counts["with_sent"] = sum(bool(r["sent"]) for r in rows)
    counts["with_deferred"] = sum(bool(r["deferred"]) for r in rows)
    return rows, counts
