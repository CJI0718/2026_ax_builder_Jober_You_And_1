"""헤더 표준화 사전.

원본 헤더 텍스트 → (역할, 표준명). 공백·줄바꿈·괄호 안 내용은 비교 전에 지운다.
새 양식에서 처음 보는 헤더가 나오면 여기에 동의어를 추가하고, 그 사례를 회귀 테스트로 남긴다.
"""
from __future__ import annotations

import re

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
    s = re.sub(r"\(.*?\)", "", s)          # 소득세(3%) → 소득세
    s = re.sub(r"[\s\n\r·:.]", "", s)
    return s.lower()


# 인적사항
_add(ID, "성명", "성명", "이름", "사원명", "name", "직원명")
_add(ID, "생년월일", "생년월일", "dob", "생년\n월일")
_add(ID, "사번", "사원코드", "사번", "empno", "사원번호")
_add(ID, "부서", "부서")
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
_add(CTX, "귀속기간", "payperiod")
_add(CTX, "지급일", "paydate")
_add(INFO, "비과세", "비과세")
_add(INFO, "과세소득", "과세소득")
_add(INFO, "전송현황", "나하고전송현황")

# 2단 헤더 윗줄 그룹 라벨
GROUP_LABELS = {
    "근태": ATT, "근태내역": ATT, "지급": PAY, "지급내역": PAY, "지급항목": PAY,
    "공제": DED, "공제내역": DED, "공제항목": DED, "인적사항": ID, "기본사항": ID,
}

TOTAL_ROW_RE = re.compile(r"^(합\s*계|총\s*계|계|소\s*계)$|소계$|합계$|총계$")

# 통상시급 후보에 넣어 볼 고정수당 (std_items의 ordinary 표시에서 만든다)
from .std_items import ORDINARY_ALLOWANCES as FIXED_ALLOWANCES  # noqa: E402


def lookup(text) -> tuple[str, str] | None:
    return _SYN.get(norm(text))


def group_role(text) -> str | None:
    return GROUP_LABELS.get(norm(text))
