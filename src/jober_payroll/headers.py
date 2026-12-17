"""헤더 표준화 사전.

원본 헤더 텍스트 → (역할, 표준명). 공백·줄바꿈·괄호 안 내용은 비교 전에 지운다.
새 양식에서 처음 보는 헤더가 나오면 여기에 동의어를 추가하고, 그 사례를 회귀 테스트로 남긴다.
"""
from __future__ import annotations

import re
from contextvars import ContextVar

# 역할
ID = "id"            # 인적사항
ATT = "att"          # 근태·단가
PAY = "pay"          # 지급 항목
DED = "ded"          # 공제 항목
GROSS = "gross"      # 지급 총액
DEDTOT = "dedtot"    # 공제 총액
NET = "net"          # 실지급액
CTX = "ctx"          # 귀속기간·지급일 같은 행 단위 맥락
INFO = "info"        # 표시만 (비과세·과세소득·전송현황 등)

_SYN: dict[str, tuple[str, str]] = {}


def _add(role: str, std: str, *names: str):
    for n in names:
        _SYN[norm(n)] = (role, std)


def norm(text) -> str:
    s = str(text or "")
    s = re.sub(r"[\u200b\u2060\ufeff]", "", s)
    # [천원]·[만원]을 원으로 취급하지 않도록 명시적인 원화 표기만 제거한다.
    s = re.sub(r"\[\s*(?:원|KRW|₩)\s*\]\s*$", "", s, flags=re.I)
    s = re.sub(r"\(.*?\)", "", s)          # 소득세(3%) → 소득세
    s = re.sub(r"[\s\n\r·:.]", "", s)
    return s.lower()


# 인적사항
_add(ID, "성명", "성명", "이름", "사원명", "name", "직원명")
_add(ID, "생년월일", "생년월일", "dob", "생년\n월일")
_add(ID, "사번", "사원코드", "사번", "empno", "사원번호", "인사번호", "직원번호", "개인코드", "사원ID")
_add(ID, "부서", "부서", "팀명", "소속")
_add(ID, "직위", "직위", "직무", "직종", "position", "직급", "과목")
_add(ID, "급여형태", "급여형태", "근무형태", "임금형태", "paytype", "구분")
_add(ID, "입사일", "입사일", "입사")
_add(ID, "퇴사일", "퇴사일", "퇴사")
_add(ID, "메모", "비고", "메모")
_add(ID, "No", "no", "순번", "번호")
# 근태·단가
_add(ATT, "근무일수", "근무일수", "근로일수", "출근일수")
_add(ATT, "연차미사용일수", "연차미사용일수", "미사용연차일수", "잔여연차일수", "미사용일수")
_add(ATT, "근로시간", "근로시간", "총근로시간", "총근무시간", "근무시간", "월시간", "월근로시간", "reghrs")
_add(ATT, "소정근로시간", "정상", "소정근로시간")
_add(ATT, "연장시간", "연장시간", "연장", "연장근로시간", "othrs")
_add(ATT, "야간시간", "야간시간", "야간", "야간근로시간", "nighthrs")
_add(ATT, "휴일시간", "휴일시간", "휴일", "휴일근로시간")
_add(ATT, "주휴시간", "주휴시간")
_add(ATT, "주근무시간", "주시간", "주근무시간")
_add(ATT, "시급", "시급", "rate", "시간급")
_add(ATT, "일당", "일당", "일급")
_add(ATT, "근무일자", "근무일자")
_add(ATT, "강의시간", "강의시간")
_add(ATT, "시간당강사료", "시간당강사료")
# 지급
_add(PAY, "기본급", "기본급", "본봉", "base", "기본급여")
_add(PAY, "연장근로수당", "연장수당", "연장근로수당", "otpay", "고정연장")
_add(PAY, "야간근로수당", "야간수당", "야간근로수당", "nightpay")
_add(PAY, "휴일근로수당", "휴일수당", "휴일근로수당")
_add(PAY, "주휴수당", "주휴수당", "주휴", "wklyholpay")
_add(PAY, "식대", "식대", "식비", "중식비", "meal", "밥값")
_add(PAY, "직책수당", "직책수당")
_add(PAY, "상여금", "상여", "상여금")
_add(PAY, "자가운전보조금", "자가운전", "자가운전보조금", "차량유지비")
_add(PAY, "연차수당", "고정연차")                 # 매월 정액 선지급
_add(PAY, "연차미사용수당", "연차수당")            # 이름만으로는 고정·미사용을 알 수 없어 안전한 쪽(계산방법 필요)으로 읽고, 담당자가 고정으로 바꿀 수 있다
_add(PAY, "결근수당", "결근수당")
_add(PAY, "추가분급여", "추가분급여")
_add(PAY, "강사료", "강사료")
# 공제
_add(DED, "국민연금", "국민연금", "np")
_add(DED, "건강보험", "건강보험", "nhi")
_add(DED, "장기요양보험", "장기요양", "장기요양보험", "장기요양보험료", "요양", "요양보험", "ltci")
_add(DED, "고용보험", "고용보험", "ei")
_add(DED, "소득세", "소득세", "갑근세", "inctax")
_add(DED, "지방소득세", "지방소득세", "지방세", "주민세", "localtax")
_add(DED, "가불금", "가불금", "가불")
_add(DED, "건강보험정산", "건강정산")
_add(DED, "장기요양정산", "요양정산")
_add(DED, "기타공제", "기타공제", "otherded")
_add(DED, "학자금상환", "학자금")
# 합계
_add(GROSS, "지급총액", "지급액계", "총지급액", "지급합계", "급여총액", "지급총액", "임금총액", "총액", "gross", "지급계")
_add(DEDTOT, "공제총액", "공제액계", "총공제액", "공제합계", "공제총액", "공제계", "totalded")
_add(NET, "실지급액", "차인지급액", "실지급액", "실수령", "실수령액", "입금액", "netpay", "차감지급액", "실지급")
# 맥락·표시
_add(CTX, "귀속기간", "payperiod", "귀속기간", "귀속월", "귀속년월", "귀속연월", "급여귀속월", "급여귀속년월", "급여귀속연월")
_add(CTX, "지급일", "paydate", "지급일", "지급일자", "임금지급일", "임금지급일자", "급여지급일", "급여지급일자")
_add(CTX, "사업장명", "사업장명", "회사명")
_add(INFO, "비과세", "비과세")
_add(INFO, "과세소득", "과세소득")
_add(INFO, "전송현황", "나하고전송현황")


def row_context(label):
    """한 열의 값이 직원별 맥락인지 원본 헤더로만 판단한다. 모델 제안과 참고용 열은 제외한다."""
    if not isinstance(label, str) or re.search(r"전월|이전|기존|변경\s*전|참고|예정|예상", label):
        return None
    hit = _SYN.get(norm(label))
    return hit if hit and hit[0] == CTX else None

# 2단 헤더 윗줄 그룹 라벨
GROUP_LABELS = {
    "근태": ATT, "근태내역": ATT, "지급": PAY, "지급내역": PAY, "지급항목": PAY,
    "공제": DED, "공제내역": DED, "공제항목": DED, "인적사항": ID, "기본사항": ID,
}

# 2단 헤더 윗줄의 '전월' 라벨: 그 아래 칸은 지난달 값(대조용) — 이번 달 금액으로 쓰지 않는다
PREV_MONTH_LABELS = {"전월", "전월분", "지난달", "전월지급", "전월실적", "전월비교", "전월대비"}
# 묶음(지급·공제) 아래의 '합계'류 한 낱말: 묶음이 지급이면 지급총액, 공제면 공제총액
GROUP_TOTAL_WORDS = {"합계", "계", "소계", "총액", "합", "총계"}

TOTAL_ROW_RE = re.compile(r"^(합\s*계|총\s*계|계|소\s*계)$|소계$|합계$|총계$"
                          r"|(?i:^(grand|sub)?total$|^sum$)")   # 영문 내보내기 'Total'·'Subtotal' (17회차, 공백은 지우고 봄)

# 통상시급 후보에 넣어 볼 고정수당 (std_items의 ordinary 표시에서 만든다)
from .std_items import ORDINARY_ALLOWANCES as FIXED_ALLOWANCES  # noqa: E402


# 탈부착 LLM 보조(docs/22)가 배치표를 적용하는 동안만 쓰는 '원문 그대로 → (역할, 표준명)' 덮어쓰기.
# 평소엔 비어 있어 기존 동작과 똑같다. llm.layout.header_overrides() 컨텍스트 안에서만 채워진다.
_OVERRIDE: ContextVar[dict[str, tuple[str, str]] | None] = ContextVar("payroll_headers", default=None)


def other_person(text) -> bool:
    """급여 표에 직원과 함께 표시되는 결재자·계좌 소유자 등은 성명 추론 후보에서도 제외한다."""
    if not isinstance(text, str):
        return False
    if len(text) > 80:
        return False
    raw = re.sub(r"[\s·:：_()（）./\u200b\u2060\ufeff-]", "", text).lower()
    if re.fullmatch(r"(?:성명|이름|성함)?(?:검토자?|검토책임자|결재자?|승인자?|작성자?|담당자?|확인자|"
                    r"관리자|피부양자|부양가족|보호자|대표자?|사업주|예금주|계좌주|수취인|팀장)(?:한글)?(?:성명|이름|성함|명)?", raw):
        return True
    return raw in {"reviewer", "reviewername", "approver", "approvername", "managername",
                   "accountowner", "accountholder", "accountholdername", "supervisorname"}


_SECONDARY_ID = re.compile(
    r"부양가족|피부양자|가족|자녀|배우자|보호자|대리인|담당자|대표자?|검토자|결재자|승인자|"
    r"작성자|예금주|계좌주|수취인|팀장|이전|기존|변경전|종전|과거|참고용?|비상|긴급|"
    r"old|previous|former|dependent|spouse|reviewer|manager|emergency")
_IDENTITY_WORD = re.compile(r"번|코드|생|dob|emp|birth", re.I)


def secondary_qualifier(text):
    """다른 사람 또는 이전 시점의 칸은 이번 달 본인의 연락처나 식별 정보로 쓰지 않는다."""
    return text in {"구", "옛"} or bool(_SECONDARY_ID.search(text))


def identity_header(text):
    """괄호를 지우기 전에 다른 사람·이전 기록을 표시하는 한정어부터 대조한다."""
    if not isinstance(text, str) or len(text) > 96:
        return None
    if not _IDENTITY_WORD.search(text):
        return None
    raw = re.sub(r"[\s·:：_()（）\[\]./\u200b\u2060\ufeff-]", "", text).lower()
    match = re.search(r"생년월일|dob|dateofbirth|사번|사원번호|사원코드|empno|employeeid", raw)
    if not match:
        return None
    key = "생년월일" if match[0] in ("생년월일", "dob", "dateofbirth") else "사번"
    qualifier = raw[:match.start()] + raw[match.end():]
    if secondary_qualifier(qualifier):
        return INFO, "참고용 " + key
    if qualifier in ("본인", "근로자", "급여대상자", "직원", "현재", "변경후", "신"):
        return ID, key
    return None


_CONFLICT = object()
_SCOPE = re.compile(r"세|원천징수|tax|levy|deduction|withholding", re.I)


def _tax_region(raw, words):
    """양쪽 언어의 관할 표시를 함께 본다. 산술 검산으로 구분할 수 없는 항목이다."""
    if not ("tax" in words or re.search(r"소득세|지방세|원천세|주민세|소득원천징수", raw)):
        return None
    local = bool(words & {"local", "municipal", "city"} or "지방" in raw or "주민세" in raw)
    national = bool(words & {"national", "federal"} or "국세" in raw)
    if ((local and national) or re.search(r"제외|아님|아니|합산|포함|및|\+|[?？]", raw)
            or words & {"not", "non", "excluding", "except", "combined", "including", "without"}):
        return _CONFLICT
    if re.fullmatch(r"(?:(?:근로)?소득원천징수(?:분|액)?|근로원천세)\((?:국세|지방|지방세)\)", raw):
        return DED, "지방소득세" if local else "소득세"
    if re.fullmatch(r"지방(?:소득)?세특별징수(?:분|액)?", raw):
        return DED, "지방소득세"
    # 관할만 괄호 안에 두는 대장과 두 언어로 병기한 세목. 수식어나 부호가 더 있으면 보류.
    if re.fullmatch(r"(?:(?:급여분|근로)?(?:지방)?소득세액?|(?:national|local|municipal|city)?incometax(?:withheld)?)"
                    r"\((?:(?:국세|지방|지방세|지방소득세|주민세)분?|(?:national|local|municipal|city)(?:incometax)?)\)", raw):
        return DED, "지방소득세" if local else "소득세"
    if re.fullmatch(r"(?:급여분|근로)?(?:지방)?소득세액?", raw):
        return DED, "지방소득세" if local else "소득세"
    if re.search(r"\([^)]*(?:지방|국세|주민세|national|municipal|local|city)", raw):
        return _CONFLICT
    if local and {"income", "tax"} <= words:
        return DED, "지방소득세"
    return None


def _qualified(text):
    """괄호를 지우기 전에 세목의 관할과 공제 전후를 확인한다."""
    if not isinstance(text, str) or len(text) > 96 or not _SCOPE.search(text):
        return None
    phrase = " ".join(text.lower().split())
    words = set(re.findall(r"[a-z]+", phrase))
    if {"before", "after"} <= words and words & {"deductions", "deduction", "withholding"}:
        return _CONFLICT
    raw = phrase.replace(" ", "").replace("（", "(").replace("）", ")")
    if scoped := _tax_region(raw, words):
        return scoped
    if re.fullmatch(r"(?:total|earnings|pay|salary|wages) before (?:deductions|withholding)", phrase):
        return GROSS, "지급총액"
    if re.fullmatch(r"(?:total|earnings|pay|salary|wages) after (?:deductions|withholding)", phrase):
        return NET, "실지급액"
    if phrase == "local income levy":
        return DED, "지방소득세"
    if phrase in ("national tax on earnings", "national tax on wages"):
        return DED, "소득세"
    return None


def conflict(text):
    return _qualified(text) is _CONFLICT


def lookup(text) -> tuple[str, str] | None:
    overrides = _OVERRIDE.get()
    if overrides:
        hit = overrides.get(str(text or "").strip())
        if hit:
            return hit
    if isinstance(text, str) and "(" in text and other_person(text):
        return INFO, "참고인"
    if qualified := identity_header(text):
        return qualified
    if scoped := _qualified(text):
        return None if scoped is _CONFLICT else scoped
    hit = _SYN.get(norm(text))
    if hit and hit[0] == CTX and not row_context(text):
        return INFO, "참고용 " + hit[1]
    return hit if hit else _rule_lookup(text)


def how(text) -> str | None:
    """'사전' (동의어 사전에 그대로 있음) · '낱말' (낱말 규칙으로 맞춤) · '배치표' (LLM 배치표 덮어쓰기) · None."""
    overrides = _OVERRIDE.get()
    if overrides and overrides.get(str(text or "").strip()):
        return "배치표"
    if scoped := _qualified(text):
        if scoped is _CONFLICT:
            return None
        return "사전" if _SYN.get(norm(text)) == scoped else "낱말"
    if _SYN.get(norm(text)):
        return "사전"
    return "낱말" if _rule_lookup(text) else None


# ───────────────────────── 낱말 규칙 (2026-11-30)
#
# 헤더를 통째로 외우는 사전 대신, 뜻이 분명한 낱말 조합만 받아들인다.
# - 한글: 앞뒤에 붙는 군말('근로', '월', '보험료'의 '료', '금액'의 '금')을 떼고 사전을 다시 본다,
#         합계류는 {지급·급여·임금·공제}+{계·합계·총액}, {세후·실·차인·차감}+{지급·수령}처럼 두 낱말로 본다.
# - 영문: 낱말 집합으로 본다 (Gross pay, Net pay, Income tax, Local income tax ...).
# - 뜻이 둘로 갈리는 낱말은 넣지 않는다: '시간외'(연장·야간·휴일), '중식대'(식대 vs 별도 수당),
#   'Holiday hours'(주휴 vs 휴일). 이런 열은 산술 추론 → 담당자 선택(표준 항목 후보)으로 간다.
# - 합계 열을 낱말로 맞춰도 검산(지급 항목 합 = 지급총액 등)은 그대로 하므로, 잘못 맞추면 확정되지 않고 보류된다.
# - 같은 표에서 두 열이 같은 이름으로 맞춰지면 낱말로 맞춘 쪽은 버린다 (extract._columns).

_KO_PREFIX = ("근로", "당월", "월", "개인")
_KO_SUFFIX = ("료", "금")
_NAME_WORDS = ("성명", "이름", "성함")
_NAME_PERSON = ("근로자", "직원", "사원", "종업원", "피고용인", "수급자", "근무자", "급여대상자", "종사자")


def _ko_rule(s: str):
    # 성명: '근로자명', '직원', '사원 성명', '직원 이름'
    if len(s) <= 8 and any(w in s for w in _NAME_WORDS) and not any(x in s for x in ("부서", "회사", "사업장", "상호")):
        return (ID, "성명")
    if s in _NAME_PERSON or (s.endswith("명") and s[:-1].removesuffix("한글") in _NAME_PERSON):
        return (ID, "성명")
    # 합계류 (두 낱말)
    if re.fullmatch(r"공제전(?:보수|급여|임금|지급)(?:액|합계|총액|총계)", s):
        return GROSS, "지급총액"
    if re.fullmatch(r"공제후(?:입금|지급|수령)(?:액|합계|총액|총계)", s):
        return NET, "실지급액"
    if re.fullmatch(r"(?:점심)?(?:식비|중식비)(?:지원금|지급액)", s):
        return PAY, "식대"
    if re.fullmatch(r"(세전|총)(급여|지급액|임금|지급금액)|(지급|급여|임금)(액)?(계|합계|합계액|총액|총계)", s):
        return (GROSS, "지급총액")
    if re.fullmatch(r"(공제)(액)?(계|합계|합계액|총액|총계)|총공제(액|금액)?", s):
        return (DEDTOT, "공제총액")
    if re.fullmatch(r"(세후|실|차인|차감)(급여|지급|지급액|지급금액|수령|수령액|수령금액)", s):
        return (NET, "실지급액")
    # 군말 떼고 사전 다시 보기 (한 번만)
    for p in _KO_PREFIX:
        if s.startswith(p) and len(s) > len(p) + 1 and _SYN.get(s[len(p):]):
            return _SYN[s[len(p):]]
    for q in _KO_SUFFIX:
        if s.endswith(q) and len(s) > len(q) + 1 and _SYN.get(s[:-len(q)]):
            return _SYN[s[:-len(q)]]
    if s.startswith("국민연금") and s[4:] in ("보험", "보험료", "기여금"):
        return (DED, "국민연금")
    return None


_EN = [  # (필요한 낱말들, 있으면 안 되는 낱말들, 결과) — 위에서부터 처음 맞는 것
    ({"name"}, set(), (ID, "성명")),
    ({"birth"}, set(), (ID, "생년월일")),
    ({"local", "tax"}, set(), (DED, "지방소득세")),
    ({"income", "tax"}, {"local"}, (DED, "소득세")),
    ({"pension"}, set(), (DED, "국민연금")),
    ({"health"}, {"long"}, (DED, "건강보험")),
    ({"long", "term", "care"}, set(), (DED, "장기요양보험")),
    ({"ltc"}, set(), (DED, "장기요양보험")),
    ({"employment"}, set(), (DED, "고용보험")),
    ({"total", "deductions"}, set(), (DEDTOT, "공제총액")),
    ({"total", "deduction"}, set(), (DEDTOT, "공제총액")),
    ({"gross"}, set(), (GROSS, "지급총액")),
    ({"net"}, set(), (NET, "실지급액")),
    ({"base"}, {"hours", "hrs"}, (PAY, "기본급")),
    ({"basic"}, {"hours", "hrs"}, (PAY, "기본급")),
    ({"overtime", "pay"}, set(), (PAY, "연장근로수당")),
    ({"weekly", "holiday", "pay"}, set(), (PAY, "주휴수당")),
    ({"night", "pay"}, set(), (PAY, "야간근로수당")),
    ({"meal"}, set(), (PAY, "식대")),
    ({"position", "allowance"}, set(), (PAY, "직책수당")),
    ({"bonus"}, set(), (PAY, "상여금")),
    ({"hourly"}, set(), (ATT, "시급")),
    ({"overtime", "hours"}, set(), (ATT, "연장시간")),
    ({"weekly", "holiday", "hours"}, set(), (ATT, "주휴시간")),
    ({"weekly", "hours"}, {"holiday"}, (ATT, "주근무시간")),
    ({"monthly", "hours"}, set(), (ATT, "근로시간")),
    ({"days", "worked"}, set(), (ATT, "근무일수")),
]


def _en_words(text: str) -> set[str]:
    t = re.sub(r"\(.*?\)", " ", str(text or "")).lower()
    words = set(re.findall(r"[a-z]+", t))
    return {{"hrs": "hours", "ins": "insurance", "amt": "amount", "ded": "deduction"}.get(w, w) for w in words}


def rule_lookup(text) -> tuple[str, str] | None:
    if scoped := _qualified(text):
        return None if scoped is _CONFLICT else scoped
    return _rule_lookup(text)


def _rule_lookup(text):
    raw = str(text or "")
    if not raw.strip() or len(raw) > 40:
        return None
    if other_person(raw):
        return INFO, "참고인"
    if re.search(r"[가-힣]", raw):
        return _ko_rule(norm(raw))
    phrase = " ".join(raw.lower().split())
    if phrase in ("sum of all deductions", "sum of deductions", "combined deductions"):
        return DEDTOT, "공제총액"
    if re.fullmatch(r"take[- ]home (?:amount|pay)", phrase):
        return NET, "실지급액"
    if phrase in ("allowance for meals", "lunch stipend", "lunch allowance"):
        return PAY, "식대"
    words = _en_words(raw)
    if not words:
        return None
    for need, forbid, out in _EN:
        if need <= words and not (forbid & words):
            return out
    return None


def group_role(text) -> str | None:
    return GROUP_LABELS.get(norm(text))
