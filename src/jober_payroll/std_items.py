"""표준 항목 schema — 1단계: 임금명세서 (근로기준법).

헤더 사전(`headers.py`)이 "원본 글자 → 표준명"이라면, 이 파일은 "표준명이 무엇이고, 고르면 무엇이 달라지는가"를 정한다.
처음 보는 열을 담당자가 표준 항목에 연결할 때 이 설명과 성격 표시를 후보·결과 안내로 보여 준다.

성격 표시는 이름표가 아니라 **이후 검사를 바꾸는 스위치**다.
- calc_needed : 근로시간·일수에 따라 달라지는 항목 → 계산방법 기재 필요, 없으면 보류 (시행령 제27조의2 제5호)
- ordinary    : 통상시급 후보 계산에 넣어 보는 고정수당 (기본급과 더해 ÷209)
- irregular   : 부정기 지급 → 명세서에서 매월 항목과 구분 권장 (고용노동부 작성례 4-1)
- statutory   : (공제) 법령에 따른 공제인가. 아니면 근로자 동의 등 근거 보관 권장 (근로기준법 제43조제1항 단서)

확장 계획 (같은 틀에 영역만 추가): 2단계 원천징수 실무(과세·비과세 구분, 세목) → 3단계 결산(계정과목 연결).
근거 문구는 docs/12에서 조문·설명자료로 확인한 것만 적는다.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StdItem:
    code: str                 # 표준명 = LineItem.name_std
    kind: str                 # "지급" / "공제"
    desc: str                 # 담당자에게 보여 줄 한 줄 설명
    keywords: tuple = ()      # 원본 헤더에 이 낱말이 들어 있으면 '글자 근거' 후보 (정규화 후 부분 일치)
    calc_needed: bool = False
    ordinary: bool = False
    irregular: bool = False
    statutory: bool = False
    basis: str = ""           # 성격 표시의 근거
    domain: str = "임금명세서"

    def consequences(self) -> list[str]:
        out = []
        if self.calc_needed:
            out.append("근로시간·일수에 따라 달라지는 항목 → 계산방법이 있어야 확정돼요 (시행령 제27조의2 제5호)")
        if self.ordinary:
            out.append("고정수당 → 통상시급 계산 후보에 넣어 봐요")
        if self.irregular:
            out.append("부정기 지급 → 명세서에서 매월 항목과 구분해 보여 줘요 (고용노동부 작성례 4-1)")
        if self.kind == "공제" and not self.statutory:
            out.append("법령에 따른 공제가 아니에요 → 근로자 동의 등 공제 근거를 보관하세요 (근로기준법 제43조제1항 단서)")
        if not out:
            out.append("시간과 무관한 지급 → 금액만 그대로 적어요")
        return out


_CALC = "근로기준법 시행령 제27조의2 제5호 (구성항목별 계산방법), 고용노동부 설명자료"
_M56 = "근로기준법 제56조 (연장·야간·휴일 가산)"
_M43 = "근로기준법 제43조제1항 단서 (법령·단체협약에 따른 공제)"
_M55 = "근로기준법 제55조제1항 (1주 평균 1회 이상 유급휴일), " + _CALC

ITEMS: tuple[StdItem, ...] = (
    # ── 지급
    StdItem("기본급", "지급", "소정근로에 대해 매월(또는 시간당) 정해 지급하는 기본 임금",
            ("기본", "본봉", "월정", "월급", "정액", "기본시급")),
    StdItem("연장근로수당", "지급", "소정근로시간을 넘는 근로에 대한 가산 수당 (통상시급 × 시간 × 1.5)",
            ("연장", "시간외", "초과근무", "초과근로", "잔업", "ot", "overtime"), calc_needed=True, basis=_M56),
    StdItem("야간근로수당", "지급", "오후 10시~오전 6시 근로에 대한 가산 수당 (통상시급 × 시간 × 0.5)",
            ("야간", "심야", "night"), calc_needed=True, basis=_M56),
    StdItem("휴일근로수당", "지급", "휴일 근로에 대한 가산 수당 (8시간 이내 1.5, 초과 2.0)",
            ("휴일근로", "휴일근무", "특근", "holiday"), calc_needed=True, basis=_M56),
    StdItem("주휴수당", "지급", "주 소정근로를 채운 근로자에게 주는 유급 주휴일의 임금 (시급제는 산정 시간 기재 필요)",
            ("주휴", "주휴일", "유급휴일", "weekly"), calc_needed=True, basis=_M55),
    StdItem("직책수당", "지급", "직책·직무에 따라 매월 고정으로 지급하는 수당",
            ("직책", "직무수당", "직급수당", "관리자", "팀장"), ordinary=True),
    StdItem("식대", "지급", "식사 비용으로 매월 지급하는 금액",
            ("식대", "식비", "중식", "석식", "밥", "meal"), ordinary=True),
    StdItem("자가운전보조금", "지급", "본인 차량을 업무에 쓰는 데 대한 보조금",
            ("자가운전", "차량", "운전", "유류"), ordinary=True),
    StdItem("상여금", "지급", "성과·명절 등으로 정기 월급과 따로 지급하는 금액",
            ("상여", "보너스", "성과", "인센티브", "격려", "bonus"), irregular=True, basis="고용노동부 임금명세서 작성례 4-1"),
    StdItem("연차수당", "지급", "사용하지 않은 연차휴가에 대해 지급하는 수당",
            ("연차", "미사용휴가"),
            basis="근로기준법 제60조 (연차 유급휴가) — 미사용 수당의 계산방법 기재 여부는 확인 필요"),
    StdItem("일급", "지급", "일용근로자의 하루 단위 임금 (일당 × 일수)",
            ("일급", "일당", "일용"), calc_needed=True, basis=_CALC),
    StdItem("결근수당", "지급", "원본 양식의 '결근수당' 항목 (결근에 따른 조정분)", ("결근",)),
    StdItem("추가분급여", "지급", "이전 달 차액 등 추가로 지급하는 급여", ("추가분", "소급", "차액")),
    StdItem("기타지급", "지급", "위에 없는, 근로시간과 무관하게 정해진 금액을 지급하는 항목"),
    # ── 공제
    StdItem("국민연금", "공제", "국민연금 근로자 부담분", ("국민연금", "연금"), statutory=True,
            basis=_M43 + " · 국민연금법 제90조제1항 (기여금을 매달 임금에서 공제)"),
    StdItem("건강보험", "공제", "건강보험 근로자 부담분", ("건강",), statutory=True,
            basis=_M43 + " · 국민건강보험법 제77조제3항 (근로자 부담분을 보수에서 공제)"),
    StdItem("장기요양보험", "공제", "장기요양보험 근로자 부담분", ("장기요양", "요양"), statutory=True,
            basis=_M43 + " · 노인장기요양보험법 제8조제2항 (건강보험료와 통합 징수)"),
    StdItem("고용보험", "공제", "고용보험 근로자 부담분", ("고용",), statutory=True,
            basis=_M43 + " · 고용보험 및 산업재해보상보험의 보험료징수 등에 관한 법률 제16조제1항 (고용보험료 원천공제)"),
    StdItem("소득세", "공제", "근로소득에 대해 원천징수하는 소득세 (실무 약칭 갑근세)",
            ("소득세", "갑근세", "근로소득세"), statutory=True,
            basis=_M43 + " · 소득세법 제127조제1항제4호·제134조제1항 (근로소득 원천징수)"),
    StdItem("지방소득세", "공제", "소득세의 10%로 특별징수하는 개인지방소득세 (옛 이름 주민세)",
            ("지방소득세", "지방세", "주민세"), statutory=True,
            basis=_M43 + " · 지방세법 제103조의13제1항 (소득세의 100분의 10 특별징수)"),
    StdItem("건강보험정산", "공제", "건강보험료 연말·중도 정산분", ("건강정산", "건강보험정산"), statutory=True,
            basis=_M43 + " · 국민건강보험법 제77조제3항"),
    StdItem("장기요양정산", "공제", "장기요양보험료 정산분", ("요양정산",), statutory=True,
            basis=_M43 + " · 노인장기요양보험법 제8조제2항"),
    StdItem("학자금상환", "공제", "학자금 대출 원천공제 상환분", ("학자금",), statutory=True,
            basis=_M43 + " · 취업 후 학자금 상환 특별법 제24조제2항 (매월 근로소득 지급 때 원천공제)"),
    StdItem("가불금", "공제", "미리 지급한 임금을 되돌려 받는 공제", ("가불", "선지급", "가지급"),
            basis=_M43 + " — 법령에 따른 공제가 아님 → 동의 등 근거 보관 권장 (docs/12)"),
    StdItem("기타공제", "공제", "위에 없는 공제 (근로자 동의 등 근거 필요)", basis=_M43),
)

BY_CODE = {s.code: s for s in ITEMS}


def items_of(kind: str) -> list[StdItem]:
    return [s for s in ITEMS if s.kind == kind]


# 기존 검사들이 쓰는 묶음을 schema에서 만든다 (한 곳에서만 정한다)
CALC_NEEDED = frozenset(s.code for s in ITEMS if s.calc_needed)
ORDINARY_ALLOWANCES = tuple(s.code for s in ITEMS if s.ordinary)
