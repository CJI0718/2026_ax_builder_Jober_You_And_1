"""직원 명단 파일(엑셀·csv 등)에서 이름·생년월일·휴대폰을 읽어 급여대장 직원에게 잇는다.

원칙
- 번호는 명단 파일 칸에서만 읽는다 (지어내지 않음). 칸 위치(파일·시트·행)를 출처로 남긴다.
- 이름만 같다고 같은 사람으로 묶지 않는다: 급여대장에 같은 이름이 둘이면 생년월일(또는 사번)이 맞는 줄만 잇는다.
  생년월일이 양쪽에 다 있는데 다르면 다른 사람으로 본다.
- 휴대폰 꼴(010·011·016~019, 10~11자리)이 아니면 넣지 않고 따로 알린다.
"""
from __future__ import annotations

import datetime as dt
import re

from jober_payroll import grid as G
from jober_payroll.headers import secondary_qualifier

NAME_KEYS = ("성명", "이름", "직원명", "사원명", "근로자명", "근로자", "성 명", "name")
PHONE_KEYS = ("휴대폰", "핸드폰", "휴대전화", "휴대 전화", "전화", "연락처", "hp", "h.p", "mobile", "phone", "tel")
BIRTH_KEYS = ("생년월일", "생일", "주민등록번호", "주민번호", "birth", "dob")
ID_KEYS = ("사번", "사원번호", "직원번호", "emp")
SKIP_NAMES = ("합계", "소계", "총계", "계", "합 계", "예시", "작성자", "비고")
PHONE_RE = re.compile(r"^010\d{8}$|^01[16789]\d{7,8}$")      # 010은 11자리만, 옛 번호(011·016~019)는 10~11자리
NAME_RE = re.compile(r"^[가-힣]{2,5}$|^[A-Za-z][A-Za-z .'-]{1,30}$")


def norm_phone(v):
    """'010-1234-5678'·'01012345678'·엑셀 숫자 1012345678(앞 0 빠짐) → '010-1234-5678'. 휴대폰 꼴이 아니면 None."""
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    d = re.sub(r"[\s.()-]", "", str(v))
    if len(d) in (9, 10) and d.startswith("1") and not isinstance(v, str) or re.fullmatch(r"10\d{8}", d):   # 엑셀이 앞자리 0을 지운 경우
        d = "0" + d
    if not PHONE_RE.match(d):
        return None
    return f"{d[:3]}-{d[3:-4]}-{d[-4:]}"


def norm_birth(v):
    """생년월일 → 'YYYY-MM-DD'. 6자리(YYMMDD)·8자리·주민번호 앞자리(뒤 첫 숫자로 세기 판단)·날짜 칸. 못 읽으면 ''."""
    if v is None or v == "":
        return ""
    if isinstance(v, (dt.date, dt.datetime)):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).strip()
    m = re.fullmatch(r"(\d{6})\s*-\s*(\d)[\d*xX]*", s)            # 주민번호 971130-1****** → 뒤 첫 숫자로 1900/2000년대
    if m:
        yy, mm, dd = m.group(1)[:2], m.group(1)[2:4], m.group(1)[4:]
        cent = 1900 if m.group(2) in "1256" else 2000 if m.group(2) in "3478" else None
        return f"{cent + int(yy)}-{mm}-{dd}" if cent else ""
    d = re.sub(r"\D", "", s)
    if len(d) == 8 and d[:2] in ("19", "20"):
        return f"{d[:4]}-{d[4:6]}-{d[6:]}"
    if len(d) == 6 and not re.search(r"\D\d{4}$", s):
        yy = int(d[:2])
        cent = 2000 if yy <= dt.date.today().year % 100 else 1900
        return f"{cent + yy}-{d[2:4]}-{d[4:]}"
    m = re.fullmatch(r"(\d{2,4})[.\-/ ]\s*(\d{1,2})[.\-/ ]\s*(\d{1,2})\.?", s)
    if m:
        y = int(m.group(1))
        if y < 100:
            y += 2000 if y <= dt.date.today().year % 100 else 1900
        return f"{y:04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return ""


def _text(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _key(s):
    return re.sub(r"\s", "", s).lower()


def _find_header(g):
    """앞 15줄에서 이름·휴대폰 머리글이 같이 있는 줄. {역할: 열}."""
    for r in range(1, min(g.nrows, 15) + 1):
        if r in g.hidden_rows:
            continue
        cols = {}
        ignored = duplicate = False
        for c, v in g.row_values(r):
            if c in g.hidden_cols:
                continue
            t = _key(_text(v))
            if not t or len(t) > 12:
                continue
            if t in ("사업장", "사업장명", "회사명", "회사"):
                if "wp" in cols:
                    duplicate = True
                cols["wp"] = c
                continue
            for role, keys in (("name", NAME_KEYS), ("phone", PHONE_KEYS), ("birth", BIRTH_KEYS), ("id", ID_KEYS)):
                if any(_key(k) in t for k in keys):
                    if (secondary_qualifier(t) or re.search(r"(?:\(구\)|^구사|^옛)", t)
                            or role == "phone" and any(x in t for x in ("회사", "팩스", "fax"))):
                        ignored = True
                        break
                    if role in cols:
                        duplicate = True
                    cols[role] = c
                    break
        if "name" in cols and "phone" in cols:
            return r, {} if duplicate else cols
        if ignored and ("name" in cols or "phone" in cols):
            return r, {}
    return None, None


def _guess_cols(g):
    """머리글이 없는 명단: 휴대폰 꼴 칸이 가장 많은 열, 그 줄에서 이름 꼴 칸, 생년월일 꼴 칸."""
    count = {}
    for r in range(1, g.nrows + 1):
        for c, v in g.row_values(r):
            if r not in g.hidden_rows and c not in g.hidden_cols and norm_phone(v):
                count[c] = count.get(c, 0) + 1
    if len(count) != 1:
        return None
    pc = max(count, key=count.get)
    names, births = {}, {}
    for r in range(1, g.nrows + 1):
        if r in g.hidden_rows or not norm_phone(g.get(r, pc)):
            continue
        for c, v in g.row_values(r):
            if c == pc or c in g.hidden_cols:
                continue
            t = _text(v)
            if NAME_RE.match(t) and t not in SKIP_NAMES:
                names[c] = names.get(c, 0) + 1
            elif norm_birth(v):
                births[c] = births.get(c, 0) + 1
    if len(names) != 1 or len(births) > 1:
        return None
    cols = {"phone": pc, "name": max(names, key=names.get)}
    if births:
        cols["birth"] = max(births, key=births.get)
    return cols


def read(path, workplace=None):
    """명단 파일 → ([{name, birth, emp_no, phone, raw_phone, src}], 안내 문장). 읽을 표가 없으면 ([], 이유)."""
    try:
        grids = G.load(path)
    except Exception as e:                      # 파일이 깨졌거나 형식 밖
        return [], f"파일을 열지 못했어요 ({type(e).__name__})."
    for g in grids:
        if g.hidden_sheet:
            continue
        hr, cols = _find_header(g)
        start = (hr or 0) + 1
        if cols is None:
            cols = _guess_cols(g)
            start = 1
        if not cols:
            continue
        rows = []
        for r in range(start, g.nrows + 1):
            if r in g.hidden_rows:
                continue
            name = _text(g.get(r, cols["name"]))
            if not name or name in SKIP_NAMES or _key(name) in [_key(k) for k in NAME_KEYS] or not NAME_RE.match(name):
                continue
            if workplace and "wp" in cols and _text(g.get(r, cols["wp"])) != workplace:
                return [], f"{r}행의 회사명이 달라요. 현재 회사의 직원 명단만 선택해 주세요."
            raw = g.get(r, cols["phone"])
            rows.append({"name": name, "birth": norm_birth(g.get(r, cols["birth"])) if "birth" in cols else "",
                         "emp_no": _text(g.get(r, cols["id"])) if "id" in cols else "",
                         "phone": norm_phone(raw), "raw_phone": _text(raw),
                         "src": f"{g.file} · {g.sheet} {r}행" if g.sheet else f"{g.file} {r}행"})
        if rows:
            how = "머리글로" if hr else "머리글이 없어 칸 모양으로"
            return rows, f"{len(rows)}줄을 읽었어요 ({how} 이름·휴대폰{'·생년월일' if 'birth' in cols else ''} 칸을 찾음)."
    return [], "이름과 휴대폰 번호가 같이 있는 표를 찾지 못했어요. 머리글에 ‘이름(성명)’과 ‘휴대폰(연락처)’이 있으면 잘 읽혀요."


def match(people, rows):
    """급여대장 직원 [(name, birth, emp_no)] ↔ 명단 줄. 결과: {(name, birth): 명단 줄}, 그리고 알림 목록들."""
    hit, no_phone, ambiguous, bad_phone, diff_birth = {}, [], [], [], []
    by_name = {}
    for x in rows:
        by_name.setdefault(x["name"], []).append(x)
    pay_names = {}
    for n, b, e in people:
        pay_names[n] = pay_names.get(n, 0) + 1
    used = set()
    for n, b, e in people:
        cands = by_name.get(n, [])
        b = b or ""
        bn = norm_birth(b) or b
        if not cands:
            no_phone.append(n)
            continue
        exact = [x for x in cands if (bn and x["birth"] == bn) or (e and x["emp_no"] and x["emp_no"] == e)]
        if len(exact) == 1:
            pick = exact[0]
        elif exact or pay_names[n] > 1:        # 같은 이름이 여럿 — 생년월일·사번이 한 줄로 딱 맞아야만
            ambiguous.append(n)
            continue
        else:
            loose = [x for x in cands if not (bn and x["birth"])]       # 어느 한쪽에 생년월일이 없음
            if len(loose) == 1:
                pick = loose[0]
            elif loose:
                ambiguous.append(n)
                continue
            else:                               # 양쪽 다 생년월일이 있는데 다름 → 다른 사람
                diff_birth.append(f"{n}(급여대장 {bn}, 명단 {', '.join(x['birth'] for x in cands)})")
                continue
        used.add(id(pick))
        if not pick["phone"]:
            bad_phone.append(f"{n}({pick['raw_phone'] or '빈칸'})")
            continue
        hit[(n, b)] = pick
    extra = sorted({x["name"] for x in rows if id(x) not in used and x["name"] not in pay_names})
    return hit, {"no_phone": no_phone, "ambiguous": sorted(set(ambiguous)), "bad_phone": bad_phone,
                 "diff_birth": diff_birth, "extra": extra}
