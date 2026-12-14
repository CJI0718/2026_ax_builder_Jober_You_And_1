"""직원 명부의 본인 연락처를 읽는다. PC와 모바일에서 동일한 출처와 범위 검사를 거친다."""
from __future__ import annotations

import datetime as dt
import re
import unicodedata

from . import grid
from .extract import _norm_birth
from .headers import secondary_qualifier
from .normalize import valid_birth


def _text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).strip()


def norm_phone(value):
    """숫자형 엑셀에서 맨 앞 0이 빠진 경우와 구분 기호만 복원한다."""
    d = re.sub(r"[\s.()-]", "", _text(value))
    if re.fullmatch(r"10[0-9]{8}", d) or (
            not isinstance(value, str) and re.fullmatch(r"1[16789][0-9]{7,8}", d)):
        d = "0" + d
    if not re.fullmatch(r"010[0-9]{8}|01[16789][0-9]{7,8}", d):
        return None
    return f"{d[:3]}-{d[3:-4]}-{d[-4:]}"


def norm_birth(value):
    """날짜를 먼저 해석한다. 1991.2.3을 6자리 YYMMDD로 잘못 읽지 않는다."""
    s = _text(value)
    if not s:
        return ""
    if isinstance(value, (dt.date, dt.datetime)):
        result = value.strftime("%Y-%m-%d")
    elif m := re.fullmatch(r"([0-9]{6})\s*-\s*([1-8])(?:[0-9*xX]{6})?", s):
        century = "19" if m[2] in "1256" else "20"
        result = _norm_birth(century + m[1])
    elif m := re.fullmatch(r"([0-9]{2}|[0-9]{4})[.\-/ ]\s*([0-9]{1,2})[.\-/ ]\s*([0-9]{1,2})\.?", s):
        result = _norm_birth(f"{m[1]}-{int(m[2]):02}-{int(m[3]):02}")
    else:
        result = _norm_birth(s)
    return result if valid_birth(result or "") else ""


def _key(value):
    return re.sub(r"[\s·:：_()（）\[\]./\u200b\u2060\ufeff-]", "",
                  unicodedata.normalize("NFKC", _text(value))).lower()


# 괄호를 통째로 지우면 '휴대폰(보호자)'도 본인 번호가 된다. 의미가 분명한 별칭만 받는다.
_KEYS = {
    "name": ("성명", "이름", "직원명", "사원명", "근로자명", "근로자", "성함", "name", "employeename", "fullname"),
    "phone": ("휴대폰", "핸드폰", "휴대전화", "전화", "연락처", "hp", "mobile", "phone", "tel",
              "휴대폰번호", "핸드폰번호", "휴대전화번호", "전화번호", "알림톡번호", "개인연락처", "개인휴대폰",
              "휴대폰연락처", "휴대폰번호숫자만", "mobilephone", "mobilenumber", "cellphone",
              "phonenumber", "mobilephonenumber"),
    "birth": ("생년월일", "생일", "주민등록번호", "주민번호", "birth", "dob", "dateofbirth", "birthdate",
              "생년월일yyyymmdd", "생년월일yymmdd", "생년월일8자리", "생년월일6자리", "주민번호앞6자리"),
    "emp_no": ("사번", "사원번호", "직원번호", "사원코드", "직원코드", "emp", "empno", "employeeid", "empid"),
    "wp": ("사업장명", "사업장", "회사명", "회사", "근무처", "직장명", "company", "workplace"),
    "period": ("귀속월", "급여귀속월", "급여월", "지급대상월", "귀속년월", "급여년월", "period", "payrollmonth"),
}
_ROLES = {k: role for role, keys in _KEYS.items() for k in keys}
_OTHER = re.compile(r"비상|응급|부모|모친|부친|지인|회사전화|사무실|근무지|예비|보조|추가|퇴사|전월|지난달|"
                    r"가족|과년도|백업|과거|구명부|old|prev|backup|emergency|guardian|parent")
_NAME = re.compile(r"[가-힣]{2,7}|[A-Za-z][A-Za-z .'-]{1,40}")
_SKIP = {"합계", "소계", "총계", "계", "예시", "작성자", "비고"}


def _role(text):
    if text in _ROLES:
        return _ROLES[text]
    own = re.sub(r"^(?:직원|사원|근로자|본인)|(?:필수|본인|선택)$", "", text)
    return _ROLES.get(own)


def _other(text):
    return secondary_qualifier(text) or bool(_OTHER.search(text))


def _header(g):
    """헤더가 있으나 참조용·중복 열뿐인 표는 머리글 없는 표로 재해석하지 않는다."""
    for r in range(1, min(g.nrows, 16) + 1):
        if r in g.hidden_rows:
            continue
        columns = {}
        duplicate = False
        upper = []
        if r > 1 and r - 1 not in g.hidden_rows:
            upper = [(col, _key(v)) for col, v in g.row_values(r - 1) if col not in g.hidden_cols]
        for col, value in g.row_values(r):
            if col in g.hidden_cols or g.cell(r, col).strike:
                continue
            role = _role(_key(value))
            if not role:
                continue
            if role in ("name", "birth", "emp_no", "phone") and upper:
                # 병합한 상위 머리글은 다음 머리글이 나오기 전까지 왼쪽 첫 칸에만 값이 있다.
                parent = next((t for c, t in reversed(upper) if c <= col), "")
                if parent and _other(parent):
                    continue
            if role in columns:
                duplicate = True
            columns[role] = col
        if "name" in columns and "phone" in columns:
            if duplicate:
                raise ValueError("같은 종류의 열이 둘 이상이에요. 현재 직원 정보만 한 열씩 남겨 주세요.")
            return r, columns
        if len(columns) >= 2 and ("name" in columns or "phone" in columns):
            return r, {}
    return 0, {}


def _guess(g):
    """머리글 없는 단일 표라면 모든 값이 같은 역할을 가리킬 때만 사용한다."""
    candidates = {}
    for r in range(1, g.nrows + 1):
        if r in g.hidden_rows:
            continue
        for col, v in g.row_values(r):
            if col in g.hidden_cols:
                continue
            role = "phone" if norm_phone(v) else "birth" if norm_birth(v) else "name" if _NAME.fullmatch(_text(v)) else ""
            if not role or role != candidates.setdefault(col, role):
                return {}
    roles = {role: col for col, role in candidates.items()}
    if len(roles) != len(candidates) or not {"phone", "name"} <= roles.keys():
        return {}
    return roles


def _rows(g, hr, cols, workplace, period):
    rows = []
    for r in range(hr + 1, g.nrows + 1):
        if r in g.hidden_rows:
            continue
        values = {k: g.get(r, c) for k, c in cols.items()}
        name = _text(values["name"])
        if not name or _key(name) in _SKIP:
            continue
        if _role(_key(name)) == "name":
            if _role(_key(values["phone"])) == "phone" and all(
                    _role(_key(values[k])) == k for k in cols):
                continue
            break  # 같은 시트 아래쪽에 다른 종류의 연락망이 이어지는 경우
        for key, expected, label in (("wp", workplace, "사업장"), ("period", period, "귀속월")):
            if expected and key in values and _text(values[key]) != expected:
                raise ValueError(f"명부의 {r}행 {label}이 맞지 않거나 비어 있어요. 선택한 {label}만 남겨 주세요.")
        raw_birth = values.get("birth")
        birth = norm_birth(raw_birth)
        # 사번이 같아도 손상된 생년월일이나 수식 결과를 빈칸처럼 취급하지 않는다.
        invalid = (_text(raw_birth) and not valid_birth(birth, period)) or any(
            (r, c) in g.uncached or (cell := g.cell(r, c)) and (cell.strike or cell.formula)
            for c in cols.values())
        raw = values["phone"]
        rows.append(dict(name=name, birth=birth, emp_no=_text(values.get("emp_no")),
                         phone=None if invalid else norm_phone(raw), raw_phone=_text(raw),
                         src=f"{g.file} · {g.sheet} {r}행" if g.sheet else f"{g.file} {r}행"))
    return rows


def read_table(path, workplace=None, period=None, *, strict=False):
    candidates = []
    for g in grid.load(path):
        if g.hidden_sheet or _other(_key(g.sheet)):
            continue
        hr, cols = _header(g)
        if not hr:
            cols = _guess(g)
        if not cols or (strict and not ({"birth", "emp_no"} & cols.keys())):
            continue
        rows = _rows(g, hr, cols, workplace, period)
        if rows:
            candidates.append((hr, rows))
    if len(candidates) > 1:
        raise ValueError("직원 명부가 여러 시트에 있어요. 현재 명부 시트 한 장만 선택해 주세요.")
    if not candidates:
        raise ValueError("첫 시트에서 본인 이름과 휴대폰이 있는 명부를 찾지 못했어요. "
                         "이름·생년월일 또는 사번·휴대폰이 있는 현재 직원 명부를 올려 주세요.")
    hr, rows = candidates[0]
    how = "머리글로" if hr else "머리글이 없어 칸 모양으로"
    return rows, f"{len(rows)}줄을 읽었어요 ({how} 이름과 휴대폰 칸을 찾음)."
