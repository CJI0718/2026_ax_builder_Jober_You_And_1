"""PC·모바일 모의 발송에 공통으로 쓰는 명세서 판별과 수신처 표시."""
from __future__ import annotations

import hashlib
import json
import re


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
    phone = re.sub(r"[\s-]", "", value.removesuffix("(시연용)"))
    if not re.fullmatch(r"01[016789]\d{7,8}", phone):
        return None
    return ("시연 · " if value.endswith("(시연용)") else "") + phone[:3] + "-****-" + phone[-4:]


def normalize_birth(value):
    from .extract import _norm_birth
    text = _norm_birth(value) or ""
    if re.fullmatch(r"(19|20)\d{6}", text):
        return f"{text[:4]}-{text[4:6]}-{text[6:]}"
    return text


def roster_phone(rec, roster):
    """이름 외에 생년월일이나 사번이 일치하는 명부 한 줄만 사용한다."""
    e = rec.employee
    def match(entry):
        if e.name != entry.get("name"):
            return False
        birth = normalize_birth(entry.get("birth"))
        if birth and e.birth and birth != normalize_birth(e.birth):
            return False
        if entry.get("emp_no") and e.emp_no:
            return entry["emp_no"] == e.emp_no
        return bool(e.birth and birth == normalize_birth(e.birth))

    matches = [x for x in roster if match(x)]
    if len(matches) != 1 or not matches[0].get("phone", "").strip():
        return None
    return target(rec, "카카오 알림톡", matches[0]["phone"])


def read_roster(path):
    """첫 시트 명부를 미리보기용으로 읽는다. 급여대장 엔진·AI에 전송하지 않는다."""
    from .grid import load
    from .headers import norm
    g = next((sheet for sheet in load(path) if not sheet.hidden_sheet), None)
    if g is None:
        raise ValueError("직원 명부 시트를 표시하고 다시 올려 주세요.")
    aliases = {"name": ("성명", "이름", "직원명", "사원명"), "emp_no": ("사번", "사원번호", "사원코드"),
               "birth": ("생년월일", "생일"), "phone": ("휴대폰", "휴대폰번호", "휴대전화", "휴대전화번호", "전화번호", "연락처")}
    for row in range(1, min(g.nrows, 12) + 1):
        if row in g.hidden_rows:
            continue
        cols = {key: [c for c, v in g.row_values(row) if c not in g.hidden_cols and norm(v) in names]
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
            if cols["birth"]:
                item["birth"] = normalize_birth(g.get(r, cols["birth"][0]))
            rows.append(item)
        if rows:
            return rows
    raise ValueError("첫 시트에서 이름·휴대폰과 생년월일 또는 사번이 있는 명부를 찾지 못했어요.")
