"""같은 파일의 근태 보조 시트와 급여대장을 한 사람, 한 귀속월씩 대조한다 (TB-7)."""
from __future__ import annotations

from collections import defaultdict
import datetime as dt
import re

from . import headers as H
from .context import find_workplace
from .normalize import valid_birth

_MONTHS = ("월", "귀속", "귀속월", "귀속연월", "근무월", "근태월", "연월", "payperiod")
_YEAR_MONTH = re.compile(r"(?<!\d)(20\d{2})(?:\s*[-./년]\s*(\d{1,2})|(\d{2}))(?!\d)")
_TITLE_MONTH = re.compile(r"(?<!\d)(\d{1,2})\s*월")
_RATES = ("시급", "일당", "시간당강사료")


def _period(title, value):
    """월만 있을 때 연도를 추측하지 않는다. 제목과 행의 기간이 다르면 사용하지 않는다."""
    years = set(re.findall(r"(?<!\d)(20\d{2})(?!\d)", title))
    months = {int(m) for m in _TITLE_MONTH.findall(title)}
    for y, m, compact in _YEAR_MONTH.findall(title):
        years.add(y)
        months.add(int(m or compact))
    if isinstance(value, (dt.datetime, dt.date)):
        years.add(str(value.year))
        months.add(value.month)
    elif value is not None and str(value).strip():
        s = str(value).strip()
        if m := _YEAR_MONTH.fullmatch(s.removesuffix("월").strip()):
            years.add(m[1])
            months.add(int(m[2] or m[3]))
        elif m := re.fullmatch(r"(\d{1,2})\s*(?:월(?:분)?|\.0)?", s):
            months.add(int(m[1]))
        else:
            return None
    if len(years) > 1 or len(months) > 1 or any(not 1 <= m <= 12 for m in months):
        return None
    return next(iter(years), None), next(iter(months), None)


def read(g):
    from .extract import _clean_name, _hours, _is_name, _money, _norm_birth, _row_lookups

    for head in range(1, min(g.nrows, 12) + 1):
        if head in g.hidden_rows:
            continue
        lk = _row_lookups(g, head)
        ids = [(c, std) for c, (_, std) in lk.items() if std in ("성명", "생년월일", "사번")]
        times = [(c, std) for c, (role, std) in lk.items() if role == H.ATT and c not in g.hidden_cols]
        if not any(k == "성명" for _, k in ids) or len(times) < 2:
            continue
        if any(kind in (H.GROSS, H.NET, H.DEDTOT, H.PAY, H.DED) for kind, _ in lk.values()):
            continue
        months = [(c, "월") for c, v in g.row_values(head) if H.norm(v) in _MONTHS]
        cols = {k: c for c, k in ids + months + times}
        if len(cols) != len(ids + months + times) or any(c in g.hidden_cols for c in cols.values()):
            return {"sheet": g.sheet, "rows": [], "issues": ["중복 열 또는 숨긴 식별·월 열이 있음"]}
        title = [(str(r), str(v)) for r in range(1, head) if r not in g.hidden_rows
                 for c, v in g.row_values(r) if isinstance(v, str) and c not in g.hidden_cols]
        text = " ".join([g.sheet, *(v for _, v in title)])
        wp, source = find_workplace([(k, v) for k, v in title if re.search(r"회사명|사업장명|상호", v)], "")
        rows, issues = [], []
        for r in range(head + 1, g.nrows + 1):
            name = g.get(r, cols["성명"])
            if not _is_name(name):
                continue
            if r in g.hidden_rows:
                issues.append(f"{r}행 숨김")
                continue
            period = _period(text, g.get(r, cols["월"]) if months else None)
            if period is None or (months and period[1] is None):
                issues.append(f"{r}행 귀속월 확인 필요")
                continue
            nm, code, _ = _clean_name(name)
            att = {}
            for c, std in times:
                cell = g.cell(r, c)
                a = _money(cell, 1) if std in _RATES else _hours(cell, std)
                if a and a.value is not None:
                    att[std] = a
            emp = g.get(r, cols["사번"]) if "사번" in cols else None
            birth = _norm_birth(g.get(r, cols["생년월일"])) if "생년월일" in cols else None
            rows.append(dict(row=r, name=nm, code=code, emp=str(emp).strip() if emp is not None else "",
                             birth=birth, period=period, wp=wp if source else None, att=att))
        return {"sheet": g.sheet, "rows": rows, "issues": issues, "header": head, "cols": cols}
    return None


def _matches(r, row):
    if row["wp"] and row["wp"] != r.workplace:
        return False
    if not r.period:
        return False
    y, m = row["period"]
    return (not y or y == r.period[:4]) and (not m or f"{m:02}" == r.period[5:])


def _conflict(r, row):
    e = r.employee
    if row["emp"] and e.emp_no and row["emp"] != str(e.emp_no):
        return "사번"
    code = getattr(r, "name_code", None) or e.emp_no
    if row["code"] and code and row["code"] != str(code):
        return "성명 칸 사번"
    if row["birth"] and (not valid_birth(row["birth"], r.period) or e.birth and row["birth"] != e.birth):
        return "생년월일"
    return None


def join(res):
    """급여·근태 양쪽에서 유일한 행만 연결한다. 원본과 충돌하는 보조값은 쓰지 않는다."""
    if not res.aux:
        return
    by_name = defaultdict(list)
    multiple = len({r.workplace for r in res.records}) > 1
    for rec in res.records:
        by_name[rec.employee.name].append(rec)
    pending = defaultdict(list)
    for aux in res.aux:
        sheet = aux["sheet"]
        issues = list(aux["issues"])
        for row in aux["rows"]:
            if multiple and not row["wp"]:
                issues.append(f"{row['row']}행 사업장 구분 필요")
                continue
            matches = [r for r in by_name[row["name"]] if _matches(r, row)]
            if not matches:
                continue
            if len(matches) != 1:
                issues.append(f"{row['row']}행 동명이인 또는 여러 귀속월")
                continue
            r = matches[0]
            reason = _conflict(r, row)
            if reason:
                r.questions.append(f"근태 보조 시트 '{sheet}' {row['row']}행과 급여대장의 {reason} 불일치 — 근태 연결 보류")
                continue
            pending[r.record_id].append((sheet, row))
        if issues:
            tail = f" 외 {len(issues)-4}건" if len(issues) > 4 else ""
            res.skipped.append(f"'{sheet}': 근태 연결 제외 · " + ", ".join(issues[:4]) + tail)
    for r in res.records:
        candidates = pending.get(r.record_id)
        if not candidates:
            continue
        if len(candidates) > 1:
            r.questions.append("같은 직원·월의 근태가 여러 행에 있음 — 어느 행이 최종인지 확인 필요")
            continue
        sheet, row = candidates[0]
        values = row["att"]
        both = sorted(k for k in values if k in r.attendance and values[k].value != r.attendance[k].value)
        if both:
            r.questions.append(f"근태 보조 시트 '{sheet}' {row['row']}행과 급여대장의 {', '.join(both)} 값이 달라 확인 필요")
            continue
        added = [k for k in values if k not in r.attendance]
        if added:
            r.attendance.update((k, values[k]) for k in added)
            r.notes.append(f"근태 보조 시트 '{sheet}' {row['row']}행에서 연결: {', '.join(added)}")
