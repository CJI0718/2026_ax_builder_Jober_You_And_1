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
    EXCLUDED = "제외"       # 임금명세서 대상 아님 (예: 사업소득)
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
    """값이 나온 원본 위치. xlsx는 sheet+cell, csv는 row+col, pdf는 page+line."""
    file: str
    sheet: str | None = None
    cell: str | None = None
    row: int | None = None
    col: int | None = None
    page: int | None = None
    raw_text: str | None = None

    def label(self) -> str:
        if self.page is not None:
            return f"p{self.page} {self.row}행 {self.col}열"
        if self.sheet is not None and self.cell:
            return f"'{self.sheet}'!{self.cell}"
        if self.cell:
            return self.cell
        return f"{self.row}행 {self.col}열"

    def short(self) -> str:
        """화면 표시용 짧은 위치 (시트명 생략)."""
        if self.page is not None:
            return f"p{self.page}·{self.row}행"
        if self.sheet is not None and self.cell:
            return self.cell
        return self.cell or f"{self.row}행 {self.col}열"


@dataclass
class Amount:
    value: Decimal | None
    source: SourceRef
    unit: str = "원"          # 원본 단위 근거와 함께 둔다 (예: 천원)
    note: str | None = None   # 정규화 메모 (예: "'원' 제거", "천원×1000")
    edit: dict | None = None  # ver1: 담당자 수정 기록 {orig, by, at, reason} — 원본 위치(source)는 그대로 둔다


@dataclass
class LineItem:
    kind: ItemKind
    name_raw: str             # 원본 헤더 그대로
    name_std: str | None      # 표준 항목명 (예: 기본급, 국민연금)
    amount: Amount
    calc_basis: str | None = None  # 계산방법 — 직원에게 보이는 산식만 (코드가 재현했거나 원본에 적힌 것)
    basis_evidence: str | None = None  # 계산방법의 검증 근거 — 검토자·xlsx 전용, 명세서에는 넣지 않음
    synthetic: bool = False        # 원본 열이 아니라 합계 열에서 만든 항목 (예: 일용 일급)


@dataclass
class AmountGap:
    """원본에서 금액을 읽지 못해 비어 있는 항목. 담당자가 확인하기 전에는 합산하지 않는다."""
    target: str
    question: str
    source: SourceRef
    item: LineItem | None = None


@dataclass
class Employee:
    name: str
    birth: str | None = None
    emp_no: str | None = None
    position: str | None = None
    dept: str | None = None
    join_date: str | None = None
    leave_date: str | None = None
    pay_type: str | None = None

    def key(self, workplace: str) -> tuple:
        # 이름 단독 키 금지: 동명이인 존재
        return (workplace, self.name, self.birth or "", self.emp_no or "")


@dataclass
class Check:
    name: str          # 예: "지급 항목합 = 지급총액"
    ok: bool | None    # None = 비교 불가
    detail: str


@dataclass
class PayrollRecord:
    record_id: str
    file: str
    layout: str                 # 가로표 / 2단헤더 / 2행1인 / 전치형 / 카드형 / PDF
    workplace: str
    workplace_source: str
    period: str | None          # 귀속월 YYYY-MM, 명시 근거에서만
    period_source: str | None
    pay_date: str | None
    pay_date_source: str | None
    employee: Employee
    income_type: IncomeType = IncomeType.WAGE
    section: str | None = None  # 매장·구역 (예: 1층 매장)
    items: list[LineItem] = field(default_factory=list)
    gross: Amount | None = None
    deduction_total: Amount | None = None
    net: Amount | None = None
    attendance: dict[str, Amount] = field(default_factory=dict)  # 근무일수·시간·시급
    memo: str | None = None
    status: Status = Status.REVIEW
    questions: list[str] = field(default_factory=list)  # 보류 사유 / 사람에게 물을 것
    notes: list[str] = field(default_factory=list)      # 참고 메모 (보류 사유 아님)
    checks: list[Check] = field(default_factory=list)
    row_source: SourceRef | None = None
    # 별도 대조표에 인쇄된 금액 쌍. 직원 명세서나 급여 항목에는 넣지 않는다.
    notice_diffs: list[dict] = field(default_factory=list)
    # ver1 검토 계층 (review.py)
    confirmed_by: str | None = None                      # 자동 / 담당자 확인 / 위임 규칙
    actions: list[dict] = field(default_factory=list)    # 이 레코드에 적용된 담당자 조치
    delegated: list[str] = field(default_factory=list)   # 적용된 위임 규칙 설명
    resolved: list[dict] = field(default_factory=list)   # 담당자가 확인해 닫은 보류 사유 {question, reason, by, at}
    rule_origin: bool = False                             # 담당자가 이 레코드에서 직접 위임 규칙을 만들었음
    file_sha: str = ""                                    # 원본 파일 내용 지문 — 파일이 바뀌면 이전 조치를 적용하지 않음
    stale: list[dict] = field(default_factory=list)       # 이전 버전 파일에 했던 조치 (적용 안 함, 표시만)
    escalated: list[str] = field(default_factory=list)    # 담당자 몫이지만 담당자가 '사무소에 묻기'로 넘긴 사유 코드
    # docs/20 검증 층 (audit.py) — 판정(status)을 바꾸지 않는 확인 결과
    audits: list = field(default_factory=list)            # [audit.Audit] 공제검산·유형신호·달력·시점
    context_refs: dict[str, list[SourceRef]] = field(default_factory=dict)  # 원본 직원행의 사업장·월·지급일 칸
    identity_conflicts: dict[str, list[SourceRef]] = field(default_factory=dict)  # 한 직원의 사번 또는 생년월일 후보가 서로 다른 칸
    formula_refs: dict[str, list[SourceRef]] = field(default_factory=dict)  # 금액 대신 계산식만 저장된 칸
    amount_gaps: list[AmountGap] = field(default_factory=list)

    def pay_items(self):
        return [i for i in self.items if i.kind == ItemKind.PAY]

    def deduction_items(self):
        return [i for i in self.items if i.kind == ItemKind.DEDUCTION]
