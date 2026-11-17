"""급여 레코드 스키마.

모든 금액은 원본 위치(SourceRef)를 가진다. 금액은 코드가 원본에서 읽은 값만 쓴다.
임금명세서 기재사항(근로기준법 시행령 제27조의2)을 채울 수 있는 형태로 둔다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from enum import Enum


class Status(str, Enum):
    CONFIRMED = "확정"      # 근거가 충분해 자동 확정
    REVIEW = "보류"         # 사람이 확인해야 함 (질문 포함)
    UNSUPPORTED = "미지원"  # 이 양식은 아직 못 읽음


class ItemKind(str, Enum):
    PAY = "지급"
    DEDUCTION = "공제"


class IncomeType(str, Enum):
    WAGE = "근로소득"
    DAILY = "일용근로소득"
    BUSINESS = "사업소득"  # 예: 시간강사 3.3% — 임금명세서 대상 아님


@dataclass(frozen=True)
class SourceRef:
    """값이 나온 원본 위치. xlsx는 sheet+cell, csv는 row+col, pdf는 page+bbox."""
    file: str
    sheet: str | None = None
    cell: str | None = None
    row: int | None = None
    col: int | None = None
    page: int | None = None
    raw_text: str | None = None


@dataclass
class Amount:
    value: Decimal | None
    source: SourceRef
    unit: str = "원"          # 원본 단위 근거와 함께 둔다 (예: 천원)
    note: str | None = None   # 정규화 메모 (예: "'-' → 0, 표 범례 근거")


@dataclass
class LineItem:
    kind: ItemKind
    name_raw: str             # 원본 헤더 그대로
    name_std: str | None      # 표준 항목명 (예: 기본급, 국민연금)
    amount: Amount
    calc_basis: str | None = None  # 계산방법 (시간·배율 등, 원본 근거 있을 때만)


@dataclass
class Employee:
    name: str
    birth: str | None = None
    emp_no: str | None = None
    position: str | None = None

    def key(self, workplace: str) -> tuple:
        # 이름 단독 키 금지: 동명이인 존재
        return (workplace, self.name, self.birth or "", self.emp_no or "")


@dataclass
class PayrollRecord:
    workplace: str
    period: str | None          # 귀속월 YYYY-MM, 명시 근거에서만
    period_source: SourceRef | None
    pay_date: str | None
    employee: Employee
    income_type: IncomeType = IncomeType.WAGE
    items: list[LineItem] = field(default_factory=list)
    gross: Amount | None = None
    deduction_total: Amount | None = None
    net: Amount | None = None
    status: Status = Status.REVIEW
    questions: list[str] = field(default_factory=list)  # 보류 사유 / 사람에게 물을 것
