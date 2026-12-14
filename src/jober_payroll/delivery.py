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
    if not re.fullmatch(r"01[016789][0-9]{7,8}", phone):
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
    """첫 시트 명부를 미리보기용으로 읽는다. 급여대장 엔진·AI에 전송하지 않는다."""
    from .grid import load
    from .headers import norm, secondary_qualifier
    g = next((sheet for sheet in load(path) if not sheet.hidden_sheet), None)
    if g is None:
        raise ValueError("직원 명부 시트를 표시하고 다시 올려 주세요.")
    aliases = {"name": ("성명", "이름", "직원명", "사원명"), "emp_no": ("사번", "사원번호", "사원코드"),
               "birth": ("생년월일", "생일"), "phone": ("휴대폰", "휴대폰번호", "휴대전화", "휴대전화번호", "전화번호", "연락처")}
    scope = {}
    if workplace:
        aliases["workplace"] = ("사업장명", "사업장", "회사명", "회사")
        scope["workplace"] = (workplace, "사업장")
    if period:
        aliases["period"] = ("귀속월", "급여귀속월")
        scope["period"] = (period, "귀속월")
    def usable(label, names):
        if norm(label) not in names:
            return False
        # norm()은 괄호를 지우므로 '연락처(비상)'까지 본인 번호가 될 수 있다.
        raw = re.sub(r"[\s·:：_()（）\[\]./\u200b\u2060\ufeff-]", "", str(label)).lower()
        return not any(secondary_qualifier(raw[len(name):]) for name in names if raw.startswith(name))

    for row in range(1, min(g.nrows, 12) + 1):
        if row in g.hidden_rows:
            continue
        cols = {key: [c for c, v in g.row_values(row) if c not in g.hidden_cols and usable(v, names)]
                for key, names in aliases.items()}
        if not (cols["name"] and cols["phone"] and (cols["birth"] or cols["emp_no"])):
            continue
        if any(len(ids) > 1 for ids in cols.values()):
            raise ValueError("같은 종류의 열이 둘 이상이에요. 이름·생년월일·사번·휴대폰을 각각 한 열만 남겨 주세요.")
        rows = []
        for r in range(row + 1, g.nrows + 1):
            if r in g.hidden_rows:
                continue
            item = {key: str(g.get(r, ids[0]) or "").strip() if ids else "" for key, ids in cols.items()}
            if not item["name"]:
                continue
            for key, (expected, label) in scope.items():
                value = item.pop(key)
                if cols[key] and value != expected:
                    raise ValueError(f"명부의 {r}행 {label}이 맞지 않거나 비어 있어요. 선택한 {label}만 남겨 주세요.")
            if cols["birth"]:
                item["birth"] = normalize_birth(g.get(r, cols["birth"][0]))
            rows.append(item)
        if rows:
            return rows
    raise ValueError("첫 시트에서 이름·휴대폰과 생년월일 또는 사번이 있는 명부를 찾지 못했어요.")
