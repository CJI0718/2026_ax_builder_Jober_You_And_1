"""ver1 검토 계층: 담당자 수정·입력·확인 → 처음부터 다시 검산 → 확정.

자동화가 아니라 위임(human-on-the-loop):
- 프로그램이 근거가 있는 건은 확정하고, 근거가 없는 건은 보류 사유를 문장으로 남긴다 (ver0).
- 담당자는 보류 사유에 맞는 조치(값 입력·금액 수정·확인 처리)를 한다. 조치는 원본 데이터 위에 덧씌우는 기록이고,
  적용 후에는 항상 extract → 조치 적용 → verify 를 처음부터 다시 돌린다. 조치가 검산을 통과시키지 못하면 보류가 남는다.
- 같은 판단을 반복하지 않도록, 승인 한 번을 '위임 규칙'으로 저장할 수 있다 (같은 사업장·같은 유형은 다음부터 자동 반영).
- 모든 조치·규칙·확인 요청은 approval_log.jsonl 에 남는다 (내부통제: 누가·언제·무엇을·어떤 근거로).

지키는 선:
- 원본 금액은 코드가 읽은 값을 지우지 않는다. 수정하면 원본 값·원본 위치·사유·수정자를 함께 남긴다.
- '확인 처리'는 담당자가 판단으로 닫을 수 있는 사유(음수 세액, 임시값 각주, 교차 대조 등)에만 허용한다.
  지급일·사업장명·주휴 산정 시간처럼 값이 있어야 하는 사유는 값을 넣어야만 풀린다.
- 금액 차이는 '확인 처리'로 덮을 수 없다. 금액을 고쳐 검산이 맞아야만 풀린다.
- 법정 기재사항(근로기준법 시행령 제27조의2) 6/6을 못 채우면 어떤 조치로도 확정하지 않는다.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import uuid
from dataclasses import dataclass, replace
from decimal import Decimal

from .headers import lookup, norm
from .normalize import parse_amount, valid_birth
from .context import missing_workplace
from .schema import Amount, IncomeType, ItemKind, LineItem, PayrollRecord, SourceRef, Status
from .verify import hours_text, legal_checklist, memo_candidates, won

# ───────────────────────── 보류 사유 분류

OWNER_STAFF = "담당자"     # 회사 담당자가 알고 있거나 정할 수 있는 것
OWNER_OFFICE = "사무소"    # 급여대장을 만든 세무사·노무사 사무소가 답해야 하는 것


@dataclass(frozen=True)
class Kind:
    code: str
    pattern: str
    owner: str
    form: str        # 화면에서 보여 줄 조치 양식
    label: str       # 짧은 이름 (사무소 확인 요청 제목에도 씀)
    hint: str        # 담당자에게 보여 줄 '어떻게 풀리나'


KINDS = [
    Kind("file_scope", r"같은 달에 온 파일의 범위 확인 필요", OWNER_STAFF, "none", "추가 자료·수정본 구분",
         "회사 홈에서 두 파일의 대상 직원을 먼저 대조해 주세요. 결정할 때까지 발송이 보류됩니다."),
    Kind("workplace", r"사업장명 근거", OWNER_STAFF, "workplace", "사업장명",
         "사업장명을 지정하면 풀립니다. 이 파일 전체에 한 번에 적용할 수 있어요."),
    Kind("pay_date", r"임금지급일 근거", OWNER_STAFF, "pay_date", "임금지급일",
         "지급일을 넣으면 풀립니다 (법정 기재사항 2)."),
    Kind("period", r"귀속월 근거", OWNER_STAFF, "period", "귀속월", "귀속월을 넣으면 풀립니다."),
    Kind("unit_conflict", r"금액 단위 표기가 서로 다름|지원하지 않는 금액 단위", OWNER_OFFICE, "none", "금액 단위 불명확",
         "금액을 임의로 환산하지 않았어요. 원 단위로 통일한 급여대장을 받아 새 버전으로 교체하세요."),
    Kind("no_formula_result", r"수식의 계산 결과가 파일에 저장되어 있지", OWNER_OFFICE, "none", "계산 결과 누락",
         "엑셀에서 계산한 뒤 저장한 원본을 요청하세요. 수식만으로는 명세서에 금액을 채우지 않아요."),
    Kind("unread_person", r"금액이 있는데 직원으로 읽지 않은 줄", OWNER_STAFF, "none", "직원 누락 가능성",
         "원본의 인원과 누락된 행을 확인하고 직원마다 성명과 금액이 있는 파일을 다시 올려 주세요."),
    Kind("unread_sheet", r"금액이 있는 직원 표를 읽지 않은 시트", OWNER_OFFICE, "none", "다른 시트에 급여 내역 가능성",
         "누락된 시트의 회사·귀속월과 직원 수를 확인하고, 시트별로 항목명이 있는 파일로 나눠 다시 올려 주세요."),
    Kind("unread_pdf", r"PDF 급여 표의 원본 범위 확인 필요", OWNER_OFFICE, "none", "PDF 원본 대조 필요",
         "전체 쪽수와 각 쪽의 직원·금액 칸을 확인하세요. 일부가 빠졌다면 전체 대장이나 엑셀 파일로 교체하세요."),
    Kind("name_conflict", r"직원 성명 후보가 여러 열", OWNER_OFFICE, "none", "직원 성명 열 충돌",
         "한 줄에 다른 이름이 두 개 이상 있어요. 급여를 받을 직원과 검토자·예금주의 열 제목을 구분한 파일을 요청하세요."),
    Kind("translation_conflict", r"한영 열 제목이 맞지 않음", OWNER_OFFICE, "none", "한영 항목명 충돌",
         "열의 뜻이 다르면 합계가 맞아도 잘못된 항목이 인쇄됩니다. 두 줄의 항목명을 맞춘 원본을 요청하세요."),
    Kind("summary_conflict", r"급여대장과 부서 요약표 근거가 서로 다름", OWNER_OFFICE, "none", "부서 요약표 불일치",
         "같은 회사·월·지급일의 부서별 인원표가 맞는지 확인하고 일치하는 원본을 요청하세요."),
    Kind("summary_company", r"부서 요약표에서 가져온 회사명", OWNER_STAFF, "ack", "요약표 회사명 확인",
         "부서별 인원까지 일치하는 요약표의 회사명입니다. 같은 회사의 상세 대장인지 대조하세요."),
    Kind("attendance_conflict", r"근태 보조 시트|같은 직원·월의 근태가 여러 행", OWNER_OFFICE, "none", "근태표 대조 필요",
         "급여대장과 근태표의 사번·생년월일·귀속월과 시간을 확인해 주세요. 한 직원의 한 달 근태가 한 행에 있는 최종본으로 교체하세요."),
    Kind("layout_verify", r"LLM 배치표로 읽은 표", OWNER_STAFF, "ack", "AI가 연결한 열 확인",
         "왼쪽 원본에서 직원, 지급·공제 항목과 합계의 열이 맞는지 확인해 주세요. 맞으면 대조한 근거를 남기세요."),
    Kind("unknown_tax", r"세금 항목 구분 필요", OWNER_OFFICE, "ack", "세금 항목 확인",
         "공제 합계만으로는 세금 종류를 알 수 없어요. 작성처에 어떤 세금인지 확인하고 근거를 남겨 주세요. 제목이 잘못됐다면 원본을 교체해 주세요."),
    Kind("header_mismatch", r"원본의 항목명과 AI 분류가 다름", OWNER_OFFICE, "none", "원본 항목명 대조",
         "검산이 맞아도 지급·공제 항목이 바뀌었을 수 있어요. 코드 대신 항목명이 적힌 원본으로 교체해 주세요."),
    Kind("header_scope", r"원본 열 제목의 구분이 충돌함", OWNER_OFFICE, "none", "세금·공제 열 제목 확인",
         "국세와 지방세, 공제 전과 공제 후가 구분되는지 확인해 주세요. 작성처에 열 제목이 명확한 원본을 요청해 교체해 주세요."),
    Kind("code_legend", r"원본 코드에 항목명 범례가 없음", OWNER_OFFICE, "ack", "급여 항목 코드 대조",
         "소득세와 지방소득세 열이 바뀌어도 공제 합계는 같아요. 작성처의 코드표로 각 항목을 확인하고 근거를 남겨 주세요. 다르면 항목명이 표기된 원본으로 교체해 주세요."),
    Kind("pattern_check", r"반복 양식의 합계 오류로 배치 대조 필요", OWNER_STAFF, "ack", "반복 양식 원본 대조",
         "다른 직원과 항목 위치가 같은지 원본을 보고 근거를 남겨 주세요. 실제 금액 오류는 별도로 고쳐야 합니다."),
    Kind("slip_scope", r"연속 인쇄한 명세서의 직원별 구역 확인", OWNER_STAFF, "ack", "직원별 명세서 범위",
         "성명부터 실지급액까지 같은 직원의 지급·공제 내역인지 원본과 대조해 주세요."),
    Kind("pdf_page", r"PDF 개인 명세서 대조|PDF 다음 쪽에 항목명이 없어요|PDF 회전 쪽 대조|PDF에 이어진 급여표", OWNER_STAFF, "ack", "PDF 쪽별 항목 대조",
         "해당 쪽의 직원명과 지급·공제 열을 원본과 대조하고 확인한 근거를 남겨 주세요."),
    Kind("pdf_incomplete", r"(?:PDF|TIFF?)에 읽지 못한 급여표 후보가 있어요", OWNER_OFFICE, "none", "누락 가능성이 있는 쪽",
         "직원 수와 항목을 확인하고, 각 쪽에 제목과 항목이 모두 있는 급여대장을 요청해 주세요."),
    Kind("paragraph", r"문단으로 작성된 급여대장", OWNER_STAFF, "ack", "문단별 항목 순서 확인",
         "빈 문단을 제외한 순서로 표시했어요. 직원 한 명의 원본 문단과 각 항목 순서를 대조해 주세요."),
    Kind("mixed_doc", r"급여표의 바깥 틀이나 문단", OWNER_STAFF, "ack", "표와 문단의 직원 범위",
         "표 안의 표 또는 문단으로 이어진 급여표입니다. 원본의 직원과 항목 순서를 한 명씩 대조해 주세요."),
    Kind("doc_title", r"급여표별 제목이 달라요", OWNER_STAFF, "ack", "표별 사업장과 날짜",
         "직원 바로 위 제목과 사업장·귀속월·지급일이 일치하는지 대조하세요. 소속이 불명확하면 나눠 저장한 파일을 요청하세요."),
    Kind("doc_section", r"문서에 읽지 못한 급여 구역", OWNER_OFFICE, "none", "읽지 못한 급여 구역",
         "각 표에 사업장·귀속월·지급일과 항목명이 있는지 확인하고 구역별 원본을 요청해 주세요."),
    Kind("doc_incomplete", r"문서의 일부 급여표에 합계", OWNER_OFFICE, "none", "일부 표에 합계 누락",
         "지급총액, 공제총액, 실지급액이 모두 표시된 대장을 요청해 주세요."),
    Kind("pending_adjustment", r"정산 대기 금액이 있어요", OWNER_OFFICE, "none", "정산 대기 금액",
         "대상 직원과 귀속월이 확인되면 정산 결과를 반영한 급여대장으로 교체해 주세요."),
    Kind("partial_block", r"여러 줄 급여대장에서 일부 줄만 읽었어요", OWNER_OFFICE, "none", "누락된 급여 항목",
         "직원마다 지급과 공제 내역이 모두 보이도록 한 줄로 정리한 급여대장을 요청해 주세요."),
    Kind("block_layout", r"여러 줄 급여대장 배치 확인|한 칸에 여러 값이 있음", OWNER_STAFF, "ack", "직원별 여러 줄 대조",
         "직원 한 명의 지급·공제와 실지급액이 어느 줄까지 이어지는지 원본과 나란히 확인하세요."),
    Kind("source_identity", r"직원 식별 정보가 서로 다름|직원 식별 정보가 없고 참고용", OWNER_OFFICE, "none", "직원 식별 정보 대조",
         "현재 직원의 생년월일과 사번이 어떤 칸인지 작성처에 물어보고, 식별 정보가 분명한 원본으로 교체하세요."),
    Kind("layout_identity", r"새 양식에서 생년월일·사번|생년월일 형식이 맞지", OWNER_STAFF, "identity", "직원 식별 정보",
         "직원 명부에서 생년월일을 확인한 뒤 입력하세요. 이름만으로 다른 달의 기록과 연결하지 않아요."),
    Kind("dup_name", r"같은 이름이 둘", OWNER_STAFF, "identity", "동명이인 구분",
         "생년월일을 넣어 같은 이름의 직원을 구분하면 풀립니다."),
    Kind("weekly_hours", r"산정 시간\(주휴시간", OWNER_STAFF, "weekly_hours", "주휴 산정 시간",
         "근로계약서의 주 소정근로시간(원본에 시급이 없으면 시급도)을 넣으면 프로그램이 주휴수당을 다시 계산해 원본 금액과 맞을 때만 확정합니다. "
         "계약서로 계산이 안 맞으면 '사무소에 묻기'로 확인 요청문에 넣으세요."),
    Kind("hours", r"계산방법 근거\(시간\)가 원본에 없음", OWNER_OFFICE, "hours", "연장·야간·휴일 근로시간",
         "근로시간을 넣으면 프로그램이 수당을 다시 계산해 원본 금액과 맞을 때만 확정합니다."),
    Kind("reproduce", r"재현하지 못함", OWNER_OFFICE, "calc_basis", "수당 계산방법",
         "사무소에서 받은 계산방법을 적으면 풀립니다."),
    Kind("prorate", r"일할 계산", OWNER_OFFICE, "calc_basis", "기본급 일할 계산방법",
         "사무소에서 받은 계산방법(예: 월급 ÷ 30 × 근무일수)을 적으면 풀립니다."),
    Kind("memo", r"메모 .*후보", OWNER_STAFF, "memo", "메모에 적힌 누락 항목",
         "후보 항목을 승인하면 항목이 추가되고 다시 검산합니다. 같은 사업장의 같은 유형을 위임 규칙으로 저장할 수 있어요."),
    Kind("missing_id", r"이 행만 비어 있음", OWNER_STAFF, "identity", "식별 정보 누락",
         "다른 직원은 생년월일·사번이 있는데 이 행만 없어요. 실제 직원이면 생년월일을 넣으세요. "
         "직원이 아닌 줄(테스트·메모)이면 보류인 채로 두면 명세서가 나가지 않아요. 사무소에 고친 파일을 요청하세요."),
    Kind("unread_cell", r"헤더 없는 칸에 숫자", OWNER_STAFF, "ack", "헤더 없는 숫자 칸",
         "헤더가 없어 읽지 않은 숫자예요. 빠진 지급·공제 항목이면 사무소에 확인해 고친 파일을 받으세요. "
         "명세서와 무관한 메모·계산용 숫자면 근거를 적고 '확인 처리'로 닫으세요."),
    Kind("annual_unused", r"연차미사용수당의 계산방법", OWNER_STAFF, "annual", "연차수당 성격·계산방법",
         "미사용 일수에 따라 주는 수당이면 계산방법(예: 통상시급 × 8시간 × 미사용 3일)을 적어야 확정돼요. "
         "매월 정액으로 미리 주는 고정 연차수당이면 '고정 연차수당으로 바꾸기'를 누르세요 (계산방법 불필요)."),
    Kind("inferred_pay", r"열 역할 추론: .*지급 항목", OWNER_STAFF, "item_std", "처음 보는 지급 항목",
         "이름이 사전에 없는 열을 합계가 맞아서 지급 항목으로 읽었어요. 아래 후보 중 어떤 항목인지 골라 주세요. "
         "고른 항목에 따라 계산방법 필요 여부 등 이후 검사가 달라져요. 모르겠으면 사무소에 물어보세요."),
    Kind("pay_sum", r"지급 항목합과 지급총액", OWNER_OFFICE, "amount", "지급 합계 차이",
         "틀린 금액을 고쳐 검산이 맞아야 풀립니다."),
    Kind("ded_sum", r"공제 항목합과 공제총액", OWNER_OFFICE, "amount", "공제총액 합계 수식",
         "틀린 금액(공제총액 또는 항목)을 고쳐 검산이 맞아야 풀립니다."),
    Kind("net", r"실지급액과 다름", OWNER_OFFICE, "amount", "실지급액 차이", "틀린 금액을 고쳐 검산이 맞아야 풀립니다."),
    Kind("no_gross", r"지급총액 열이 없어", OWNER_OFFICE, "amount", "지급총액 없음", "지급총액을 넣어야 풀립니다."),
    Kind("nonnumeric", r"칸이 숫자가 아님", OWNER_OFFICE, "amount", "숫자가 아닌 금액 칸", "금액을 넣어야 풀립니다."),
    Kind("negative", r"음수", OWNER_OFFICE, "ack", "음수 세액(환급 여부)",
         "사무소에 환급·정산인지 확인한 뒤 '확인 처리'로 닫을 수 있어요."),
    Kind("provisional", r"임시값", OWNER_OFFICE, "ack", "임시 금액 확정 여부",
         "① 고친 급여대장 파일을 받으면 파일 화면에서 '새 버전으로 교체' ② 금액만 받으면 위 읽은 값에서 소득세를 고치세요 "
         "(지방소득세·공제총액·실지급액 후보가 같이 나와요) ③ 지금 금액이 확정이라는 회신이면 근거를 적고 '확인 처리'."),
    Kind("cross_identity", r"다른 장부와 직원 식별 근거가 충돌함|동일인 여부 미확인", OWNER_OFFICE, "none", "장부 간 직원 식별 확인",
         "같은 이름으로 적힌 행의 생년월일과 사번을 확인해 주세요. 정보가 빠졌다면 식별 근거가 있는 원본으로 교체하세요."),
    Kind("cross", r"다른 (?:금액으로|지급일로) 있음", OWNER_OFFICE, "ack", "같은 직원의 장부 간 차이",
         "어느 파일이 맞는지 확인한 뒤 '확인 처리'로 닫을 수 있어요."),
    Kind("unclassified", r"분류 못 한 열", OWNER_STAFF, "ack", "분류 못 한 열",
         "지급·공제 어디에도 넣지 않은 열입니다. 명세서에 넣지 않아도 되면 '확인 처리'로 닫으세요."),
    Kind("legal", r"법정 기재사항 6/6 미충족", OWNER_STAFF, "none", "법정 기재사항",
         "비어 있는 기재사항을 채워야 확정됩니다."),
    Kind("total_row", r"합계 행\(.*\)과 직원 금액 합이 다름", OWNER_STAFF, "ack", "합계 행 대조",
         "원본 표의 합계(소계) 행과 직원 금액의 합이 달라요. 빠진 직원 행(퇴사자·성명 칸이 빈 행 등)이나 잘못 읽은 금액이 있는지 "
         "원본과 대조해 다른 칸은 고치고, 원본 합계 행이 틀린 것이면 근거를 적고 '확인 처리'로 닫으세요."),
    Kind("scale", r"1억 원 이상 — ", OWNER_STAFF, "ack", "금액 단위 확인",
         "월 지급액이 1억 원을 넘어요. '천원' 표기가 있는데 금액은 원 단위로 적혔거나 자릿수가 틀렸을 수 있어요. "
         "원본과 대조해 단위가 맞으면 근거를 적고 '확인 처리'로 닫고, 틀리면 사무소에 원본 확인을 요청하세요."),
    Kind("fraction", r"원 단위 아래 소수가 있음", OWNER_STAFF, "ack", "소수 금액 확인",
         "원 단위 아래 소수가 있는 금액이에요. 천 단위를 마침표로 적은 파일(유럽식 설정 CSV 등)이면 금액이 1000분의 1로 읽혔을 수 있어요. "
         "원본과 대조해 맞으면 근거를 적고 '확인 처리'로 닫고, 틀리면 원본(엑셀)을 다시 받으세요."),
    Kind("formula_link", r"수식이 다른 직원의 금액 칸", OWNER_OFFICE, "ack", "다른 직원 칸 참조",
         "합계가 맞아도 참조한 직원이 다를 수 있어요. 작성처에 수식과 대상 직원을 확인하세요. "
         "잘못 연결됐다면 수정본을 요청하고, 의도한 참조라면 확인 근거를 남겨 주세요."),
    Kind("formula_override", r"수식이 아니라 숫자를 직접 입력함", OWNER_OFFICE, "ack", "수식 대신 직접 입력",
         "같은 열의 다른 직원은 수식(예: 시급×시간)으로 계산되는데 이 칸만 숫자를 직접 쳐 넣었어요. 항목 금액은 합계 검산으로 "
         "잡히지 않아서 물어요. 고친 이유를 확인했으면 근거를 적고 '확인 처리', 틀렸으면 금액을 고치세요."),
    Kind("hidden_row", r"원본 엑셀에서 숨긴 행", OWNER_STAFF, "ack", "숨긴 행",
         "원본 엑셀에서 숨겨 둔 행이에요. 퇴사자나 지난달 행일 수 있어요. 이번 달 대상이면 근거를 적고 '확인 처리', "
         "대상이 아니면 이 직원을 제외하세요."),
    Kind("hidden_col", r"숨긴 열의 금액", OWNER_STAFF, "ack", "숨긴 열 금액",
         "원본 엑셀에서 숨긴 열의 금액도 읽었어요. 이번 달 지급·공제에 들어가는 열이 맞는지 확인하세요."),
    Kind("doc_strike", r"문서 원본에 취소선", OWNER_STAFF, "ack", "문서 취소선 확인",
         "한글·Word 원본의 해당 칸을 확인하세요. 이번 급여 대상이 맞으면 한 명씩 근거를 남기고, 금액이 바뀌었다면 최종본을 요청하세요."),
    Kind("strike", r"취소선", OWNER_STAFF, "ack", "취소선 표시",
         "원본에서 취소선을 그은 행·칸이에요. 보통 '빼라'는 표시예요. 대상이 아니면 제외하고, 대상이면 근거를 적고 '확인 처리'로 닫으세요."),
    Kind("color_mark", r"색으로 표시된 칸", OWNER_STAFF, "ack", "색 표시 칸",
         "같은 열의 다른 칸과 다른 색으로 칠해진 칸이에요. 이번 달 고친 금액이라는 표시인 경우가 많아요. "
         "고친 이유를 확인했으면 근거를 적고 '확인 처리'로 닫으세요."),
    Kind("dup_person", r"같은 직원\(성명·생년월일\)이 같은 달에", OWNER_STAFF, "ack", "같은 직원 중복",
         "같은 사람이 같은 달에 두 번 들어 있어요 (시트를 복사해 두었거나 수정 전 표가 남은 경우). 맞는 쪽 하나만 남기고 "
         "다른 쪽은 제외하세요. 명세서가 두 번 나가지 않게 둘 다 멈춰 두었어요."),
    Kind("block_month", r"블록 제목 .*을 말함", OWNER_OFFICE, "ack", "다른 달·소급분 표",
         "표 위 제목에 다른 달이나 소급분이 적혀 있어요. 이번 달 정기 급여로 봐도 되는지 사무소에 확인하고, 맞으면 근거를 적어 "
         "'확인 처리', 소급분이면 귀속월을 고치세요."),
    Kind("masked_name", r"성명 일부가 가려져", OWNER_OFFICE, "ack", "가린 이름",
         "원본에 이름 일부가 가려져(예: 김*우) 있어요. 명세서에는 실명이 들어가야 하니 사무소에 실명을 확인하세요."),
    Kind("ocr_scan", r"스캔본\(OCR\)", OWNER_STAFF, "ack", "스캔본 금액 대조",
         "표는 글자 인식 결과라 숫자가 다를 수 있어요. 원본 파일에서 성명·날짜·금액을 한 칸씩 대조해 다른 값은 고치고, "
         "모두 맞으면 근거(예: '원본 이미지와 대조')를 적고 '확인 처리'로 닫으세요. 가능하면 사무소에 엑셀·PDF 원본을 요청하세요."),
]
_OTHER = Kind("other", "", OWNER_STAFF, "ack", "기타", "내용을 확인한 뒤 '확인 처리'로 닫을 수 있어요.")
ACKABLE = {k.code for k in KINDS if k.form == "ack"} | {"other"}
INDIVIDUAL_ACK = {
    "other": "기타 사유는 같은 직원의 질문도 하나씩 대조한 뒤 확인해 주세요.",
    "formula_link": "다른 직원을 참조한 수식은 직원별로 각 칸의 근거를 확인해 주세요.",
    "slip_scope": "직원마다 명세서의 시작과 끝이 달라요. 원본 범위를 한 명씩 확인해 주세요.",
    "pdf_page": "PDF의 쪽마다 직원과 항목 위치가 다를 수 있어요. 원본과 한 명씩 대조해 주세요.",
    "doc_strike": "문서에서 취소선을 표시한 직원과 항목을 한 명씩 대조해 주세요.",
    "paragraph": "직원마다 문단의 칸이 다를 수 있어요. 한 명씩 항목 순서를 확인해 주세요.",
    "mixed_doc": "원본 표와 문단에서 직원별로 각 칸을 확인해 주세요.",
    "doc_title": "표마다 사업장이나 날짜가 달라요. 직원별로 소속과 지급일을 대조해 주세요.",
    "ocr_scan": "스캔본은 직원마다 잘못 읽은 칸이 다를 수 있어요. 이름과 금액을 한 명씩 대조해 주세요.",
}
# 금액은 맞지만 법정 기재사항 5(계산방법·시간 수)만 원본에 없어 보류한 사유. 사장님이 '그냥 보내기'로 닫을 수 있다
# (2026-12-15 팀 결정, docs/05) — 금액 검산·합계·식별 사유는 여기 넣지 않는다 (그건 고쳐야 풀린다)
WAIVABLE = {"hours", "reproduce", "prorate", "weekly_hours"}
WAIVED_BY = "사장님 결정 (계산방법 미기재로 발송)"
WAIVED_NOTE = ("계산방법(근로시간 수)이 원본에 없어 적지 못한 채 발송 — 사장님이 경고를 보고 결정. "
               "법정 기재사항 5 누락이라 과태료 대상이 될 수 있음 (근로기준법 시행령 제27조의2 제5호)")


def waived(rec) -> bool:
    return any(a.get("op") == "ack" and a.get("args", {}).get("code") in WAIVABLE for a in rec.actions)


def classify(question: str) -> Kind:
    for k in KINDS:
        if re.search(k.pattern, question):
            return k
    return _OTHER


# ───────────────────────── 저장소

def _now():
    return dt.datetime.now().isoformat(timespec="seconds")


def file_sha(path: str) -> str:
    """파일 내용 지문. 같은 이름으로 고친 급여대장을 다시 올리면 값이 바뀐다."""
    import hashlib
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


def parse_won(text) -> Decimal:
    """직접 수정에서 잘못 놓인 쉼표나 단위 때문에 금액이 달라지지 않게 한다."""
    s = str(text if text is not None else "").strip().removesuffix("원").strip()
    if (len(s) > 40 or not re.fullmatch(r"-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?", s)
            or len(s.split(".")[0].replace(",", "").lstrip("-")) > 24 or len(s.partition(".")[2]) > 24):
        raise ValueError("금액으로 읽을 수 없어요. 123,000 또는 123000처럼 입력해 주세요.")
    return Decimal(s.replace(",", ""))


def parse_hours(text, *, days=False) -> Decimal:
    from .normalize import parse_hours as parse_attendance
    s = str(text if text is not None else "").strip()
    v = parse_attendance(s, days=days).value if len(s) <= 20 else None
    if v is None:
        if days:
            raise ValueError("근무일수는 22 또는 22일처럼 입력해 주세요.")
        raise ValueError("시간으로 읽을 수 없어요. 8.5 또는 8시간 30분처럼 입력해 주세요.")
    if v < 0 or v > 400:
        raise ValueError(f"시간 범위를 벗어났어요: {text!r}")
    return v


DEFAULT_SETTINGS = {
    "display_name": "",          # 명세서에 보일 회사명 (비우면 원본 사업장명)
    "color": "#1d2433",          # 제목·선 색
    "logo": "",                  # outputs/review/logos/ 안 파일명
    "footer": "",                # 하단 안내 문구 (예: 문의처)
    "show_dept": True,           # 부서·직급 줄
    "show_pay_date_top": True,   # 상단에 지급일 크게
    "show_attendance_always": False,  # 근태 칸이 비어도 표시
}

# 법정 기재사항 — 회사별 설정과 상관없이 항상 표시 (끌 수 없음)
LEGAL_LOCKED = [
    "근로자를 특정할 수 있는 정보 (성명·생년월일 또는 사원번호)",
    "임금지급일",
    "임금 총액",
    "임금 구성항목별 금액",
    "구성항목별 계산방법 (연장·야간·휴일 근로시간 수 포함)",
    "공제 항목별 금액과 총액",
]


class Store:
    """outputs/review/ 아래 state.json(현재 조치·규칙·설정) + approval_log.jsonl(모든 이력, 추가만)."""

    def __init__(self, root: str):
        self.root = root
        self.state_path = os.path.join(root, "state.json")
        self.log_path = os.path.join(root, "approval_log.jsonl")
        self.logo_dir = os.path.join(root, "logos")
        self.data = {"actions": [], "rules": [], "settings": {}, "inquiries": [], "hidden_files": []}
        if os.path.exists(self.state_path):
            with open(self.state_path, encoding="utf-8") as f:
                self.data.update(json.load(f))

    # 저장
    def _save(self):
        os.makedirs(self.root, exist_ok=True)
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.state_path)

    def log(self, event: dict):
        os.makedirs(self.root, exist_ok=True)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(at=_now(), **event), ensure_ascii=False, default=str) + "\n")

    def read_log(self):
        if not os.path.exists(self.log_path):
            return []
        with open(self.log_path, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]

    # 조치
    @property
    def actions(self):
        return self.data["actions"]

    @property
    def rules(self):
        return self.data["rules"]

    def add_action(self, op: str, target: dict, args: dict, by: str, reason: str, context: dict | None = None) -> dict:
        a = {"id": uuid.uuid4().hex[:8], "at": _now(), "by": by or "담당자", "reason": reason or "",
             "op": op, "target": target, "args": args, "ctx": context or {}}
        self.actions.append(a)
        self._save()
        self.log({"event": "조치", "action_id": a["id"], "by": a["by"], "op": op, "target": target, "args": args,
                  "reason": a["reason"], **(context or {})})
        return a

    def undo_action(self, aid: str, by: str):
        a = next((x for x in self.actions if x["id"] == aid), None)
        if a is None:
            return None
        self.data["actions"] = [x for x in self.actions if x["id"] != aid]
        self._save()
        self.log({**a.get("ctx", {}), "event": "조치 취소", "action_id": aid, "by": by or "담당자", "op": a["op"],
                  "target": a["target"], "args": a["args"], "reason": f"취소한 조치의 사유: {a['reason']}" if a["reason"] else ""})
        return a

    def add_rule(self, rtype: str, params: dict, by: str, reason: str, origin: dict) -> dict:
        r = {"id": "R" + uuid.uuid4().hex[:5], "at": _now(), "by": by or "담당자", "reason": reason or "",
             "type": rtype, "params": params, "origin": origin}
        self.rules.append(r)
        self._save()
        self.log({"event": "위임 규칙 저장", "rule_id": r["id"], "by": r["by"], "type": rtype, "params": params,
                  "reason": r["reason"], "origin": origin})
        return r

    def remove_rule(self, rid: str, by: str):
        r = next((x for x in self.rules if x["id"] == rid), None)
        if r is None:
            return None
        self.data["rules"] = [x for x in self.rules if x["id"] != rid]
        self._save()
        self.log({"event": "위임 규칙 삭제", "rule_id": rid, "by": by or "담당자", "type": r["type"], "params": r["params"]})
        return r

    # 파일 빼기·교체 (미리 불러온 시험 파일은 지우지 않고 목록에서만 뺀다)
    @property
    def hidden_files(self):
        return self.data.setdefault("hidden_files", [])

    def hide_file(self, file: str):
        if file not in self.hidden_files:
            self.hidden_files.append(file)
            self._save()

    def unhide_file(self, file: str):
        if file in self.hidden_files:
            self.hidden_files.remove(file)
            self._save()

    # 회사별 명세서 설정
    def settings(self, workplace: str) -> dict:
        return {**DEFAULT_SETTINGS, **self.data["settings"].get(workplace, {})}

    def save_settings(self, workplace: str, values: dict, by: str):
        before = self.settings(workplace)
        self.data["settings"][workplace] = {k: values.get(k, before[k]) for k in DEFAULT_SETTINGS}
        self._save()
        changed = {k: v for k, v in self.data["settings"][workplace].items() if before.get(k) != v}
        if changed:
            self.log({"event": "명세서 설정 변경", "by": by or "담당자", "workplace": workplace, "changed": changed})

    # docs/20: 사업장 정보 (4대보험 맞춰보기 탭) — 상시근로자 수·사업자 형태·두루누리 지원
    @property
    def profiles(self) -> dict:
        return self.data.setdefault("profiles", {})

    def save_profile(self, workplace: str, values: dict, by: str):
        before = dict(self.profiles.get(workplace, {}))
        self.profiles[workplace] = values
        self._save()
        changed = {k: v for k, v in values.items() if before.get(k) != v}
        if changed:
            self.log({"event": "사업장 정보 변경", "by": by or "담당자", "workplace": workplace, "changed": changed})

    # 사무소 확인 요청
    def record_inquiry(self, file: str, workplace: str, channel: str, n: int, by: str, text: str, kind: str = "보류 사유",
                       to: str = "", *, revision: str = ""):
        ref = {"revision": revision} if revision else {}
        self.data["inquiries"].append({"at": _now(), "file": file, "workplace": workplace, "channel": channel,
                                       "n": n, "by": by or "담당자", "kind": kind, "to": to, **ref})
        self._save()
        self.log({"event": "사무소 확인 요청 (모의)", "by": by or "담당자", "file": file, "workplace": workplace,
                  "channel": channel, "n": n, "text": text, "office": to, **ref})

    def inquiries_for(self, file: str):
        return [x for x in self.data["inquiries"] if x["file"] == file]


# ───────────────────────── 조치 적용 (extract 직후, verify 전)

def _human_ref(rec, by):
    return SourceRef(rec.file, cell=f"담당자 입력({by})")


def _find_item(rec, key: str):
    """key = '지급:원본항목명' / '공제:원본항목명'."""
    kind, _, raw = key.partition(":")
    items = [i for i in rec.items if i.kind.value == kind and i.name_raw == raw]
    return items[0] if len(items) == 1 else None


def check_target(rec, key, *, pay_only=False):
    gaps = [x for x in rec.amount_gaps if x.target == key]
    if gaps:
        if (pay_only or len(gaps) != 1
                or any(f"{i.kind.value}:{i.name_raw}" == key for i in rec.items)):
            raise ValueError("같은 이름의 열이 있거나 아직 금액을 읽지 못했어요. 각 칸이 구분된 원본을 요청해 주세요.")
        return
    if not pay_only and key in ("gross", "deduction_total", "net"):
        return
    item = _find_item(rec, key or "")
    if item is None or (pay_only and item.kind != ItemKind.PAY):
        raise ValueError("수정할 항목을 하나로 찾지 못했어요. 같은 이름의 열이 있는지 확인해 주세요.")


def _set_amount(rec, target: str, value: Decimal, a: dict):
    edit = {"orig": None, "by": a["by"], "at": a["at"], "reason": a["reason"], "action_id": a["id"]}
    gap = next((x for x in rec.amount_gaps if x.target == target), None)
    if gap:
        try:
            check_target(rec, target)
        except ValueError:
            return False
        if gap.item:
            if gap.item.kind == ItemKind.PAY and rec.income_type == IncomeType.DAILY:
                rec.items = [i for i in rec.items if not (i.synthetic and i.name_raw == "지급총액(일급)")]
            rec.items.append(gap.item)
        rec.amount_gaps.remove(gap)
        if gap.question in rec.questions:
            rec.questions.remove(gap.question)
        edit["unread"] = True

    def track(old):
        previous = None if old is None or old.value is None else str(old.value)
        if old and old.edit:
            edit["orig"] = old.edit["orig"]
            edit["previous"] = previous
            if old.edit.get("unread"):
                edit["unread"] = True
        else:
            edit["orig"] = previous

    def replacement(src):
        origin = "원본 표기 확인" if edit.get("unread") else f"원본 {won(edit['orig'])}"
        return Amount(value, src, unit="원", note=f"담당자 수정 ({origin})", edit=edit)

    if target in ("gross", "deduction_total", "net"):
        old = getattr(rec, target)
        track(old)
        src = old.source if old is not None else _human_ref(rec, a["by"])
        setattr(rec, target, replacement(src))
        return True
    item = _find_item(rec, target)
    if item is None:
        return False
    track(item.amount)
    item.amount = replacement(item.amount.source)
    return True


def _apply_op(rec: PayrollRecord, a: dict) -> bool:
    op, args, by = a["op"], a["args"], a["by"]
    tag = f"담당자 {by} · {a['at'][:16].replace('T', ' ')}" + (f" · {a['reason']}" if a["reason"] else "")
    if op == "set_workplace":
        if rec.workplace_source and not missing_workplace(rec.workplace):
            return False
        rec.workplace, rec.workplace_source = args["value"], f"담당자 지정 ({tag})"
    elif op == "set_pay_date":
        if rec.pay_date and a["target"].get("only_missing"):
            return False
        rec.pay_date, rec.pay_date_source = args["value"], f"담당자 입력 ({tag})"
    elif op == "set_period":
        rec.period, rec.period_source = args["value"], f"담당자 입력 ({tag})"
    elif op == "set_birth":
        if "생년월일" in rec.identity_conflicts:
            return False
        rec.employee.birth = args["value"]
        rec.questions = [q for q in rec.questions if classify(q).code not in ("layout_identity", "missing_id")]
    elif op == "set_att":
        unit = "원" if args["key"] == "시급" else ("일" if args["key"] == "근무일수" else "시간")
        rec.attendance[args["key"]] = Amount(Decimal(args["value"]), _human_ref(rec, by), unit=unit, note=tag)
    elif op == "escalate":
        rec.escalated.append(args["code"])
    elif op == "set_amount":
        return _set_amount(rec, args["target"], Decimal(args["value"]), a)
    elif op == "add_item":
        kind = ItemKind(args["kind"])
        rec.items.append(LineItem(kind, args["name"], args.get("std") or args["name"],
                                  Amount(Decimal(args["value"]), SourceRef(rec.file, cell=f"메모 근거 '{args.get('basis', '')}'"),
                                         note=f"담당자 승인 ({tag})",
                                         edit={"orig": None, "by": by, "at": a["at"], "reason": a["reason"], "action_id": a["id"]}),
                                  synthetic=True))
    elif op == "set_calc_basis":
        item = _find_item(rec, args["item"])
        if item is None:
            return False
        item.calc_basis = args["text"]
        item.basis_evidence = f"담당자 기재 — {tag}"
    elif op == "set_item_std":
        item = _find_item(rec, args["item"])
        if item is None or not can_rechoose(item.name_std, args["std"]):
            return False
        _set_std(rec, item, args["std"])
    elif op == "ack":
        return True   # verify 뒤에 처리
    else:
        return False
    return True


def _target_match(a: dict, rec: PayrollRecord) -> bool:
    t = a["target"]
    if "rid" in t:
        return t["rid"] == rec.record_id
    if "file" in t:
        return t["file"] == rec.file
    return False


def _same_version(a: dict, rec: PayrollRecord) -> bool:
    """조치를 한 때의 파일 내용과 지금 파일이 같은가. 다르면(고친 대장을 같은 이름으로 다시 올림) 적용하지 않는다."""
    sha = a["target"].get("sha")
    return not sha or not rec.file_sha or sha == rec.file_sha


def _rule_memo(rec, rule) -> bool:
    p = rule["params"]
    if rec.workplace != p["workplace"] or not rec.memo or rec.gross is None or rec.gross.value is None:
        return False
    diff = rec.gross.value - sum((i.amount.value for i in rec.pay_items() if i.amount.value is not None), Decimal(0))
    for word, v in memo_candidates(rec.memo, diff):
        hit = lookup(word)
        if hit and hit[1] == p["std"] and v > 0:
            rec.items.append(LineItem(ItemKind.PAY, word, p["std"],
                                      Amount(v, SourceRef(rec.file, cell=f"메모 근거 '{rec.memo}'"),
                                             note=f"위임 규칙 {rule['id']} 자동 반영"), synthetic=True))
            rec.delegated.append(f"{rule['id']}: 메모 '{rec.memo}' → {p['std']} {won(v)}원 추가 "
                                 f"({rule['by']} 승인 {rule['at'][:10]})")
            return True
    return False


def _rule_weekly(rec, rule) -> bool:
    p = rule["params"]
    e = rec.employee
    if (rec.workplace, e.name) != (p["workplace"], p["name"]):
        return False
    # 이전에 이름만으로 저장한 규칙은 다른 사람에게 적용하지 않는다.
    if not p.get("birth") and not p.get("emp_no"):
        return False
    if p.get("birth") and (not valid_birth(e.birth, rec.period) or e.birth != p["birth"]):
        return False
    if p.get("emp_no") and e.emp_no != p["emp_no"]:
        return False
    if "주근무시간" in rec.attendance:
        return False
    src = SourceRef(rec.file, cell=f"위임 규칙 {rule['id']}")
    note = f"근로계약서 ({rule['by']} 승인 {rule['at'][:10]})"
    rec.attendance["주근무시간"] = Amount(Decimal(p["hours"]), src, unit="시간", note=note)
    rate = ""
    if p.get("rate") and "시급" not in rec.attendance:       # 원본에 시급이 있으면 원본을 쓴다
        rec.attendance["시급"] = Amount(Decimal(p["rate"]), src, unit="원", note=note)
        rate = f" · 시급 {won(p['rate'])}원"
    rec.delegated.append(f"{rule['id']}: {p['name']} 주 소정근로시간 {hours_text(p['hours'])}{rate} ({rule['by']} 승인 {rule['at'][:10]})")
    return True


def _set_std(rec, item, std):
    """처음 보는 지급 항목에 표준 항목을 연결하고, '성격 확인' 보류 사유를 닫는다 (이후 검사는 다시 돈다)."""
    item.name_std = std
    rec.questions = [q for q in rec.questions if not q.startswith(f"열 역할 추론: '{item.name_raw}' →")]


# 사전으로 읽은 표준 항목 중 담당자가 바꿀 수 있는 것: 이름만으로 성격을 알 수 없는 경우만
RECHOOSE = {"연차미사용수당": {"연차수당"}}


def can_rechoose(current, new) -> bool:
    return current is None or new in RECHOOSE.get(current, ())


def _rule_column(rec, rule) -> bool:
    """같은 사업장에서 같은 헤더(정규화)의 처음 보는 지급 항목 → 담당자가 고른 표준 항목.
    산술 추론이 이번 달에도 '지급 항목'이라고 확인한 열에만 적용한다 (숫자가 안 맞으면 규칙이 붙지 않음)."""
    p = rule["params"]
    if rec.workplace != p["workplace"]:
        return False
    hit = False
    for i in rec.items:
        if (i.kind.value == p["kind"] and can_rechoose(i.name_std, p["std"]) and not i.synthetic
                and norm(i.name_raw) == p["header"]):
            _set_std(rec, i, p["std"])
            rec.delegated.append(f"{rule['id']}: 열 '{i.name_raw}' → {p['std']} ({rule['by']} 승인 {rule['at'][:10]})")
            hit = True
    return hit


_RULES = {"memo_item": _rule_memo, "weekly_hours": _rule_weekly, "column_std": _rule_column}

OP_LABELS = {
    "set_workplace": "사업장명 지정", "set_pay_date": "지급일 입력", "set_period": "귀속월 입력",
    "set_birth": "생년월일 입력", "set_att": "근태 입력", "set_amount": "금액 수정", "add_item": "항목 추가(메모 승인)",
    "set_calc_basis": "계산방법 기재", "set_item_std": "지급 항목 지정", "ack": "확인 처리", "escalate": "사무소에 묻기", "confirm_final": "세무사 확정본 확인",
}

def describe(op: str, args: dict | None) -> str:
    """조치 내용을 사람이 읽는 한 줄로."""
    a = args or {}
    target_names = {"gross": "지급총액", "deduction_total": "공제총액", "net": "실지급액"}
    if op == "set_amount":
        t = a.get("target", "")
        return f"{target_names.get(t, t.partition(':')[2] or t)} → {won(a.get('value'))}원"
    if op == "add_item":
        return f"{a.get('kind', '')} '{a.get('name')}' {won(a.get('value'))}원 (메모 '{a.get('basis', '')}')"
    if op == "set_att":
        unit = {"근무일수": "일", "시급": "원"}.get(a.get("key"), "시간")
        if unit == "시간":
            return f"{a.get('key')} {hours_text(a.get('value'))}"
        return f"{a.get('key')} {won(a.get('value'))}{unit}"
    if op == "escalate":
        k = next((x for x in KINDS if x.code == a.get("code")), _OTHER)
        return f"'{k.label}'을 사무소 확인 요청문에 넣음"
    if op == "set_calc_basis":
        return f"{a.get('item', '').partition(':')[2]}: {a.get('text')}"
    if op == "set_item_std":
        return f"'{a.get('item', '').partition(':')[2]}' → {a.get('std')}"
    if op == "ack":
        k = next((x for x in KINDS if x.code == a.get("code")), _OTHER)
        return f"'{k.label}' 사유 닫음"
    if "value" in a:
        return str(a["value"])
    return ", ".join(f"{k}={v}" for k, v in a.items())


RULE_LABELS = {
    "memo_item": "메모에 적힌 누락 항목 자동 추가",
    "weekly_hours": "직원 주 소정근로시간 기억",
    "column_std": "처음 보는 열을 표준 항목으로 연결",
}


def individual_title(rec):
    """제목 확인 뒤에도 같은 파일의 다른 구역에 일괄 수정을 적용하지 않는다."""
    return any("급여표별 제목이 달라요" in q for q in rec.questions + [a.get("question", "") for a in rec.resolved])


TITLE_ACTIONS = {"set_period", "set_workplace", "set_pay_date"}


def apply_pre(records: list[PayrollRecord], store: Store | None):
    if store is None:
        return
    for rec in records:
        for a in store.actions:
            if not _target_match(a, rec):
                continue
            if (not _same_version(a, rec)
                    or ("file" in a["target"] and (a["op"] in TITLE_ACTIONS or a["op"] == "ack")
                        and individual_title(rec))):
                rec.stale.append(a)
                continue
            if a["op"] != "ack" and _apply_op(rec, a):
                rec.actions.append(a)
        for rule in store.rules:
            f = _RULES.get(rule["type"])
            if f and f(rec, rule):
                o = rule.get("origin") or {}
                if rec.record_id in (o.get("record_id"), o.get("rid")):
                    rec.rule_origin = True


# ───────────────────────── 연동 금액 후보 (담당자가 금액을 고친 뒤)

def _floor10(d: Decimal) -> Decimal:
    from decimal import ROUND_FLOOR
    return (d / 10).to_integral_value(rounding=ROUND_FLOOR) * 10


def linked_candidates(rec: PayrollRecord) -> list[dict]:
    """담당자가 고친 금액에 맞춰 다시 계산한 연동 금액 '후보'. 자동으로 넣지 않고, 담당자가 골라 반영한다.

    - 소득세를 고치면 지방소득세 = 소득세 × 10%, 10원 미만 버림
      (시험 데이터 15개 파일에서 소득세·지방소득세가 함께 있는 74건이 모두 이 관계 — docs/14)
    - 지급 항목을 고치면 지급총액 = 지급 항목합, 공제 항목을 고치면 공제총액 = 공제 항목합
    - 실지급액 = 지급총액 − 공제총액
    이미 담당자가 직접 고친 칸은 건드리지 않는다.
    """
    edited_items = [i for i in rec.items if i.amount.edit]
    if not edited_items or rec.amount_gaps:
        return []
    if len({(i.kind, i.name_raw) for i in rec.items}) != len(rec.items):
        return []  # 같은 원본 항목이 여러 번 나오면 키 하나로 합계 후보를 계산하지 않는다.
    vals = {f"{i.kind.value}:{i.name_raw}": i.amount.value for i in rec.items if i.amount.value is not None}
    out = []
    tax = next((i for i in rec.deduction_items() if i.name_std == "소득세" and i.amount.value is not None), None)
    loc = next((i for i in rec.deduction_items() if i.name_std == "지방소득세" and i.amount.value is not None), None)
    if tax and loc and tax.amount.edit and not loc.amount.edit and tax.amount.value >= 0:
        v = _floor10(tax.amount.value * Decimal("0.1"))
        if v != loc.amount.value:
            key = f"공제:{loc.name_raw}"
            vals[key] = v
            out.append({"target": key, "label": loc.name_raw, "old": loc.amount.value, "new": v,
                        "why": f"{tax.name_raw} {won(tax.amount.value)} × 10%, 10원 미만 버림"})
    pay_sum = sum((v for k, v in vals.items() if k.startswith("지급:")), Decimal(0))
    ded_sum = sum((v for k, v in vals.items() if k.startswith("공제:")), Decimal(0))
    gross = rec.gross.value if rec.gross and rec.gross.value is not None else None
    if any(i.kind == ItemKind.PAY for i in edited_items) and gross is not None and not rec.gross.edit and pay_sum != gross:
        out.append({"target": "gross", "label": "지급총액", "old": gross, "new": pay_sum, "why": "지급 항목합"})
        gross = pay_sum
    ded = rec.deduction_total.value if rec.deduction_total and rec.deduction_total.value is not None else None
    if ded is not None and not rec.deduction_total.edit and ded_sum != ded and \
            (any(i.kind == ItemKind.DEDUCTION for i in edited_items) or out):
        out.append({"target": "deduction_total", "label": "공제총액", "old": ded, "new": ded_sum, "why": "공제 항목합"})
        ded = ded_sum
    if ded is None:
        ded = ded_sum
    if rec.net and rec.net.value is not None and not rec.net.edit and gross is not None and gross - ded != rec.net.value:
        out.append({"target": "net", "label": "실지급액", "old": rec.net.value, "new": gross - ded,
                    "why": f"지급총액 {won(gross)} − 공제총액 {won(ded)}"})
    return out


# ───────────────────────── 확인 처리 + 최종 판정 (verify·교차 대조 뒤)

def apply_post(records: list[PayrollRecord], store: Store | None):
    acks = [a for a in store.actions if a["op"] == "ack"] if store else []
    for rec in records:
        for a in acks:
            if not _target_match(a, rec) or not _same_version(a, rec):
                continue
            code = a["args"]["code"]
            exact = a["args"].get("question")
            # 한 파일 안에서 회사나 날짜가 다르면 배치 등을 확인한 옛 일괄 기록도 재사용하지 않는다.
            if "file" in a["target"] and individual_title(rec):
                continue
            if code in INDIVIDUAL_ACK and ("rid" not in a["target"] or not exact):
                continue
            keep, closed = [], False
            for q in rec.questions:
                k = classify(q)
                if k.code == code and (code in ACKABLE or code in WAIVABLE) and (not exact or q == exact):
                    rec.resolved.append({"question": q, "reason": a["reason"], "by": a["by"], "at": a["at"],
                                         "action_id": a["id"]})
                    closed = True
                else:
                    keep.append(q)
            rec.questions = keep
            if closed:
                rec.actions.append(a)
        finalize(rec)


def finalize(rec: PayrollRecord):
    if rec.income_type == IncomeType.BUSINESS:
        rec.status, rec.confirmed_by = Status.EXCLUDED, None
        return
    w = waived(rec)
    legal_ok = all(st == "ok" or (n == 5 and w) for n, _, st, _ in legal_checklist(rec))
    if w and WAIVED_NOTE not in rec.notes:
        rec.notes.append(WAIVED_NOTE)
    if not rec.questions and not legal_ok:
        rec.questions.append("법정 기재사항 6/6 미충족 — 비어 있는 칸을 채워야 확정")
    if rec.questions:
        rec.status, rec.confirmed_by = Status.REVIEW, None
    else:
        rec.status = Status.CONFIRMED
        rec.confirmed_by = (WAIVED_BY if w else "담당자 확인") if rec.actions or rec.rule_origin else ("위임 규칙" if rec.delegated else "자동")


# ───────────────────────── 사무소 확인 요청 (메시지 초안만 — 자동 발송하지 않음)

HEADER_ASK = {
    "header_scope": "국세와 지방세, 공제 전과 공제 후를 구분할 수 있도록 해당 열 제목을 수정한 원본을 부탁드립니다.",
    "header_mismatch": "항목 코드와 판독 결과가 다릅니다. 해당 열에 지급·공제 항목명을 적은 원본을 부탁드립니다.",
    "unknown_tax": "해당 공제 열이 어떤 세금인지 알려 주세요. 제목이 잘못됐다면 수정본을 부탁드립니다.",
}


def header_location(rec, code, question):
    """공통 제목 문의에는 직원 정보나 미확인 원문을 넣지 않고 원본 열 위치만 쓴다."""
    ref = rec.row_source
    cols = []
    if code == "unknown_tax":
        for item in rec.deduction_items():
            if item.name_raw and question.startswith(f"세금 항목 구분 필요 — '{item.name_raw}'의 세목을 "):
                ref = item.amount.source
                if ref and ref.col:
                    cols.append(ref.col)
    elif code in HEADER_ASK and (m := re.search(r"\(([0-9]{1,5}(?:, [0-9]{1,5}){0,5})열\)", question)):
        cols = [int(n) for n in m[1].split(", ")]
    if not cols or any(not 1 <= c <= 16384 for c in cols):
        return "열 제목"
    if ref and ref.cell and re.fullmatch(r"[A-Z]{1,3}\d+", ref.cell):
        from openpyxl.utils import get_column_letter
        return "·".join(get_column_letter(c) for c in cols) + "열"
    return "·".join(map(str, cols)) + "열"


def office_inquiry(res) -> dict:
    """한 파일(= 한 사무소가 보낸 급여대장)에서 사무소가 답해야 할 보류 사유를 묶어 확인 요청문 초안을 만든다."""
    groups: dict[tuple, list] = {}
    for rec in res.records:
        if rec.status != Status.REVIEW:
            continue
        for q in rec.questions:
            k = classify(q)
            if k.owner != OWNER_OFFICE and k.code not in rec.escalated:
                continue
            loc = rec.row_source.short() if rec.row_source else ""
            # 이름·금액이 빠진 같은 문장은 묶는다 (예: 임시값 각주 3명)
            if k.code in HEADER_ASK:
                sheet = rec.row_source.sheet if rec.row_source else ""
                loc = " ".join(filter(None, (sheet, header_location(rec, k.code, q))))
                q = HEADER_ASK[k.code]
            groups.setdefault((k.code, q, loc if k.code in HEADER_ASK else ""), []).append((rec, loc))
    if not groups:
        return {"n": 0, "items": [], "text": ""}
    first = res.records[0]
    wp = first.workplace
    period = first.period or ""
    pm = f"{period[:4]}년 {int(period[5:])}월 " if period else ""
    items = []
    for (code, q, common), recs in groups.items():
        k = next(x for x in KINDS if x.code == code)
        rids = list(dict.fromkeys(r.record_id for r, _ in recs))
        who = f"공통 열 · {len(rids)}명" if common else ", ".join(r.employee.name or "성명 확인" for r, _ in recs)
        items.append({"label": k.label, "who": who, "question": q,
                      "locs": common or ", ".join(l for _, l in recs if l), "rids": rids,
                      "shared": bool(common), "replace": bool(common) and k.form == "none"})
    lines = [f"[임금명세서 발송 전 확인 요청] {wp} {pm}급여대장", "",
             f"안녕하세요. {wp} 급여 담당자입니다.",
             f"보내 주신 '{res.file}'로 직원별 임금명세서를 만드는 중, 아래 {len(items)}건은 원본만으로 확정할 수 없어 확인을 부탁드립니다.", ""]
    for n, it in enumerate(items, 1):
        lines.append(f"{n}. [{it['label']}] {it['who']}")
        lines.append(f"   - {it['question']}" + (f" (원본 {it['locs']})" if it["locs"] else ""))
    if any(classify(it["question"]).code in WAIVABLE for it in items):
        lines += ["", "※ 시간에 따라 달라지는 수당은 임금명세서에 계산방법(근로시간 수)을 적어야 해서 여쭙니다 (근로기준법 시행령 제27조의2 제5호).",
                  "   번거로우시겠지만 다음 달부터 급여대장에 연장·야간·휴일 근로시간 열을 함께 넣어 주시면 따로 여쭙지 않겠습니다."]
    lines += ["", "회신 주시면 반영한 뒤 직원들에게 명세서를 보내겠습니다. 감사합니다."]
    return {"n": len(items), "items": items, "text": "\n".join(lines)}


# ───────────────────────── 원본 나란히 보기

def _grids(path: str):
    from .grid import source_grids
    return source_grids(path)


def _col_name(g, c):
    if g.kind == "xlsx":
        from openpyxl.utils import get_column_letter
        return get_column_letter(c)
    return str(c)


def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, dt.timedelta) and v.days >= 0 and not v.microseconds:
        h, rem = divmod(v.days * 86400 + v.seconds, 3600)
        return f"{h}:{rem // 60:02d}:{rem % 60:02d}"
    if isinstance(v, (dt.date, dt.datetime)):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    if isinstance(v, (int, Decimal)) and not isinstance(v, bool):
        return f"{v:,}"
    return str(v).strip()


def _attendance_row(grids, rec, positions):
    """연결한 근태 행의 원본 헤더·입력값만 가져온다. 다른 직원이나 숨긴 칸은 표시하지 않는다."""
    from .attendance import read
    times = {a.source: k for k, a in rec.attendance.items() if a.source and a.source.sheet
             and a.source.sheet != rec.row_source.sheet and a.source.row and a.source.col}
    if not times or len({(ref.sheet, ref.row) for ref in times}) != 1:
        return None
    src = next(iter(times))
    g = next((g for g in grids if g.sheet == src.sheet and not g.hidden_sheet), None)
    if not g or src.row in g.hidden_rows:
        return None
    aux = read(g)
    if not aux or not any(r["row"] == src.row and r["name"] == rec.employee.name for r in aux["rows"]):
        return None
    cells = []
    for ref in sorted(times, key=lambda x: x.col):
        cell = g.cell(ref.row, ref.col)
        if not cell or cell.ref != ref or ref.col in g.hidden_cols:
            continue
        positions[ref] = f"att-{ref.row}-{ref.col}"
        cells.append({"id": positions[ref], "col": _col_name(g, ref.col), "label": times[ref],
                      "header": _fmt(g.get(aux["header"], ref.col)), "v": _fmt(cell.value)})
    if cells:
        return {"sheet": g.sheet, "row": src.row, "header": aux["header"], "cells": cells,
                "name": _fmt(g.get(src.row, aux["cols"]["성명"]))}


def _table_cell(ref):
    match = re.fullmatch(r"(표\d+(?: 안쪽)?) (\d+)행 \d+열", ref.cell or "") if ref else None
    return (match[1], int(match[2])) if match else None


def source_span(rec):
    """여러 줄인 경우 실제 파일의 표 또는 쪽 안에서만 범위를 표시한다."""
    ref = rec.row_source
    if ref and (pos := re.match(r"문단 \d+행", ref.cell or "")):
        return pos[0]
    if ref and (pos := _table_cell(ref)) and ("안쪽" in pos[0] or any(
            "급여표의 바깥 틀이나 문단" in q or "문서 원본에 취소선" in q
            or ("급여표별 제목이 달라요" in q and rec.layout in ("가로표", "카드형")) for q in rec.questions)):
        return f"{pos[0]} {pos[1]}행"
    if ref and ref.page and ref.row and rec.layout == "PDF 가로표" and any(
            "PDF 회전 쪽 대조" in q or "급여표별 제목이 달라요" in q
            or "PDF 다음 쪽에 항목명이 없어요" in q or "PDF에 이어진 급여표" in q for q in rec.questions):
        return f"{ref.page}쪽 {ref.row}행"
    if not ref or not ref.row or not (
            rec.layout in ("연속 명세서", "다단 급여대장", "한 칸 여러 금액", "세로 명세", "번호가 있는 직원 블록")
            or (rec.layout == "카드형" and ref.page) or rec.layout.startswith("LLM배치")):
        return ""
    table = _table_cell(ref)
    prefix = f"{table[0]} " if table else f"{ref.page}쪽 " if ref.page else ""
    start = end = table[1] if table else ref.row
    end_page = ref.page
    for a in (rec.gross, rec.deduction_total, rec.net, *(item.amount for item in rec.items)):
        if not a or not a.source or a.source.sheet != ref.sheet or not a.source.row:
            continue
        if a.source.page != ref.page:
            if rec.layout not in ("연속 명세서", "다단 급여대장") or not ref.page or not a.source.page or a.source.page < ref.page:
                return ""
            end_page, end = max((end_page, end), (a.source.page, a.source.row))
            continue
        if table:
            place = _table_cell(a.source)
            if not place or place[0] != table[0]:
                return ""
            end = max(end, place[1])
        elif end_page == ref.page:
            end = max(end, a.source.row)
    if end_page != ref.page:
        return f"{prefix}{start}행~{end_page}쪽 {end}행"
    return f"{prefix}{start}~{end}행" if end > start else ""


def original_window(path: str, rec: PayrollRecord, tables, *, scan_previews=False) -> dict | None:
    """레코드 값이 나온 원본 칸 주변을 표로 잘라 준다. 읽은 칸은 표시, 같은 행인데 읽지 않은 숫자 칸도 표시."""
    if not os.path.exists(path) or rec.row_source is None:
        return None
    want, shared = {}, {}
    for gap in rec.amount_gaps:
        want[gap.source] = (gap.item.name_raw if gap.item else "합계") + " · 숫자 확인 필요"
    for i in rec.items:
        if not i.synthetic or i.amount.source.sheet or i.amount.source.page:
            label = f"{i.kind.value} · {i.name_std or i.name_raw}"
            labels = shared.setdefault(i.amount.source, [])
            labels.append(label)
            want[i.amount.source] = " / ".join(labels)
    for label, a in (("지급총액", rec.gross), ("공제총액", rec.deduction_total), ("실지급액", rec.net)):
        if a is not None:
            want.setdefault(a.source, label)
    for k, a in rec.attendance.items():
        want.setdefault(a.source, f"근태 · {k}")
    metadata = {ref: k for k, locations in rec.context_refs.items() for ref in locations}
    metadata.update({ref: k for k, locations in rec.identity_conflicts.items() for ref in locations})
    formulas = {ref: k for k, locations in rec.formula_refs.items() for ref in locations}
    for ref, key in formulas.items():
        want[ref] = key + " · 수식 결과 없음"
    for ref, key in metadata.items():
        want.setdefault(ref, "귀속월" if key == "귀속기간" else key)
    want.setdefault(rec.row_source, "성명")
    grid = hits = refs = None
    if rec.row_source.page and re.fullmatch(r"p\d+표\d+", rec.row_source.sheet or ""):
        # PDF의 표 단위 좌표는 페이지 전체 좌표와 다르다. 판독 시점과 같은 보기를 사용한다.
        from .llm.views import views
        grids = views(path).values()
    else:
        grids = _grids(path)
    for g in grids:
        if rec.row_source.sheet and g.sheet != rec.row_source.sheet:
            continue
        found, matches = {}, {}
        for ref, label in want.items():
            if not ref or (ref.sheet and ref.sheet != g.sheet) or not ref.row or not ref.col:
                continue
            cell = g.cell(ref.row, ref.col)
            if not cell:
                if (ref in metadata or (ref in formulas and (ref.row, ref.col) in g.uncached)) and ref == g.empty_ref(ref.row, ref.col):
                    matches[ref] = ref.row, ref.col
                    found[ref.row, ref.col] = label
                continue
            # 한 칸에서 여러 조각을 읽을 때 원문이 출처에 추가된다. 나머지 좌표는 전부 일치해야 한다.
            if cell.ref != ref and not (ref.raw_text == str(cell.value) and replace(cell.ref, raw_text=ref.raw_text) == ref):
                continue
            pos = (ref.row, ref.col)
            matches[ref] = pos
            found[pos] = label
        if len(matches) < len(want):
            # 워드의 여러 표를 한 격자로 합친 경우 등 원본 좌표와 격자 좌표가 다를 수 있다.
            for pos, cell in g.cells.items():
                if cell.ref in want and cell.ref not in matches:
                    matches[cell.ref] = pos
                    found[pos] = want[cell.ref]
        if rec.row_source in matches and (hits is None or len(found) > len(hits)):
            grid, hits, refs = g, found, matches
    if not grid:
        return None
    rows = {r for r, _ in hits}
    cols = {c for _, c in hits}
    transposed = rec.layout == "전치형" or len(rows) > len(cols) * 2
    masked = set()
    if rec.layout == "연속 명세서" or grid.print_layout == "card":
        # 첫 장의 이름은 공통 머리글이 아니다. 이 사람의 금액과 바로 왼쪽 항목명만 함께 보여 준다.
        transposed = False
        rset = list(range(min(rows), max(rows) + 1))
        cset = sorted(cols | {c - 1 for c in cols if c > 1})
        masked = {(r, c) for r in rset for c in cset if (r, c) not in hits and (r, c + 1) not in hits
                  and norm(grid.get(r, c)) not in {"지급항목", "공제항목", "지급액", "공제액"}}
    elif transposed:
        rset = list(range(min(rows), max(rows) + 1))
        if rec.layout == "전치형":
            # 표 정보에 기록한 헤더 위치는 원본에서 항목명이 있는 열이다.
            # 인접한 직원의 이름·급여를 이 직원의 항목명으로 보여 주지 않는다.
            headers = [t.header_row for t in tables if t.sheet == grid.sheet and t.layout == "전치형" and t.header_row]
            label_cols = [max((h for h in headers if h < min(cols)), default=headers[0])] if headers else []
        else:
            label_cols = [c for c in range(1, min(cols)) if any(isinstance(grid.get(r, c), str) for r in rset)][:2] or [1]
        cset = sorted(set(label_cols) | cols)
    else:
        rmin = min(rows)
        hdr = [t.header_row for t in tables if t.sheet == grid.sheet and t.header_row and t.header_row <= rmin]
        hrow = max(hdr) if hdr else None
        if grid.kind in ("docx", "hwp", "hwpx") and hrow and rec.layout == "가로표":
            # 파서는 반복 머리글을 한 표로 합치기도 한다. 화면에는 현재 직원 바로 앞의 실제 머리글을 우선한다.
            pos = _table_cell(rec.row_source)
            start = max(hrow, rmin - pos[1] + 1) if pos else hrow
            for candidate in range(rmin - 1, start - 1, -1):
                cells = grid.row_values(candidate)
                if len(cells) < 3 or any(parse_amount(v).value is not None for _, v in cells):
                    continue
                labels = {lookup(v) for _, v in cells}
                if {("id", "성명"), ("id", "생년월일")} <= labels:
                    hrow = candidate
                    break
        extra = set()
        if hrow:
            # 2단 헤더는 윗줄(그룹)·아랫줄(항목) 위치가 표마다 달라 앞뒤 한 줄씩 보되, 비어 있지 않은 줄만
            header_end = hrow + 1
            if rec.layout == "PDF 항목별 금액":
                header_end = hrow
            if rec.layout in ("다단 급여대장", "한 칸 여러 금액"):
                header_end = hrow + max(rows) - rmin
            if rec.layout == "한 칸 여러 금액":
                # 한 열에 금액과 다른 직원 정보가 번갈아 있다. 원본 파일은 그대로 두고 미리보기에서만 가린다.
                masked = {(r, c) for r in rows for c, v in grid.row_values(hrow + r - rmin)
                          if norm(v) in ("주민앞자리", "부양가족", "계좌번호", "지급은행")}
            if rec.layout == "번호가 있는 직원 블록":
                from .numbered import _header
                block = _header(grid)
                if block:
                    _, depth, _, _, headers = block
                    header_end = hrow + depth - 1
                    cols.update(c for c, labels in headers.items() if labels and lookup(labels[0][1]) == ("id", "사번"))
                    masked = {(rmin + dr, c) for c, labels in headers.items() for dr, text in labels
                              if norm(text) in ("주민앞자리", "부양가족", "계좌번호", "지급은행")}
            extra = {h for h in range(hrow - 1, header_end + 1) if 0 < h < rmin and grid.row_values(h)}
            if grid.kind in ("docx", "hwp", "hwpx", "pdf", "ocr"):
                # 단일 머리글 바로 아래의 첫 직원을 다른 직원의 머리글로 보여 주지 않는다.
                extra = {h for h in extra if not any(parse_amount(v).value is not None for _, v in grid.row_values(h))}
        rset = sorted(rows | extra)
        cset = [c for c in range(min(cols), max(cols) + 1) if c not in grid.hidden_cols or c in cols]
    rec_rows = {r for (r, _), lab in hits.items()}
    out_rows = []
    blank = {pos for ref, pos in refs.items() if ref in formulas}
    multiple = {ref for ref, labels in shared.items() if len(labels) > 1}
    scans = {}
    if scan_previews and grid.kind == "ocr" and not transposed:
        from .scan_preview import previews
        exclude = multiple | set(metadata) | set(formulas) | {ref for ref, pos in refs.items() if pos in masked}
        scans = previews(path, rec, grid, refs, exclude)
    unread = 0
    for r in rset:
        cells = []
        for c in cset:
            v = grid.get(r, c)
            lab = hits.get((r, c))
            state = "hit" if lab else ""
            if (r, c) in blank:
                v, state = "결과 없음", "formula"
            if (r, c) in masked and v is not None and not lab:
                v, lab = "가림", "금액 대조에 필요하지 않은 개인 정보"
            if not lab and r in rec_rows and not transposed and isinstance(v, (int, float, Decimal)) and v:
                state, lab = "unread", "이 숫자 칸은 데이터에 넣지 않았어요"
                unread += 1
            cells.append({"v": _fmt(v), "state": state, "label": lab or "", "id": f"cell-{r}-{c}"})
            if (r, c) in scans:
                cells[-1]["scan"] = scans[r, c]
            if grid.kind in ("docx", "hwp", "hwpx") and (cell := grid.cell(r, c)) and cell.strike:
                cells[-1]["strike"] = True
        row = {"r": r, "cells": cells, "is_rec": r in rec_rows}
        if grid.kind in ("docx", "hwpx", "hwp", "pdf", "ocr"):
            ref = next((grid.cell(r, c).ref for c in cset if grid.cell(r, c)), None)
            pos = _table_cell(ref)
            if pos:
                row["location"] = f"{pos[0]} {pos[1]}행"
            elif ref and (pos := re.match(r"문단 \d+행", ref.cell or "")):
                row["location"] = pos[0]
            elif ref and ref.page:
                row["location"] = f"{ref.page}쪽 {ref.row}행"
        out_rows.append(row)
    positions = {ref: f"cell-{r}-{c}" for ref, (r, c) in refs.items()}
    aux = _attendance_row(grids, rec, positions)
    return {"sheet": grid.sheet, "kind": grid.kind, "cols": [_col_name(grid, c) for c in cset], "rows": out_rows,
            "positions": positions, "aux": aux, "shared": multiple, "has_scans": bool(scans),
            "transposed": transposed, "unread": unread}


# ───────────────────────── 같은 장부 PDF ↔ 엑셀 (출력본과 원본)

def same_ledger(results: dict) -> dict:
    """PDF와 대조되는 엑셀·CSV가 딱 하나일 때만 정리 후보를 제시한다."""
    import hashlib
    from .comparison import compare
    from .delivery import version
    out = {}
    for key, res in results.items():
        if res.kind != "pdf" or not res.records or res.errors:
            continue
        candidates = []
        for okey, ores in results.items():
            if ores.kind not in ("xlsx", "xls", "csv", "xlsm") or not ores.records or ores.errors:
                continue
            result = compare(res.records, ores.records)
            if result.same:
                state = [key, res.sha, okey, ores.sha,
                         [(version(r), r.status.value) for r in res.records + ores.records]]
                revision = hashlib.sha256(json.dumps(state).encode()).hexdigest()
                candidates.append({"other_key": okey, "other_file": ores.file, "n": len(res.records),
                                   "unverified": result.unverified, "revision": revision,
                                   "pdf_hold": sum(r.status == Status.REVIEW for r in res.records),
                                   "other_confirmed": sum(o.status == Status.CONFIRMED for o in ores.records),
                                   "other_hold": sum(o.status == Status.REVIEW for o in ores.records)})
        if len(candidates) == 1:
            out[key] = candidates[0]
    return out


# ───────────────────────── 검토 요청본 감지 (파일 단위)

# 회사가 사무소에 보낸 '검토 요청본'이나 확정 전 자료임을 밝히는 문구.
# 각주의 '임시·확인 전'은 extract가 직원별 보류 사유로 이미 잡으므로 여기서는 보지 않는다.
DRAFT_RE = re.compile(r"확인\s*부탁|검토\s*부탁|검토\s*요청|확인\s*요청|수정\s*필요|초\s*안|가\s*안(?![가-힣])|미확정|확정\s*전(?!표)")


def draft_signals(path: str) -> list[dict]:
    """파일 안 글자 칸에서 검토 요청본 문구를 찾는다. [{text, loc}] — 발송을 잠그는 근거로 쓴다 (직원별 보류는 아님)."""
    out = []
    try:
        grids = _grids(path)
    except Exception:
        return out
    for g in grids:
        for (r, c), cell in sorted(g.cells.items()):
            v = cell.value
            if isinstance(v, str) and (match := DRAFT_RE.search(v)):
                # 긴 안내문 맨 끝에서 찾은 '초안'도 잠금 근거를 직접 보여 준다.
                line = v[v.rfind("\n", 0, match.start()) + 1:match.start()][-40:] + v[match.start():].split("\n", 1)[0][:80]
                out.append({"text": line.strip(), "loc": cell.ref.label()})
    return out


def final_confirmation(res, store: Store | None):
    """이 파일 버전이 '세무사 확정본'이라고 담당자가 확인했는지. 확인 조치 dict 또는 None."""
    if store is None:
        return None
    for a in store.actions:
        t = a["target"]
        if a["op"] == "confirm_final" and t.get("file") == res.file and t.get("sha") == res.sha:
            return a
    return None


def draft_open(res, store: Store | None) -> bool:
    """검토 요청본 문구가 있고 아직 확정본 확인을 받지 않았으면 True — 이 파일 직원은 발송 잠금."""
    return bool(res.signals) and final_confirmation(res, store) is None
