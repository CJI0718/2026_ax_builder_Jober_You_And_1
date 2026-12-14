"""급여대장 이전 판과 수정본의 직원·명세서 내용 비교. 현재 두 파일 안에서만 짝을 찾는다."""
from collections import Counter, defaultdict

from jober_payroll import comparison, delivery
from jober_payroll.schema import Employee, Status


def index(rows):
    """중복 키도 빠짐없이 보관한다. 임시 순번은 같은 판의 구분에만 사용한다."""
    out = {}
    for i, rec in enumerate(rows):
        emp = rec.employee
        key = f"{emp.name}|{emp.birth or emp.emp_no or ''}"
        if key in out:
            key = f"{key}|행{i}"
        while key in out:
            key += "+"
        out[key] = rec
    return out


def align(old, new, wp, period):
    """양방향에서 유일해야 대응한다. 이름만 있는 1:1 후보는 대조 화면 참고용이다."""
    groups = defaultdict(list)
    before = Counter()
    for key, rec in new.items():
        groups[rec.employee.name].append(key)
    links, loose, incoming = {}, {}, Counter()
    for key, x in old.items():
        workplace, name, birth, emp_no = x["identity"]
        if workplace != wp:
            continue
        before[name] += 1
        prev = Employee(name, birth, emp_no)
        matches = defaultdict(list)
        for candidate in groups[name]:
            relation = comparison.identity_fields(prev, new[candidate].employee, period)
            matches[relation].append(candidate)
        incoming.update(matches["same"])
        if len(matches["same"]) == 1:
            links[key] = matches["same"][0]
        elif len(groups[name]) == 1 and matches["unknown"]:
            loose[key] = matches["unknown"][0]
    # 하나의 새 행에 대응할 수 있는 이전 행이 둘 이상이면 행 순서로 정하지 않는다.
    paired, soft = {}, []
    for key, x in old.items():
        if key in links and incoming[links[key]] == 1:
            paired[links[key]] = x
        elif key in loose and before[x["name"]] == 1:
            paired[loose[key]] = dict(x, soft=True)
            soft.append(loose[key])
        else:
            orphan = key
            while orphan in new or orphan in paired:
                orphan += "|이전"
            paired[orphan] = x
    return paired, soft


def details(rec):
    values = {"지급일": rec.pay_date or "미상"}
    values.update({f"근태 · {name}": format(a.value.normalize(), "f") if a.value is not None else "없음"
                   for name, a in rec.attendance.items()})
    for item in rec.items:
        if item.calc_basis and item.amount.value:
            values["계산방법 · " + (item.name_std or item.name_raw)] = item.calc_basis
    return values


def changes(key, before, rec):
    old = before[key].get("details", {})
    now = details(rec)
    return [dict(key=key, rid=rec.record_id, name=rec.employee.name, label=label,
                 old=old.get(label, "없음"), new=now.get(label, "없음"))
            for label in sorted(old.keys() | now.keys()) if old.get(label) != now.get(label)]


def targets(new, old, done):
    """직전 수정본의 변화와 실제 발송한 명세서와의 차이는 별개다."""
    return sorted(k for k, r in new.items() if k in old and not old[k].get("soft")
                  and delivery.version(r) not in done and r.status != Status.EXCLUDED)
