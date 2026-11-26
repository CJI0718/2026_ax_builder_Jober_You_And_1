"""급여대장 출처(작성 사무소) 감지 · 회사별 세무·노무 사무소 역할.

한 회사가 사무소 한 곳에 다 맡기기도 하고(세무사가 급여·원천세·4대보험까지), 나눠 맡기기도 한다
(급여 계산은 노무법인, 원천세는 세무사). 그래서 회사마다 사무소를 여러 곳 등록하고 역할을 붙인다.
받은 급여대장에서 작성처를 읽어 등록된 사무소와 맞추면, 확인 요청문을 '그 대장을 만든 곳'으로 보낸다.

감지 원칙
- 원본에 적힌 글자에서만 찾는다 (작성: ○○, ○○세무법인·○○노무법인·○○세무회계 등, 파일명).
- 표기가 있으면 '표기', 단서만 있으면 '추정'으로 구분해 보여 준다. 못 찾으면 솔직하게 '표시 없음'.
- '세무사님 확인 부탁/전' 같은 문구는 사무소가 아니라 회사가 만든 자료라는 단서로 본다 (추정).
"""
from __future__ import annotations

import re
import uuid

ROLES = ["급여 계산", "원천세 신고", "4대보험 신고", "노무 자문", "기장·세무"]
KINDS = ["세무사", "노무사", "회계사", "급여 대행", "기타"]
DEFAULT_ROLES = {
    "세무사": ["급여 계산", "원천세 신고", "4대보험 신고", "기장·세무"],
    "노무사": ["급여 계산", "4대보험 신고", "노무 자문"],
    "회계사": ["기장·세무"],
    "급여 대행": ["급여 계산"],
    "기타": [],
}

_ORG_SUFFIX = r"(세무법인|노무법인|회계법인|세무회계|세무사무소|세무사사무소|노무사무소|노무사사무소|회계사무소|노무컨설팅)"
_KIND_OF = [("노무", "노무사"), ("세무", "세무사"), ("회계법인", "회계사"), ("회계사무소", "회계사")]


def _kind(name: str) -> str:
    for key, kind in _KIND_OF:
        if key in name:
            return kind
    return "기타"


def _clean(name: str) -> str:
    return re.sub(r"\s+", " ", name).strip(" :：,.|·-")


def norm(name: str) -> str:
    """사무소 이름 비교용: 공백·(주)·주식회사 제거."""
    return re.sub(r"\s|\(주\)|주식회사", "", name or "")


def _org_in(text: str):
    """글자 한 줄에서 사무소 이름. '작성: 세무법인 새온결' · '고른결노무법인' · '여울담세무회계'."""
    m = re.search(r"작성(?:자|처)?\s*[:：]\s*(\S+(?:\s+\S+)?)", text)                 # 작성: 세무법인 새온결
    if m and re.search(_ORG_SUFFIX + r"|세무사|노무사", m.group(1)):
        return _clean(m.group(1)), "작성 표기"
    m = re.search(r"([가-힣A-Za-z][가-힣A-Za-z0-9]{1,14})" + _ORG_SUFFIX, text)       # 고른결노무법인 · 여울담세무회계
    if m:
        return _clean(m.group(0)), "사무소 이름"
    m = re.search(r"(세무법인|노무법인|회계법인)\s+([가-힣A-Za-z][가-힣A-Za-z0-9]{1,14})", text)   # 세무법인 새온결
    if m:
        return _clean(m.group(1) + " " + m.group(2)), "사무소 이름"
    return None


def detect_origin(grids, filename: str) -> dict:
    """{name, kind, sure('표기'|'추정'|None), evidence, loc, direction}. 못 찾으면 name=None."""
    texts = [(cell.value, cell.ref.label()) for g in grids for (_, _), cell in sorted(g.cells.items())
             if isinstance(cell.value, str) and cell.value.strip()]
    for v, loc in texts:                                   # 1) 원본 글자에 사무소 이름
        hit = _org_in(v)
        if hit:
            name, how = hit
            return {"name": name, "kind": _kind(name), "sure": "표기", "evidence": v.strip()[:100], "loc": loc,
                    "direction": "사무소 작성", "how": how}
    hit = _org_in(re.sub(r"[_\-.]", " ", filename))       # 2) 파일명
    if hit:
        name, _ = hit
        return {"name": name, "kind": _kind(name), "sure": "추정", "evidence": f"파일명 '{filename}'", "loc": "파일명",
                "direction": "사무소 작성", "how": "파일명"}
    for v, loc in texts:                                   # 3) 회사가 만든 자료라는 단서
        if re.search(r"(세무사|노무사)\s*님?\s*(확인|검토)\s*(부탁|요청|전)", v):
            return {"name": None, "kind": None, "sure": "추정", "evidence": v.strip()[:100], "loc": loc,
                    "direction": "회사 작성 (사무소 확인 전)", "how": "문구"}
    for v, loc in texts:                                   # 4) 급여 프로그램 출력 단서
        if re.search(r"나하고|더존|Smart\s*A|급여\s*프로그램", v):
            return {"name": None, "kind": None, "sure": "추정", "evidence": v.strip()[:100], "loc": loc,
                    "direction": "급여 프로그램 출력본", "how": "문구"}
    return {"name": None, "kind": None, "sure": None, "evidence": "", "loc": "", "direction": "작성처 표시 없음", "how": ""}


# ───────────────────────── 회사별 사무소 등록 (Store에 저장)

def offices(store, workplace: str) -> list[dict]:
    return store.data.setdefault("offices", {}).get(workplace, [])


def add_office(store, workplace: str, name: str, kind: str, roles: list[str], contact: str, by: str, source: str = "직접 입력"):
    o = {"id": "O" + uuid.uuid4().hex[:5], "name": name.strip(), "kind": kind if kind in KINDS else "기타",
         "roles": [r for r in roles if r in ROLES], "contact": contact.strip(), "source": source}
    store.data.setdefault("offices", {}).setdefault(workplace, []).append(o)
    store._save()
    store.log({"event": "사무소 등록", "by": by or "담당자", "workplace": workplace, "office": o["name"],
               "kind": o["kind"], "roles": o["roles"], "reason": source})
    return o


def update_office(store, workplace: str, oid: str, roles: list[str], contact: str | None, by: str):
    for o in offices(store, workplace):
        if o["id"] == oid:
            before = list(o["roles"])
            o["roles"] = [r for r in roles if r in ROLES]
            if contact is not None:
                o["contact"] = contact.strip()
            store._save()
            store.log({"event": "사무소 역할 변경", "by": by or "담당자", "workplace": workplace, "office": o["name"],
                       "changed": {"역할": f"{', '.join(before) or '없음'} → {', '.join(o['roles']) or '없음'}"}})
            return o
    return None


def remove_office(store, workplace: str, oid: str, by: str):
    lst = offices(store, workplace)
    o = next((x for x in lst if x["id"] == oid), None)
    if o:
        lst.remove(o)
        store._save()
        store.log({"event": "사무소 삭제", "by": by or "담당자", "workplace": workplace, "office": o["name"]})
    return o


def match(store, workplace: str, origin: dict | None):
    """급여대장 출처 이름과 등록된 사무소를 맞춘다 (이름에 서로 포함되면 같은 곳)."""
    if not origin or not origin.get("name"):
        return None
    n = norm(origin["name"])
    for o in offices(store, workplace):
        m = norm(o["name"])
        if m and (m in n or n in m):
            return o
    return None


def recipient(store, workplace: str, origin: dict | None, role: str = "급여 계산"):
    """확인 요청문 받는 곳: ① 그 대장을 만든 등록 사무소 ② 해당 역할을 맡은 사무소. (사무소, 이유)."""
    o = match(store, workplace, origin)
    if o:
        return o, "이 급여대장을 만든 곳"
    for o in offices(store, workplace):
        if role in o["roles"]:
            return o, f"'{role}' 역할"
    return None, "등록된 사무소 없음"
