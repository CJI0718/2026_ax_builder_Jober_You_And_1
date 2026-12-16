"""한 시트에 연속 인쇄한 개인별 명세서. 성명·지급·공제 경계가 모두 맞을 때만 나눈다."""
from __future__ import annotations

from . import headers as H
from .grid import Grid


def read_series(g, res, year):
    """단일 장이면 False. 여러 장의 경계가 모호해도 첫 장에 뒤쪽 금액을 합치지 않는다."""
    from .extract import (FileResult, TableInfo, _is_name, _parse_card, _rid, _row_text,
                          find_pay_date)
    from .review import source_span
    anchors, pay, ded = [], [], []
    for (r, c), cell in g.cells.items():
        if not isinstance(cell.value, str):
            continue
        text = H.norm(cell.value)
        if text == "지급항목":
            pay.append(r)
        elif text == "공제항목":
            ded.append(r)
        elif text in ("성명", "이름", "직원명", "사원명", "근로자명", "name"):
            anchors.append((r, c))
    if max(len(pay), len(ded), len(anchors)) < 2:
        return False

    def refuse(reason):
        res.skipped.append(f"'{g.sheet}' 명세서 묶음의 {reason} — 직원별 성명과 지급·공제 구역을 확인해 주세요.")
        return True

    anchors.sort()
    if len(anchors) != len(pay) or len(pay) != len(ded) or len(anchors) < 2:
        return refuse("성명과 항목 구역 수가 다름")
    ends = [r for r, c in anchors[1:]] + [g.nrows + 1]
    groups = list(zip(anchors, sorted(pay), sorted(ded), ends))
    for (r, c), p, d, end in groups:
        if not r < p < end or not r < d < end or not _is_name(g.get(r, c+1)):
            return refuse(f"{r}행에서 직원 경계를 구분하지 못함")

    first = anchors[0][0]
    context = [(f"'{g.sheet}' {r}행", _row_text(g, r)) for r in range(1, first) if g.row_values(r)]
    records = []
    for (start, c), p, d, end in groups:
        # 셀의 위치와 값은 원본 그대로 둔다. 쪽마다 공통 제목과 해당 직원의 범위만 노출한다.
        part = Grid(g.file, g.sheet, kind=g.kind, ncols=g.ncols, nrows=first + end - start - 1)
        local = []
        marks = set()
        for row in range(start, end):
            vals = g.row_values(row)
            if row in g.hidden_rows:
                marks.add("숨긴 행")
            for col, value in vals:
                cell = g.cell(row, col)
                part.cells[first + row - start, col] = cell
                if cell.strike:
                    marks.add("취소선")
                if col in g.hidden_cols:
                    marks.add("숨긴 열")
                if isinstance(value, str) and "지급일" in value:
                    local.append((f"'{g.sheet}' {row}행", _row_text(g, row)))
        for row in range(1, first):
            for col, _ in g.row_values(row):
                part.cells[row, col] = g.cell(row, col)
        sub = FileResult(g.file, res.kind)
        _parse_card(part, sub, year)
        if len(sub.records) != 1 or sub.records[0].row_source != g.cell(start, c+1).ref:
            return refuse(f"{start}행 성명 칸과 금액 구역이 맞지 않음")
        rec = sub.records[0]
        rec.record_id = _rid(g.file, g.sheet, rec.period, start, c+1)
        rec.layout = "연속 명세서"
        if rec.pay_date_source is None or context:
            date, source = find_pay_date(context + local, year)
            if source and (not rec.pay_date_source or not date or date != rec.pay_date):
                rec.pay_date, rec.pay_date_source = date, source
        if marks:
            rec.questions.append("명세서 원본에 " + "·".join(sorted(marks)) + " 표시가 있어요. 반영할 항목을 확인해 주세요.")
        if g.uncached:
            rec.questions.append("계산 결과가 저장되지 않은 수식이 있어요. 엑셀에서 다시 계산하고 저장해 주세요.")
        span = source_span(rec) or f"{start}~{end-1}행"
        rec.notes.append(f"'{g.sheet}' {span}을 한 장으로 구분 · 지급 {p}행, 공제 {d}행")
        rec.questions.append(f"연속 인쇄한 명세서의 직원별 구역 확인 — 원본 {span}이 한 직원의 내역인지 확인")
        records.append(rec)
    res.records.extend(records)
    res.tables.append(TableInfo(g.sheet, "연속 명세서", first, len(records), records[0].period,
                                "성명과 지급·공제 구역을 직원별로 분리"))
    return True
