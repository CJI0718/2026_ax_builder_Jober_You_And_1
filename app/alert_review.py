"""같은 종류의 알림이 반복되어도 사용자가 확인한 근거만 다음 표시로 넘긴다."""
from collections import Counter
import hashlib
import json


def digest(parts):
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def combine(previous, current):
    """문구·직원·금액 등이 달라진 알림에 이전 회신이나 확인을 붙이지 않는다."""
    def evidence(x):
        return digest([x.get(k) for k in ("code", "title", "detail", "kind", "rid", "roster", "event")])

    known = {evidence(x): x for x in previous}
    old_counts = Counter(evidence(x) for x in previous)
    new_counts = Counter(evidence(x) for x in current)
    fresh = []
    for item in current:
        key = evidence(item)
        if old_counts[key] == new_counts[key] == 1:
            for field in ("state", "merged", "asked_at", "to", "resolved"):
                if field in known[key]:
                    item[field] = known[key][field]
        else:
            fresh.append(item)
        item.setdefault("state", "new")
    return fresh
