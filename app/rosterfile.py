"""모바일 초기 설정의 명부 읽기. 실제 번호 연결은 delivery.matched_rows에서만 처리한다."""
from __future__ import annotations

from jober_payroll.roster import norm_birth, norm_phone, read_table  # noqa: F401


def read(path, workplace=None, period=None):
    try:
        return read_table(path, workplace, period)
    except ValueError as exc:
        if str(exc).startswith(("첫 시트", "같은 종류", "명부의 ", "직원 명부")):
            return [], str(exc)
        return [], "직원 명부의 열과 파일 형식을 확인해 주세요."
    except Exception as exc:
        return [], f"파일을 열지 못했어요 ({type(exc).__name__})."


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
        hit[(n, b or e or "")] = pick          # 생년월일이 없으면 사번으로 (동명이인이 같은 키로 겹치지 않게)
    extra = sorted({x["name"] for x in rows if id(x) not in used and x["name"] not in pay_names})
    return hit, {"no_phone": no_phone, "ambiguous": sorted(set(ambiguous)), "bad_phone": bad_phone,
                 "diff_birth": diff_birth, "extra": extra}
