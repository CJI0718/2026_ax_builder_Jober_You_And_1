"""휴대폰 원본 대조에 필요한 칸만 남긴다. 수정 전 자료에도 옆 직원의 행을 저장하지 않는다."""
from __future__ import annotations

import re

from jober_payroll import review


def _address(ref):
    if ref.page is not None:
        return f"{ref.page}쪽 {ref.row}행 {ref.col}열"
    return ref.short()


def _manual_checks(rec):
    """금액으로 읽지 못한 원본 표기의 제한적인 미리보기. 자유 입력 메모나 식별 정보는 복사하지 않는다."""
    for q in rec.questions:
        code = review.classify(q).code
        if code == "nonnumeric":
            match = re.search(r"칸이 숫자가 아님: '([^']+)' \((.+)\)", q)
            if match and re.fullmatch(r"[\d.,원일시시간 +*/×÷xX()-]{1,45}", match[1]) and re.search(r"[×÷*xX]", match[1]):
                yield "숫자로 확인할 칸", match[1], match[2]
        elif code == "unread_cell":
            match = re.match(r"헤더 없는 칸에 숫자 '?([0-9,.-]+)'? \((.+?)\) —", q)
            if match and len(re.sub(r"\D", "", match[1])) <= 8:
                yield "제목 없는 숫자 칸", match[1], match[2]


def evidence(path, rec, tables, marks=(), *, scan_previews=False):
    """PC와 같은 원본 위치를 사용해 여러 행·전치표·PDF·보조 근태표도 직원별로 대조한다."""
    if rec.file_sha and rec.file_sha != review.file_sha(path):
        return None
    win = review.original_window(path, rec, tables, scan_previews=scan_previews)
    if not win:
        return None
    positions = win["positions"]
    cells = {c["id"]: c for row in win["rows"] for c in row["cells"] if c["state"] == "hit"}
    cells.update({c["id"]: c for c in (win["aux"] or {}).get("cells", [])})
    entries, seen = [], set()
    marked = {positions.get(ref) for ref in marks}
    def add(label, value, address, *, changed=False, warning=False):
        entries.append(dict(label=label, value=value, address=address, changed=changed, warning=warning))

    # 성명과 사번·부서가 한 칸에 들어 있는 양식이 있어 성명 부분만 쓴다.
    struck = cells.get(positions.get(rec.row_source), {}).get("strike", False)
    add("성명 · 취소선" if struck else "성명", rec.employee.name, _address(rec.row_source), warning=struck)
    for key, refs in rec.identity_conflicts.items():
        for ref in refs:
            add(key, "직원 정보 대조 필요", _address(ref), warning=True)
    for label, refs in rec.formula_refs.items():
        for ref in refs:
            if ref in positions:
                add(label, "수식 결과 없음", _address(ref), warning=True)
    previewed = set()
    for label, value, addr in _manual_checks(rec):
        add(label, value, addr.split("!")[-1], warning=True)
        previewed.add(addr.split("!")[-1])
    for gap in rec.amount_gaps:
        if gap.item and gap.source in positions and _address(gap.source) not in previewed:
            add(gap.item.name_std or gap.item.name_raw, "숫자로 확인 필요", _address(gap.source), warning=True)
    source_amounts = [rec.gross, rec.deduction_total, rec.net, *(i.amount for i in rec.items), *rec.attendance.values()]
    for amount in source_amounts:
        if amount is None or not amount.source:
            continue
        src = amount.source
        pos = positions.get(src)
        if pos not in cells or pos in seen or pos == positions.get(rec.row_source):
            continue
        seen.add(pos)
        cell = cells[pos]
        address = _address(src)
        if src.sheet and src.sheet != win["sheet"]:
            address = f"{src.sheet} · {address}"
        if (amount.edit or {}).get("unread") or any(gap.source == src for gap in rec.amount_gaps):
            add(cell["label"], "원본 표기 확인 필요" if not amount.edit else "원본 표기 확인 후 수정", address,
                warning=not amount.edit, changed=bool(amount.edit) or pos in marked)
            continue
        struck = cell.get("strike", False)
        add(cell["label"] + (" · 취소선" if struck else ""), cell["v"] or "빈칸", address,
            changed=pos in marked, warning=struck)
        if scan_previews and cell.get("scan"):
            entries[-1]["scan"] = cell["scan"]
        if scan_previews and win["kind"] == "ocr" and amount.edit and amount.value is not None:
            entries[-1]["corrected"] = review.won(amount.value)
    return dict(sheet=win["sheet"], entries=entries, row=rec.row_source.row, file=rec.file, span=review.source_span(rec),
                ocr=win["kind"] == "ocr", title=review.individual_title(rec),
                context=(f"{rec.workplace} · 귀속 {rec.period or '확인 필요'} · 지급일 {rec.pay_date or '확인 필요'}"
                         if review.individual_title(rec) else ""),
                marked=sum(e["changed"] for e in entries), source=_address(rec.row_source))
