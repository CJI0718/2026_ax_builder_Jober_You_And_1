"""PC·모바일 모의 발송에 공통으로 쓰는 명세서 판별과 수신처 표시."""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from typing import NamedTuple


def _digest(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def _value(a):
    if a is None or a.value is None:
        return None
    return format(a.value.normalize(), "f")


def version(rec):
    """파일명·행 번호 대신 직원 식별 근거와 실제 명세서 내용으로 판별한다."""
    e = rec.employee
    person = [e.name, e.birth, e.emp_no]
    if not (e.birth or e.emp_no):
        person.append(rec.record_id)  # 이름만으로 다른 사람을 합치지 않는다
    items = sorted((i.kind.value, i.name_std or i.name_raw, _value(i.amount), i.calc_basis or "")
                   for i in rec.items if i.amount.value)
    return _digest([rec.workplace, rec.period, rec.pay_date, person, items,
                    {k: _value(v) for k, v in rec.attendance.items()},
                    _value(rec.gross), _value(rec.deduction_total), _value(rec.net)])


def completed(log):
    return {x["version"]: x for x in log if x.get("version") and not x["result"].startswith("차단")}


def _phone(value):
    return re.sub(r"[\s-]", "", value.strip().removesuffix("(시연용)"))


def duplicate_targets(values, channel):
    """같은 명부·일괄 발송 안에서 명시한 연락처만 비교한다. 원문과 비교 키를 기록하지 않는다."""
    keys = {}
    for i, value in values.items():
        if value and value.strip():
            keys[i] = value.strip().casefold() if channel == "이메일" else _phone(value)
    counts = Counter(keys.values())
    return {i for i, key in keys.items() if key and counts[key] > 1}


def target(rec, channel, value=""):
    """수신처를 입력하지 않은 PC 시연은 가상 주소 사용. 이력에는 일부만 표시한다."""
    value = value.strip()
    token = version(rec)[:6] if not value else ""
    if channel == "이메일":
        if not value:
            return f"가상 · {token}@example.test"
        if not re.fullmatch(r"[^@\s]+@[^@\s.]+(?:\.[^@\s.]+)+", value):
            return None
        return value[:1] + "***@" + value.split("@")[1]
    if not value:
        return f"가상 · 010-****-{int(token, 16) % 10000:04d}"
    phone = _phone(value)
    if not re.fullmatch(r"010[0-9]{8}|01[16789][0-9]{7,8}", phone):
        return None
    return ("시연 · " if value.endswith("(시연용)") else "") + phone[:3] + "-****-" + phone[-4:]


def normalize_birth(value):
    from .extract import _norm_birth
    text = _norm_birth(value) or ""
    if re.fullmatch(r"(19|20)\d{6}", text):
        return f"{text[:4]}-{text[4:6]}-{text[6:]}"
    return text


class Contact(NamedTuple):
    phone: str | None
    issue: str


def _roster_links(people, roster):
    """모든 직원을 대조해 한 명에게만 연결할 수 있는 명부 행과 표시용 번호를 구한다."""
    by_name = defaultdict(list)
    for i, row in enumerate(roster):
        by_name[row.get("name")].append((i, normalize_birth(row.get("birth")), row.get("emp_no")))
    duplicates = duplicate_targets({i: row.get("phone") for i, row in enumerate(roster)}, "카카오 알림톡")
    owners = Counter()
    candidates = {}
    for rid, name, date, number in people:
        birth = normalize_birth(date)
        hits = []
        for i, other, emp_no in by_name[name]:
            if birth and other and birth != other:
                continue
            if number and emp_no:
                if number != emp_no:
                    continue
            elif not birth or birth != other:
                continue
            hits.append(i)
        candidates[rid] = hits
        owners.update(hits)
    contacts, linked = {}, {}
    for rid, hits in candidates.items():
        if not hits:
            contact = Contact(None, "명부와 불일치")
        elif len(hits) != 1 or owners[hits[0]] != 1:
            contact = Contact(None, "동명이인·사번 확인")
        elif hits[0] in duplicates:
            contact = Contact(None, "같은 번호 중복")
        else:
            number = (roster[hits[0]].get("phone") or "").strip()
            phone = target(None, "카카오 알림톡", number) if number else None
            contact = Contact(phone, "" if phone else "번호 확인 필요")
        contacts[rid] = contact
        if contact.phone:
            linked[rid] = hits[0]
    return contacts, linked


def roster_contacts(records, roster):
    """한 달 전체를 대조한다. 명부 한 행이나 번호를 여러 명에게 연결하지 않는다."""
    people = [(r.record_id, r.employee.name, r.employee.birth, r.employee.emp_no) for r in records]
    return _roster_links(people, roster)[0]


def matched_rows(people, roster):
    linked = _roster_links(((i, *person) for i, person in enumerate(people)), roster)[1]
    return {i: roster[j] for i, j in linked.items()}


def roster_phone(rec, roster):
    """단일 명세서의 명부 일치 확인. 일괄 발송은 전체를 roster_contacts로 확인한다."""
    return roster_contacts([rec], roster)[rec.record_id].phone


def read_roster(path, *, workplace=None, period=None):
    """표의 출처를 확인한 뒤 PC 대조에 필요한 필드만 반환한다."""
    from .roster import read_table
    rows, _ = read_table(path, workplace, period, strict=True)
    return [{k: row[k] or "" for k in ("name", "birth", "emp_no", "phone")} for row in rows]
