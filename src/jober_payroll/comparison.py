"""장부를 대조할 때 직원 식별 근거와 행별 금액을 별도로 검사한다."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass

from .normalize import valid_birth


def group_key(rec):
    return rec.workplace, rec.period, rec.employee.name


def identity(left, right):
    """같은 회사·귀속월·성명 안에서만 호출. 식별 근거가 없으면 동일인으로 단정하지 않는다."""
    return identity_fields(left.employee, right.employee, left.period, right.period)


def identity_fields(a, b, period, other_period=None):
    """파일 비교와 이전 판의 직원 비교에서 같은 식별 기준을 사용한다."""
    checks = []
    if a.birth and b.birth:
        if not valid_birth(a.birth, period) or not valid_birth(b.birth, other_period or period):
            return "conflict"
        checks.append(a.birth == b.birth)
    if a.emp_no and b.emp_no:
        checks.append(a.emp_no == b.emp_no)
    if not checks:
        return "unknown"
    if all(checks):
        return "same"
    return "conflict" if any(checks) else "different"


def items(rec):
    """0원인 열은 출력본에서 생략될 수 있다. 같은 항목의 금액이 여럿이면 횟수도 비교한다."""
    return Counter((i.kind.value, i.name_std or i.name_raw, i.amount.value)
                   for i in rec.items if i.amount.value)


def difference(a, b):
    """행 하나의 구체적인 첫 차이. 내역과 합계 모두 확인된 경우에만 빈 문자열을 돌려준다."""
    if not a.pay_date or a.pay_date != b.pay_date:
        return "지급일"
    for field, label in (("gross", "지급총액"), ("deduction_total", "공제총액"), ("net", "실지급액")):
        x, y = getattr(a, field), getattr(b, field)
        if x is None or y is None or x.value is None or x.value != y.value:
            return label
    left, right = items(a), items(b)
    if not left:
        return "지급·공제 내역"
    if left != right:
        changed = (left - right) + (right - left)
        return "지급·공제 항목 " + ", ".join(sorted({key[1] for key in changed if key[1]})[:3])
    return ""


@dataclass(frozen=True)
class Comparison:
    issue: str = ""
    unverified: int = 0

    @property
    def same(self):
        return not self.issue


def _groups(records):
    out = defaultdict(list)
    for r in records:
        out[group_key(r)].append(r)
    return out


def repeated_rows(records):
    """중복으로 발송할 수 있는 행의 양쪽을 표시한다. 이름이나 총액만으로 합치지 않는다."""
    from itertools import combinations
    from .schema import Status
    repeated = set()
    for key, rows in _groups(r for r in records if r.status != Status.EXCLUDED).items():
        if not all(key) or len(rows) < 2:
            continue
        for a, b in combinations(rows, 2):
            if identity(a, b) != "different" and not difference(a, b):
                repeated.update((a.record_id, b.record_id))
    return repeated


def compare(left, right):
    """행 순서와 무관한 전체 장부 대조. 이름만 있는 출력본은 복수 행의 금액 대조 후보로만 남긴다."""
    if not left or not right:
        return Comparison("직원 내역 없음")
    if len(left) != len(right):
        return Comparison(f"인원 {len(left)}명과 {len(right)}명")
    a, b = _groups(left), _groups(right)
    if any(not all(key) for key in [*a, *b]):
        return Comparison("사업장·귀속월·직원 이름 확인 필요")
    if {k[:2] for k in a} != {k[:2] for k in b}:
        return Comparison("사업장 또는 귀속월")
    if a.keys() != b.keys():
        return Comparison("직원 명단")
    counts = Counter(k[:2] for k in a)
    unverified = 0
    for key, rows in a.items():
        others = b[key]
        name = key[-1]
        if len(rows) != len(others):
            return Comparison(f"{name} · 동명이인 수")
        matched = set()
        for r in rows:
            links = [identity(r, o) for o in others]
            if len(rows) == 1 and links == ["unknown"] and counts[key[:2]] >= 2:
                # 원본과 출력본 전체가 같아도 직원 ID를 옮기거나 명세서 발송에 사용하지 않는다.
                unverified += 1
                pos = 0
            elif links.count("same") == 1:
                pos = links.index("same")
            else:
                return Comparison(f"{name} · 생년월일·사번 대조 필요")
            if pos in matched:
                return Comparison(f"{name} · 중복된 직원 식별 정보")
            matched.add(pos)
            issue = difference(r, others[pos])
            if issue:
                return Comparison(f"{name} · {issue}")
    return Comparison(unverified=unverified)
