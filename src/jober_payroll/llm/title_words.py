"""앱과 합성 시험이 공유하는 사전 검토 어휘. 외부 파일에서 동적으로 추가하지 않는다."""
ALIASES = {"기본급": "계약 월보수", "식대": "중식 보조비", "지급총액": "세전 합산분",
           "공제총액": "원천 차감분 합계", "소득세": "국세(급여)", "지방소득세": "지방 원천분",
           "실지급액": "본인계좌 이체분"}
EN = {"기본급": "Contract Pay", "식대": "Lunch support", "지급총액": "All earnings",
      "공제총액": "Withholdings combined", "소득세": "Korean payroll tax", "지방소득세": "City tax withheld",
      "실지급액": "Take home transfer"}
KO = {"기본급": "본봉 지급분", "식대": "중식 지원분", "지급총액": "세전 총보수",
      "공제총액": "원천 차감 총액", "소득세": "근로 원천세(국세)", "지방소득세": "근로 원천세(지방세)",
      "실지급액": "차감 후 계좌 입금분"}
# 첫 비교에 쓰지 않은 표현. 제목별 언어와 어순을 섞되 한 파일의 원본 열 및 정답은 고정한다.
FRESH_KO = {
    "기본급": ("약정 기본 월급", "매월 정해진 본급", "월 기본 보수액"),
    "식대": ("점심 식비 지원금", "급식 보조 수당", "중식비 지급액"),
    "지급총액": ("공제 전 보수 총계", "받을 금액 합계(세전)", "수당 포함 총 지급분"),
    "공제총액": ("떼는 금액 합계", "전체 차감액", "원천 공제액 계"),
    "소득세": ("국세 원천징수분", "근로 소득 원천징수(국세)", "급여분 소득세액"),
    "지방소득세": ("지방세 특별징수분", "급여분 지방 소득세액", "근로 소득 원천징수(지방)"),
    "실지급액": ("차감 뒤 받는 돈", "급여통장 송금액", "공제 후 입금 합계"),
}
FRESH_EN = {
    "기본급": ("Monthly base compensation", "Fixed base wage", "Regular basic salary"),
    "식대": ("Lunch stipend", "Monthly meal subsidy", "Allowance for meals"),
    "지급총액": ("Total before deductions", "Gross remuneration", "Earnings before withholding"),
    "공제총액": ("Sum of all deductions", "Total withheld", "Combined deductions"),
    "소득세": ("National wage income tax", "Income tax withheld (national)", "National tax on earnings"),
    "지방소득세": ("Local income levy", "Income tax withheld (local)", "Municipal income tax"),
    "실지급액": ("Net deposited", "Pay after deductions", "Take-home amount"),
}
