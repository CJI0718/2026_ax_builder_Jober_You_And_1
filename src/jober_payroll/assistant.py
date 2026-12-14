"""모바일 급여 비서 — 대화 상태 · 초기 설정 · 말 알아듣기 · 이의제기 받는 곳.

화면(app/mobile.py)이 이 모듈로 상태를 읽고 쓴다. 급여대장 읽기·검산·확정은 기존 엔진 그대로다.

원칙
- 초기 설정은 한 번에 하나씩 묻는다: 시작 → 메일 연결 → 보내는 곳(사무소) 확인 → 직원 연락처 → 보내는 규칙.
- 일반 사용: 메일이 오면 읽고, 전원 확정이면 '발송 대상 확인'을 알린다. 앱이 알아서 보내지 않는다 — 사람이 [지금 보내기]를
  누르거나 [오전 9시에 보내기]로 직접 예약할 때만 나간다(모의). 하나라도 이상하면 보내지 않고 묻는다.
  담당자가 고른 답은 '다음 달부터 자동'(위임 규칙)으로 저장할지 함께 묻는다 → 자동화와 위임을 같이.
- 이의제기는 직원이 유형을 골라 회사 담당자에게만 보낸다 (사무소로 바로 가지 않음 — 직원이 많으면 문의가 남발되고
  같은 건이 겹친다). 사무소에 물을지는 담당자가 정하고, 비서가 원본 금액을 붙인 메일 초안을 써 준다. 한 건씩 번호로 추적.
- 메일 연결·알림톡·음성 인식 결과 처리는 시제품에서 모의다. 실제로 보내지 않는다 (CLAUDE.md).
"""
from __future__ import annotations

import datetime as dt
import secrets
import json
import os
import re
import uuid

STAGES = ["start", "mail", "office", "roster", "rules", "ready"]

DISPUTE_TYPES = [
    # (코드, 직원에게 보이는 말, 사무소에도 바로 보내나 — 2026-12-02부터 모두 아니오: 담당자가 먼저 본다)
    ("tax", "세금·4대보험이 이상해요", False),
    ("pay", "지급 금액·수당이 이상해요", False),
    ("hours", "근무시간·근무일이 달라요", False),
    ("other", "기타", False),
]
DISPUTE_STATUS = ["접수", "확인 중", "정정 완료"]


def _now():
    return dt.datetime.now().isoformat(timespec="seconds")


def won(v) -> str:
    try:
        v = int(round(float(v)))
    except (TypeError, ValueError):
        return "—"
    return f"{v:,}"


def valid_period(period) -> bool:
    return isinstance(period, str) and re.fullmatch(r"20[0-9]{2}-(?:0[1-9]|1[0-2])", period) is not None


def month_label(period: str) -> str:
    if not valid_period(period):
        return "귀속월 미상"
    return f"{int(period[5:7])}월"


class MobileStore:
    """outputs/mobile/state.json — 비서 대화·설정·이의제기·알림톡(모의)."""

    def __init__(self, root: str):
        self.root = root
        self.path = os.path.join(root, "state.json")
        self.data = self._blank()
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                self.data.update(json.load(f))

    @staticmethod
    def _blank():
        return {"stage": "start", "profile": {"mail": None, "company": None, "office": None, "roster": [],
                                              "send_time": "09:00", "dispute_route": "staff_only"},
                "messages": [], "mails": [], "uploads": [], "scheduled": {}, "sent": {}, "alimtalk": {},
                "disputes": [], "demo_next": 0}

    def save(self):
        os.makedirs(self.root, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    # 상태
    @property
    def stage(self):
        return self.data["stage"]

    @property
    def profile(self):
        return self.data["profile"]

    def set_stage(self, s):
        self.data["stage"] = s

    # 대화
    def say(self, text: str, chips=None, who="bot", kind="", link=None) -> dict:
        m = {"id": uuid.uuid4().hex[:8], "at": _now(), "who": who, "text": text, "chips": chips or [], "kind": kind,
             "link": link, "used": False}
        self.data["messages"].append(m)
        return m

    def me(self, text: str):
        return self.say(text, who="me")

    def use(self, mid: str | None):
        """버튼을 누른 메시지는 버튼을 끈다 (같은 질문에 두 번 답하지 않게)."""
        for m in self.data["messages"]:
            if m["id"] == mid:
                m["used"] = True

    # 알림톡 (모의)
    def alimtalk(self, rid: str, name: str, period: str, kind="명세서") -> str:
        token = secrets.token_urlsafe(24)
        self.data["alimtalk"][token] = {"rid": rid, "name": name, "period": period, "at": _now(), "kind": kind}
        return token

    def token_for(self, rid: str):
        hits = [(t, a) for t, a in self.data["alimtalk"].items() if a["rid"] == rid]
        return hits[-1][0] if hits else None

    # 이의제기
    def add_dispute(self, token, rid, name, period, code, text, office_now: bool, office_name: str | None) -> dict:
        d = {"no": len(self.data["disputes"]) + 1, "token": token, "rid": rid, "name": name, "period": period,
             "code": code, "label": dict((c, l) for c, l, _ in DISPUTE_TYPES).get(code, "기타"), "text": text,
             "at": _now(), "status": "접수", "to_office": bool(office_now and office_name), "office": office_name,
             "history": [{"at": _now(), "what": "접수"}]}
        self.data["disputes"].append(d)
        return d

    def dispute(self, no: int):
        return next((d for d in self.data["disputes"] if d["no"] == no), None)


def route_for(code: str, route_setting: str = "staff_only") -> bool:
    """이 유형의 이의제기를 사무소에도 바로 보내나."""
    if route_setting == "always_both":
        return True
    return next((both for c, _, both in DISPUTE_TYPES if c == code), False)


# ───────────────────────── 말 알아듣기 (음성·글자 공통, 정해진 명령만)

_MONTH = re.compile(r"(?<!\d)(?:(20\d{2})\s*(?:년|[./-])\s*(\d{1,2})(?!\d)\s*월?"
                    r"|(20\d{2})(\d{2})(?!\d)\s*월?|(\d{1,2})\s*월|(20\d{2})\s*년)")


def month_query(text):
    """한 번에 한 귀속월을 지정한다. 잘못 쓴 월은 ‘월을 말하지 않음’과 구분한다."""
    hits = list(_MONTH.finditer(text))
    if len(hits) > 1:
        raise ValueError("여러 달")
    if not hits:
        return None, None, text
    match = hits[0]
    y1, m1, y2, m2, m3, year = match.groups()
    year = y1 or y2 or year
    month = int(m1 or m2 or m3 or 0)
    if (m1 or m2 or m3) and not 1 <= month <= 12:
        raise ValueError("잘못된 월")
    return year, month or None, (text[:match.start()] + " " + text[match.end():]).strip()


def intent(text: str, reference=None) -> dict:
    """월이 명확한 명령에만 연도와 월을 붙인다. 애매한 취소·중지 표현은 안내만 한다."""
    try:
        year, month, rest = month_query(text or "")
    except ValueError:
        return {"do": "ambiguous", "month": None}
    t = re.sub(r"\s+", "", rest).strip("!?.。")
    relative = re.findall(r"이번달|이달|지난달|전월|다음달", t)
    if relative:
        if year or month or len(relative) != 1 or not valid_period(reference):
            return {"do": "ambiguous", "month": None}
        shift = {"이번달": 0, "이달": 0, "지난달": -1, "전월": -1, "다음달": 1}[relative[0]]
        rollover, m = divmod(int(reference[5:]) - 1 + shift, 12)
        year, month = str(int(reference[:4]) + rollover), m + 1
        t = t.replace(relative[0], "")
    args = {"month": month}
    if year:
        args["year"] = year
    if re.search(r"멈춰|멈추|취소|보내지|보류해", t):
        cancel = re.fullmatch(
            r"(?:급여|명세서|발송|전송|알림톡|예약|만|을|를|좀|분)*"
            r"(?:멈춰|멈추세요|취소(?:해)?|보내지마(?:세요)?|보내지말아|보류해)(?:줘|줘요|주세요|줄래|요)?", t)
        return {"do": "stop" if cancel and (not year or month) else "ambiguous", **args}
    if re.search(r"이의|문의|불만|이상하다", t):
        return {"do": "disputes", **args}
    if re.search(r"보내|발송|전송", t):
        if (year and not month) or re.search(r"취소|하지마|보내지|안보내|[0-9]", t):
            return {"do": "ambiguous", **args}
        return {"do": "send", **args}
    if re.search(r"왔어|메일|도착", t):
        return {"do": "status", **args}
    if month and (not t or re.search(r"얼마|합계|나갔|보여|어땠|급여", t)):
        return {"do": "month", **args}
    if "급여대장" in t:
        return {"do": "status", **args}
    return {"do": "help", **args}


HELP = "이렇게 말해 보세요: ‘12월 명세서 보내줘’, ‘10월 얼마 나갔어?’, ‘멈춰’, ‘이의제기 보여줘’, ‘급여대장 왔어?’"
