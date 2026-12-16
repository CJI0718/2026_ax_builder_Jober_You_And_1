"""모바일 월별 문의. 엔진의 보류 상태나 담당자 배정은 바꾸지 않는다 (docs/26)."""
from __future__ import annotations

import re

from jober_payroll import review
from jober_payroll.schema import Status

_OFFICE = {"total_row", "scale", "fraction", "ocr_scan", "color_mark", "hidden_col", "slip_scope", "pdf_page", "paragraph", "mixed_doc", "doc_strike", "doc_title"}
_SPANS = {"slip_scope", "block_layout", "pdf_page", "paragraph", "mixed_doc", "doc_title"}
_GROUP = dict.fromkeys(("pay_sum", "ded_sum", "net", "total_row", "no_gross"), "sum")
_TOPICS = {
    "slip_scope": ("직원별 명세서 범위", "이름부터 실지급액까지 같은 직원의 내역인지 아래 행을 대조해 주세요."),
    "pdf_page": ("PDF 쪽별 항목 대조", "각 쪽의 직원명과 지급·공제 열이 맞는지 확인해 주세요."),
    "pdf_incomplete": ("읽지 못한 쪽", "모든 직원이 포함되도록 각 쪽에 항목명이 표시된 파일을 부탁드립니다."),
    "paragraph": ("문단별 항목 순서", "탭이나 세로줄로 구분한 급여 항목의 순서가 맞는지 확인해 주세요."),
    "mixed_doc": ("표와 문단의 직원 범위", "아래 위치의 성명과 지급·공제 항목이 맞는지 대조해 주세요."),
    "doc_title": ("표별 사업장과 날짜", "해당 직원이 속한 표의 사업장·귀속월·지급일이 맞는지 확인해 주세요."),
    "doc_section": ("누락 가능성이 있는 표", "각 표의 제목과 항목명이 보이도록 구역을 나눠 원본을 보내 주세요."),
    "doc_incomplete": ("일부 표에 합계 누락", "지급총액과 공제총액, 실지급액이 빠지지 않은 원본을 부탁드립니다."),
    "doc_strike": ("취소선이 있는 칸", "표시한 직원이나 금액을 이번 달 급여에서 제외하는지 확인해 주세요."),
    "ocr_scan": ("스캔 원본 요청", "직원 수와 금액을 확인할 수 있도록 글자를 선택할 수 있는 PDF나 원본 급여대장을 부탁드립니다."),
    "block_layout": ("여러 줄에 걸친 급여", "직원별로 지급·공제 항목이 아래 행에 모두 포함되었는지 확인해 주세요."),
    "pending_adjustment": ("정산 대기 금액", "표에 남은 정산 금액의 대상 직원과 귀속월을 확인하고 수정본을 부탁드립니다."),
    "partial_block": ("누락된 급여 항목", "지급·공제 항목과 총액이 직원별로 한 줄에 표시된 자료를 부탁드립니다."),
    "source_identity": ("사번·생년월일 대조", "해당 열을 이번 달 급여 대상자 기준으로 구분한 수정본을 부탁드립니다."),
    "no_formula_result": ("수식 결과가 없는 칸", "엑셀에서 금액이 표시되는지 확인하고 계산 결과가 저장된 파일을 다시 부탁드립니다."),
    "sum": ("합계가 맞지 않는 곳", "누락된 행과 합계 수식을 확인하고 올바른 금액을 반영한 수정본을 부탁드립니다."),
    "nonnumeric": ("숫자로 필요한 금액", "아래 칸을 최종 금액으로 기재한 파일을 부탁드립니다."),
    "hours": ("수당별 근로시간", "임금명세서에 계산방법을 적을 수 있도록 직원별 근로시간을 알려 주세요."),
    "prorate": ("입·퇴사 달의 기본급", "기본급을 일할 계산한 식과 적용 일수를 알려 주세요."),
    "reproduce": ("수당 계산방법", "해당 수당의 계산식과 산출 근거를 알려 주세요."),
    "negative": ("마이너스 금액", "정산에 따른 환급이 맞는지 확인해 주세요."),
    "color_mark": ("색으로 표시한 칸", "색 표시가 이번 달에 수정한 금액을 뜻하는지 알려 주세요."),
    "provisional": ("임시 금액", "확정 금액과 일치하는지 확인해 주세요."),
    "formula_override": ("수식 대신 직접 입력한 값", "이번 달에만 조정한 금액인지 확인해 주세요."),
    "formula_link": ("다른 직원 칸 참조", "이 직원에게 적용할 금액과 수식이 가리킨 위치를 확인하고, 잘못 연결된 경우 수정본을 부탁드립니다."),
    "hidden_col": ("숨긴 열의 금액", "이번 달 지급·공제에 포함하는 열인지 확인해 주세요."),
    "attendance_conflict": ("근태표 대조", "이번 달에 적용할 직원별 근태 기록을 알려 주세요."),
    "cross": ("장부 간 차이", "어느 장부를 기준으로 해야 할지 알려 주세요."),
    "block_month": ("귀속월 확인", "이번 달 급여인지 소급분인지 알려 주세요."),
    "masked_name": ("직원 이름 확인", "성명을 확인할 수 있는 원본을 부탁드립니다."),
}
_ORIGINAL = {"scale", "fraction", "no_formula_result", "unread_pdf", "unread_sheet", "unit_conflict"}


def office_question(rec, q):
    k = review.classify(q)
    if k.code == "block_layout" and rec.layout == "다단 급여대장":
        return True
    return k.owner == review.OWNER_OFFICE or k.code in _OFFICE or k.code in rec.escalated


def _loc(source):
    if source and (source.cell or source.row):
        return source.short()
    return ""


def _value(amount):
    if not amount or amount.value is None:
        return ""
    return f" {amount.value:,}원"


def _detail(rec, code, label, q):
    """직원별 사실과 위치. 원문 메모·계좌·식별번호를 초안에 복사하지 않는다."""
    if code == "total_row":
        m = re.search(r"합계 행\((.*?)\)과 직원 금액 합이 다름 — (.*?)\. 빠진", q)
        return ("표 합계", m[2] if m else label, m[1] if m else _loc(rec.row_source))
    title = rec.employee.name or "성명 확인"
    src = _loc(rec.row_source)
    if code == "ocr_scan":
        # 불확실한 OCR 이름을 사무소에 그대로 전달하지 않는다.
        page = rec.row_source.page if rec.row_source else None
        return "급여대장", "", f"{page}쪽" if page else ""
    if code in _SPANS and (span := review.source_span(rec)):
        return title, "", span
    if code == "pdf_incomplete":
        page = re.search(r"p(\d+)에 빠진", q)
        return "급여대장", "", f"{page[1]}쪽" if page else ", ".join(re.findall(r"\d+쪽", q))
    if code == "doc_incomplete":
        return "급여대장", "", ", ".join(re.findall(r"표\d+(?: 안쪽)?", q))
    if code == "doc_strike":
        where = re.findall(r"표\d+(?: 안쪽)? \d+행 \d+열", q)
        return title, "", ", ".join(where) or src
    if code == "pending_adjustment":
        where = re.search(r"(\d+행(?:, \d+행)*)에 정산 대기", q)
        return "급여대장", "", where[1] if where else ""
    if code == "source_identity" and rec.identity_conflicts:
        keys = [name for name in rec.identity_conflicts if name in q] or list(rec.identity_conflicts)
        return title, "·".join(keys), "·".join(_loc(ref) for k in keys for ref in rec.identity_conflicts[k])
    if code == "formula_link":
        cells = re.search(r" ([A-Z]{1,3}\d+) 수식이 다른 직원의 금액 칸\(((?:다른 시트 )?[A-Z]{1,3}\d+)\)", q)
        return title, label, (f"{cells[1]} → {cells[2]}" if cells else src)
    if code == "no_formula_result" and rec.formula_refs:
        keys = [(name, _loc(ref)) for name, refs in rec.formula_refs.items() for ref in refs]
        return title, "·".join(name for name, _ in keys), "·".join(loc for _, loc in keys)
    if code in {"pay_sum", "ded_sum", "net"}:
        name, amount = {"pay_sum": ("지급총액", rec.gross), "ded_sum": ("공제총액", rec.deduction_total),
                        "net": ("실지급액", rec.net)}[code]
        diff = re.search(r"([+-]?[\d,]+)원 다름", q)
        info = f"항목 합과 {diff[1].lstrip('+-')}원 차이" if diff else "합계 불일치"
        return title, f"{name}{_value(amount)} · {info}", (_loc(amount.source) if amount else "") or src
    if code == "nonnumeric":
        m = re.search(r"'([^']+)' 칸이 숫자가 아님: '([^']*)'", q)
        pos = re.search(r"!([A-Z]+\d+)\)", q)
        if m and re.fullmatch(r"[\d.,원일시시간 +*/×÷xX()-]{1,45}", m[2]) and re.search(r"[×÷*xX]", m[2]):
            label = f"{m[1]} ‘{m[2]}’"
        return title, label, pos[1] if pos else src
    if code == "prorate":
        m = re.search(r"(입사|퇴사)일 (\d{4}-\d\d-\d\d)", q)
        item = next((i for i in rec.pay_items() if i.name_std == "기본급"), None)
        if m:
            label = f"{m[2]} {m[1]} · 기본급" + (_value(item.amount) if item else "")
            src = (_loc(item.amount.source) if item else "") or src
    if code in {"hours", "reproduce", "negative", "formula_override", "provisional"}:
        matches = [i for i in rec.items if any(s and q.startswith(s) for s in (i.name_raw, i.name_std))]
        if len(matches) == 1:
            item = matches[0]
            label = (item.name_std or item.name_raw) + _value(item.amount)
            src = _loc(item.amount.source) or src
        elif code == "hours":
            label = q.split("의 계산방법 근거")[0]
    return title, label, src


def topics(records, skip):
    """같은 원본 합계 행은 한 번만. 동명이인은 이름으로 합치지 않고 원본 위치를 병기."""
    groups = {}
    for rec in records:
        if rec.status != Status.REVIEW:
            continue
        questions = [(review.classify(q), q) for q in rec.questions if office_question(rec, q) and not skip(rec, q)]
        unread = any(k.code == "nonnumeric" for k, _ in questions)
        for k, q in questions:
            code = _GROUP.get(k.code, k.code)
            # 원문을 숫자로 바꾸기 전에는 합계 차이를 확정할 수 없다.
            if k.code in review.HEADER_ASK:
                text = ("공통 열", "", review.header_location(rec, k.code, q))
            elif unread and k.code in {"pay_sum", "ded_sum", "net"}:
                code = "nonnumeric"
                text = (rec.employee.name, k.label + " 재확인", _loc(rec.row_source))
            else:
                text = _detail(rec, k.code, k.label, q)
            ask = ("금액과 계산 결과가 저장된 엑셀 원본을 부탁드립니다." if code in _ORIGINAL
                   else "해당 항목이 이번 달 급여에 맞는지 확인해 주세요.")
            label, ask = _TOPICS.get(code, (k.label, ask))
            ask = review.HEADER_ASK.get(code, ask)
            group = groups.setdefault(code, dict(label=label, ask=ask, entries={}))
            who, fact, loc = text
            origin = (rec.file, (rec.row_source.sheet if rec.row_source else "") or "")
            if code == "color_mark":
                fact = ""
            key = (origin, who, fact, loc)
            entry = group["entries"].setdefault(key, dict(who=who, fact=fact, loc=loc, origin=origin, rid=rec.record_id))
            if (code in _SPANS or code == "doc_strike") and review.source_span(rec):
                entry["multirow"] = True
            if code in review.HEADER_ASK:
                ids = group.setdefault("affected", {}).setdefault(key, set())
                ids.add(rec.record_id)
                entry["fact"] = f"검토 대상 {len(ids)}명"
    return [dict(label=g["label"], ask=g["ask"], lines=list(g["entries"].values()))
            for code in dict.fromkeys([*_TOPICS, *groups]) if (g := groups.get(code))]


def advisory(records):
    """고지서 원본 셀의 비교와 공제 검산 결과를 분리. 참고 항목은 문의 건수에 넣지 않는다."""
    notes, checks = [], {}
    for rec in records:
        if rec.status == Status.EXCLUDED:
            continue
        for d in rec.notice_diffs:
            notes.append(dict(rid=rec.record_id, label=f"{rec.employee.name} · {d['label']}",
                              detail=f"급여 {d['payroll']:,}원 / 고지 {d['notice']:,}원",
                              loc=f"{d['sheet']} {d['left']}·{d['right']}"))
        for a in rec.audits:
            if a.layer in ("공제검산", "고지대조") and a.state == "확인 필요":
                checks.setdefault(a.layer + " " + a.name, []).append(f"{rec.employee.name} [{_loc(rec.row_source)}]")
    return dict(notes=notes, checks=checks, count=sum(map(len, checks.values())))


def draft(wp, period, office, groups, ref):
    ym = f"{period[:4]}년 {int(period[5:])}월"
    subject = f"[{wp}] {ym} 급여대장 확인 요청 ({len(groups)}건)"
    origins = list(dict.fromkeys(x["origin"] for g in groups for x in g["lines"]))
    body = [f"{office} 담당자님께", "", f"안녕하세요. {wp} 급여 담당입니다.",
            f"{ym} 임금명세서 발송 전에 아래 {len(groups)}건을 확인 부탁드립니다."]
    for i, (file, sheet) in enumerate(origins, 1):
        body.append((f"자료 {i} · " if len(origins) > 1 else "자료 · ") + " / ".join(filter(None, (file, sheet))))
    for i, g in enumerate(groups, 1):
        body.extend(("", f"{i}. {g['label']}", g["ask"]))
        for x in g["lines"]:
            prefix = f"자료 {origins.index(x['origin']) + 1} " if len(origins) > 1 else ""
            body.append("· " + " ".join(filter(None, (x["who"], x["fact"], f"[{prefix}{x['loc']}]"))))
    if ref["notes"] or ref["checks"]:
        body.extend(("", "[참고] 4대보험 검산 결과도 함께 봐 주세요."))
        body.extend(f"· {x['label']} {x['detail']} [{x['loc']}]" for x in ref["notes"])
        body.extend(f"· {key} 확인 필요 — {', '.join(names)}" for key, names in ref["checks"].items())
    body.extend(("", "메일 답장이나 수정본 파일을 주시면 기존 자료와 대조하겠습니다.", "감사합니다.", f"{wp} 급여 담당 드림"))
    return subject, "\n".join(body)
