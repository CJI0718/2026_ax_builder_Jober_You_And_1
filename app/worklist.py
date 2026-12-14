"""인식 결과를 거래처·귀속월과 담당자별로 묶는다. 레코드의 판정은 바꾸지 않는다."""
from collections import Counter, defaultdict
import re

from jober_payroll import delivery, review
from jober_payroll.schema import Status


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


def clients(results, locked, log):
    """세무대리인이 확인할 거래처를 먼저 정렬하고 발송과 보류를 따로 집계한다."""
    grouped = defaultdict(list)
    done = delivery.completed(log)
    for key, result in results.items():
        for r in result.records:
            grouped[r.workplace, r.period or "미상"].append((key, r))
    rows = []
    for (wp, period), entries in grouped.items():
        held = [r for _, r in entries if r.status == Status.REVIEW]
        confirmed = [(k, r) for k, r in entries if r.status == Status.CONFIRMED]
        versions = {delivery.version(r) for k, r in confirmed if k not in locked}
        files = sorted({r.file for _, r in entries})
        groups = topics(held)
        office = [g for g in groups if g["owner"] == review.OWNER_OFFICE]
        focus = next(iter(office or groups), None)
        draft = any(key in locked for key, _ in entries)
        ready = len(versions - done.keys())
        sent = sum(delivery.version(r) in done for _, r in confirmed)
        state = ("office" if office else "check" if held or draft else "ready" if ready
                 else "sent" if sent else "excluded")
        rows.append({"wp": wp, "period": period, "files": files, "n": len(entries),
                     "hold": len(held), "ready": ready, "sent": sent, "locked": draft,
                     "office": len(office), "focus": focus, "state": state,
                     "ins": sum(any(a.state == "확인 필요" and a.layer in ("공제검산", "유형신호", "법정하한")
                                    for a in r.audits) for _, r in entries)})
    order = ["office", "check", "ready", "sent", "excluded"]
    rows.sort(key=lambda x: (order.index(x["state"]), -x["hold"], x["wp"], x["period"]))
    counts = Counter(r["state"] for r in rows)
    counts["clients"] = len({r["wp"] for r in rows})
    counts["todo"] = counts["check"] + counts["office"]
    return rows, counts
