"""완결된 회사별 급여대장의 월간 차이를 설명한다. 검산 결과나 발송 대상을 변경하지 않는다."""
from __future__ import annotations

from collections import Counter, defaultdict
import datetime as dt
from decimal import Decimal
import re

from jober_payroll.comparison import identity
from jober_payroll.schema import Status


def previous(period):
    if not re.fullmatch(r"(?:19|20)[0-9]{2}-(?:0[1-9]|1[0-2])", period or ""):
        return None
    return (dt.date.fromisoformat(period + "-01") - dt.timedelta(days=1)).isoformat()[:7]


def _people(rows):
    by_name = defaultdict(list)
    for r in rows:
        by_name[r.employee.name].append(r)
    return by_name


def _counterpart(person, others):
    """다른 동명이인과 식별 충돌이 있으면 같은 사람 하나가 보여도 보류한다."""
    matches = []
    for r in others.get(person.employee.name, ()):
        result = identity(person, r)
        if result in ("unknown", "conflict"):
            return None
        if result == "same":
            matches.append(r)
    return matches[0] if len(matches) == 1 else None


def _pairs(first, second):
    left, right = _people(first), _people(second)
    for a in first:
        b = _counterpart(a, right)
        if b and _counterpart(b, left) is a:
            yield a, b


def _pay(rec):
    """여러 칸으로 나뉜 같은 수당은 더한다. 미분류·미확인·마이너스 항목은 단정하지 않는다."""
    totals = defaultdict(Decimal)
    for i in rec.pay_items():
        value = i.amount.value
        if not i.name_std or value is None or value < 0 or i.synthetic:
            return None
        totals[i.name_std] += value
    return totals or None


def _valid(rows, wp, period):
    return bool(rows) and all(r.workplace == wp and r.period == period and r.status == Status.CONFIRMED
                              and all(v and v.value is not None for v in (r.gross, r.deduction_total, r.net))
                              for r in rows)


def compare(wp, period, current, prior, older=()):
    """세 달 모두 일치하는 사람에게만 과거 두 달의 반복 지급과 이번 달 내역을 대조한다."""
    prev = previous(period)
    if not wp or not prev or not _valid(current, wp, period) or not _valid(prior, wp, prev):
        return None
    oldest = previous(prev)
    baseline = _valid(older, wp, oldest)
    rows = []
    for label, key in [("지급총액", "gross"), ("공제총액", "deduction_total"), ("실지급액", "net")]:
        a, b = (sum(getattr(r, key).value for r in group) for group in (prior, current))
        rows.append(dict(label=label, before=a, after=b, delta=b-a))

    pairs = list(_pairs(current, prior))
    net = sum((a.net.value - b.net.value for a, b in pairs), Decimal(0))
    changes = []
    compared = 0
    if baseline:
        names = Counter(r.employee.name for r in current)
        by_prior = {id(b): c for b, c in _pairs(prior, older)}
        by_now = {id(a): c for a, c in _pairs(current, older)}
        for a, b in pairs:
            c = by_prior.get(id(b))
            if c is None or c is not by_now.get(id(a)):
                continue
            now, last, first = (_pay(r) for r in (a, b, c))
            if not now or not last or not first:
                continue
            compared += 1
            for item, amount in last.items():
                if amount > 0 and amount == first.get(item) and not now.get(item):
                    changes.append(dict(person=a.employee, namesake=names[a.employee.name] > 1,
                                        item=item, amount=amount, current=a.record_id,
                                        prior=b.record_id, older=c.record_id))
    changes.sort(key=lambda d: (-d["amount"], d["person"].name, d["item"]))
    return dict(period=period, previous=prev, older=oldest, rows=rows, people=len(current),
                last_people=len(prior), paired=len(pairs), paired_delta=net, compared=compared, changes=changes)
