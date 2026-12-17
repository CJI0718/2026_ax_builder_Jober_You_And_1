"""글자 PDF의 짧은 급여 행과 제목 없는 다음 쪽. 읽어 낸 위치와 실제 원본 쪽을 분리하지 않는다."""
from __future__ import annotations

from dataclasses import replace
import re

from . import headers as H
from .grid import Cell, Grid
from .normalize import parse_amount, valid_birth
from .schema import SourceRef
from .sheets import pending_note


def _center(word):
    return (word["x0"] + word["x1"]) / 2


def short_tail(first, words):
    """그림이 없는 끝 쪽에 인쇄된 마지막 금액·정산 메모를 스캔으로 오인하지 않는다."""
    values = [w["text"] for w in words]
    if len(values) < 2 or not re.search(r"(급여|임금)\s*(대장|지급명세)", str(first.get(1, 1))):
        return False
    if pending_note([(1, " ".join(values))]):
        return True
    if first.print_layout == "card" and len(values) == 2:
        return H.lookup(values[0]) == (H.NET, "실지급액") and parse_amount(values[1]).value is not None
    return first.print_layout == "stacked" and all(parse_amount(v).value is not None for v in values)


def opening(first, pages):
    """머리글 직후에 쪽이 바뀌면 첫 직원까지 최대 다섯 줄로 열 위치만 잡는다."""
    if (first.ncols != 1 or not 2 <= len(pages[0]) <= 4
            or not re.search(r"(급여|임금)\s*(대장|지급명세)", str(first.get(1, 1)))):
        return first
    heading = [H.lookup(w["text"]) for w in pages[0][1]]
    if not heading or heading[0] != (H.ID, "성명") or (H.ID, "생년월일") not in heading:
        return first
    lines = pages[0] + pages[1][:5-len(pages[0])]
    if len(lines) < 5:
        return first
    from .grid import _pdf_grid
    return narrow(_pdf_grid(first.file, 1, lines), lines, 1)


def is_continuation(first, pages):
    """첫 급여대장의 다음 쪽이 제목 없이 직원·금액·반복 머리글로 시작하는지 본다."""
    if (first.print_layout not in ("", "stacked") or not 5 <= first.ncols <= 32
            or not re.search(r"(급여|임금)\s*(대장|지급명세)", str(first.get(1, 1)))):
        return False
    first_line = [w["text"] for w in pages[1][0]]
    if any(re.search(r"급여|귀속|지급일|회사명|사업장", w) for w in first_line):
        return False
    minimum = 2 if first.print_layout == "stacked" else 3
    return (H.lookup(first_line[0]) == (H.ID, "성명")
            or (first.print_layout == "stacked" and first_line == [v for _, v in first.row_values(3)])
            or pending_note([(1, " ".join(first_line))])
            or sum(parse_amount(t).value is not None for t in first_line) >= minimum)


def continuous_table(first, pages):
    """앞쪽 머리글과 직원 열 위치가 끝까지 일치하는 한 표만 복원한다. 쪽별 주소는 그대로 둔다."""
    from .extract import _is_name, _norm_birth

    header = next((r for r in range(2, min(first.nrows, 6)+1)
                   if H.lookup(first.get(r, 1)) == (H.ID, "성명")), None)
    if not header:
        return
    height = 2 if first.print_layout == "stacked" else 1
    start = header + height
    head = [first.row_values(r) for r in range(header, start)]
    fields = [H.lookup(v) for row in head for _, v in row]
    if (fields[:2] != [(H.ID, "성명"), (H.ID, "생년월일")] or None in fields
            or len(set(fields)) != len(fields) or len(head[0]) != first.ncols
            or {f[0] for f in fields[2:]} != {H.PAY, H.DED, H.GROSS, H.DEDTOT, H.NET}):
        return
    anchor = first.cell(start, 1)
    if not anchor or not anchor.ref.row:
        return
    top = anchor.ref.row
    first_data = (pages[0][top-1] if top <= len(pages[0]) else pages[1][top-len(pages[0])-1])
    if len(first_data) != first.ncols:
        return
    centers = [_center(w) for w in first_data]
    margin = min(b-a for a, b in zip(centers, centers[1:])) * .35
    if margin <= 0:
        return
    joined = replace(first, sheet=f"p1~p{len(pages)}", nrows=start-1,
                     cells={k: v for k, v in first.cells.items() if k[0] < start})
    # opening에서 둘째 쪽까지 본 머리글은 물리 쪽·행으로 되돌린다.
    for key, cell in joined.cells.items():
        if cell.ref.row and cell.ref.row > len(pages[0]):
            joined.cells[key] = replace(cell, ref=replace(cell.ref, page=2, row=cell.ref.row-len(pages[0])))
    people, ids = [], set()
    offset, in_header, last_header = 0, False, True
    skip = top - 1
    for p, lines in enumerate(pages, 1):
        for r, words in enumerate(lines, 1):
            if skip:
                skip -= 1
                continue
            values = [w["text"] for w in words]
            joined.nrows += 1
            if p == len(pages) and r == len(lines) and pending_note([(1, " ".join(values))]):
                text = " ".join(values)
                joined.cells[joined.nrows, 1] = Cell(text, SourceRef(first.file, page=p, row=r, col=1, raw_text=text))
                continue
            cols = [c for c, _ in head[offset]]
            if len(cols) != len(words) or any(abs(_center(w)-centers[c-1]) > margin for c, w in zip(cols, words)):
                return
            if offset == 0:
                in_header = H.lookup(values[0]) == (H.ID, "성명")
                if in_header:
                    if last_header or (height == 1 and {H.lookup(v) for v in values} != set(fields)):
                        return
                    if H.lookup(values[1]) != (H.ID, "생년월일"):
                        return
                else:
                    name, birth = values[0], _norm_birth(values[1])
                    if not _is_name(name) or not valid_birth(birth or "") or (name, birth) in ids:
                        return
                    ids.add((name, birth))
                    people.append((p, r))
                last_header = in_header
            if in_header:
                if height > 1 and values != [v for _, v in head[offset]]:
                    return
            elif any(parse_amount(v, dash_is_zero=True).value is None for v in values[0 if offset else 2:]):
                return
            for col, text in zip(cols, values):
                joined.cells[joined.nrows, col] = Cell(text, SourceRef(first.file, page=p, row=r,
                                                                       col=col, raw_text=text))
            offset = (offset + 1) % height
    if offset or last_header or len(people) < 2:
        return
    joined.pdf_people = tuple(people)
    return joined


def repeated_header(words, ncols, column):
    """한 쪽 중간에 다시 인쇄한 항목명이 각 열에 일대일로 들어가면 순서 변경을 그대로 보존한다."""
    if len(words) != ncols or ncols < 7 or H.lookup(words[0]["text"]) != (H.ID, "성명"):
        return False
    roles = [H.lookup(w["text"]) for w in words]
    return (None not in roles and (H.ID, "생년월일") in roles and len(set(roles)) == ncols
            and {H.PAY, H.DED, H.GROSS, H.DEDTOT, H.NET} <= {tag for tag, _ in roles}
            and [column(w) for w in words] == list(range(ncols)))


def continuous_cards(first, pages):
    """첫 제목 아래 명세서가 쪽을 넘어갈 때만 한 격자로 묶고 물리 쪽·행은 복원한다."""
    if any(len(ws) < 2 or len(ws) > 4 for lines in pages[1:] for ws in lines):
        return
    rows, positions = [], {}
    for page, lines in enumerate(pages, 1):
        for r, words in enumerate(lines, 1):
            rows.append(words)
            positions[len(rows)] = page, r
    raw = Grid(first.file, first.sheet, kind="pdf", nrows=len(rows), ncols=1)
    for index, words in enumerate(rows, 1):
        page, r = positions[index]
        text = " ".join(w["text"] for w in words)
        raw.cells[index, 1] = Cell(text, SourceRef(first.file, page=page, row=r, col=1, raw_text=text))
    series = narrow(raw, rows, 1)
    if series.print_layout != "card":
        return
    starts = [r for r in range(1, series.nrows+1) if H.lookup(series.get(r, 1)) == (H.ID, "성명")]
    if len(starts) < 2:
        return
    for start, end in zip(starts, starts[1:] + [series.nrows + 1]):
        if (H.lookup(series.get(start, 3)) != (H.ID, "생년월일")
                or H.norm(series.get(start+1, 1)) != "지급항목"
                or H.norm(series.get(start+1, 3)) != "공제항목"):
            return
        totals = [hit[0] for r in range(start+2, end) for c in (1, 3) if (hit := H.lookup(series.get(r, c)))]
        if not all(totals.count(k) == 1 for k in (H.GROSS, H.DEDTOT, H.NET)):
            return
    for key, cell in list(series.cells.items()):
        page, r = positions[key[0]]
        series.cells[key] = replace(cell, ref=replace(cell.ref, page=page, row=r))
    series.sheet = f"p1~p{len(pages)}"
    return series


def narrow(grid, lines, page):
    """일반 숫자 행을 못 찾은 쪽에서 두 줄짜리 표제 또는 좌우 명세서의 칸을 대조한다."""
    if grid.ncols != 1 or len(lines) < 5:
        return grid
    for top in range(1, min(len(lines) - 1, 8)):
        heading = [H.norm(w["text"]) for w in lines[top]]
        if len(heading) != 4 and not 5 <= len(heading) <= 18:
            continue
        anchor = lines[top]
        if heading == ["지급항목", "지급액", "공제항목", "공제액"]:
            if top < 2 or len(lines[top-1]) != 4 or H.lookup(lines[top-1][0]["text"]) != (H.ID, "성명"):
                continue
            first, kind = top - 1, "card"
        elif (any(H.lookup(w["text"]) == (H.ID, "성명") for w in anchor)
              and all(H.how(w["text"]) == "사전" for w in anchor + lines[top + 1])):
            first, kind = top, "stacked"
        else:
            continue
        cols = [_center(w) for w in anchor]
        margin = min(b-a for a, b in zip(cols, cols[1:])) * .4
        if margin <= 0:
            continue
        g = Grid(grid.file, grid.sheet, kind="pdf", nrows=len(lines), ncols=len(cols), print_layout=kind)
        for i, words in enumerate(lines, 1):
            if i <= first or (i == len(lines) and pending_note([(1, grid.get(i, 1))])):
                g.cells[i, 1] = grid.cell(i, 1)
                continue
            for word in words:
                x = _center(word)
                c = min(range(len(cols)), key=lambda k: abs(cols[k]-x)) + 1
                if abs(cols[c-1]-x) > margin or (i, c) in g.cells:
                    return grid
                raw = word["text"]
                g.cells[i, c] = Cell(raw, SourceRef(g.file, page=page, row=i, col=c, raw_text=raw))
        return g
    return grid


def titled_sections(fname, page, lines, rects):
    """한 쪽에 급여대장이 위아래로 인쇄된 경우 제목마다 열 위치를 다시 찾는다."""
    from .grid import _pdf_grid
    from .formats import Unreadable

    # '본 임금대장은 …' 같은 출력처 각주를 새 사업장의 제목으로 세지 않는다.
    title = re.compile(r"(?:급여|임금)대장(?:$|[（(\[【·:：|]|20\d{2}|귀속|지급일)")
    starts = [i for i, words in enumerate(lines) if title.search("".join(w["text"] for w in words))]
    if len(starts) < 2:
        return None
    sections = []
    for start, end in zip(starts, starts[1:] + [len(lines)]):
        rows = lines[start:end]
        if len(rows) < 2:
            continue
        fields = {H.lookup(w["text"]) for w in rows[1]}
        if {(H.ID, "성명"), (H.ID, "생년월일")} <= fields:
            sections.append((start, rows))
    if not sections and not any("성명" in "".join(w["text"] for w in words) for words in lines):
        return None
    if starts[0] != 0 or len(sections) != len(starts):
        raise Unreadable(f"PDF {page}쪽에 여러 급여대장 제목이 있어요. 회사별로 표를 분리한 원본을 요청해 주세요.")
    result = []
    for index, (start, rows) in enumerate(sections, 1):
        part = narrow(_pdf_grid(fname, page, rows, rects=rects), rows, page)
        part.sheet = f"p{page} {index}구역"
        part.section_title = f"{page}쪽 {start+1}행"
        for key, cell in list(part.cells.items()):
            ref = replace(cell.ref, sheet=part.sheet, row=cell.ref.row + start)
            part.cells[key] = replace(cell, ref=ref)
        result.append(part)
    return result


def carry_header(prev, g):
    """원본 제목과 열 수, 성명·생년월일·모든 금액 칸이 맞을 때만 앞쪽 머리글을 대조용으로 빌린다."""
    from .extract import _is_name, _norm_birth
    if (not prev or prev.kind != "pdf" or g.kind != "pdf" or prev.print_layout not in ("", "continued")
            or g.print_layout or g.ncols != prev.ncols or not 7 <= g.ncols <= 32
            or g.row_values(1) != prev.row_values(1) or len(g.row_values(1)) != 1
            or "급여" not in str(g.get(1, 1)) or g.nrows < 2):
        return g
    headers = prev.row_values(2)
    if len(headers) != g.ncols or not all(isinstance(v, str) and H.how(v) == "사전" for c, v in headers):
        return g
    known = {H.lookup(v): c for c, v in headers}
    if len(known) != g.ncols:
        return g
    identity = known.get((H.ID, "성명")), known.get((H.ID, "생년월일"))
    roles = {hit[0] for hit in known if hit[0] != H.ID}
    if not all(identity) or roles != {H.PAY, H.DED, H.GROSS, H.DEDTOT, H.NET}:
        return g
    last = g.nrows - bool(pending_note(g.row_values(g.nrows)))
    if last < 2:
        return g
    for r in range(2, last+1):
        if not _is_name(g.get(r, identity[0])) or not valid_birth(_norm_birth(g.get(r, identity[1])) or ""):
            return g
        if any(parse_amount(g.get(r, c), dash_is_zero=True).value is None for c, _ in headers if c not in identity):
            return g
    cells = {(r if r == 1 else r+1, c): v for (r, c), v in g.cells.items()}
    cells.update({(2, c): prev.cell(2, c) for c, _ in headers})
    return replace(g, nrows=g.nrows+1, cells=cells, print_layout="continued",
                   notes=[*g.notes, f"{g.sheet}에 제목 행이 없어 앞쪽 머리글을 대조용으로 사용했어요."])


def flag_titles(grids, res):
    """제목을 달리한 표·쪽을 구별하고, 다른 구역에 대한 일괄 확인을 막는다."""
    if len(grids) < 2:
        return
    titles = {g.sheet: g.section_title for g in grids if g.section_title}
    pages = {g.sheet for g in grids if g.kind == "pdf"
             and re.search(r"(급여|임금)\s*(대장|지급명세|명세)", str(g.get(1, 1)))}
    if not titles and len(pages) < 2:
        return
    visited = {r.row_source.sheet for r in res.records if r.row_source}
    missing = [where for sheet, where in titles.items() if sheet not in visited]
    if missing:
        note = f"문서에 읽지 못한 급여 구역이 있어요. {', '.join(missing[:5])} 아래 직원과 금액을 확인해 주세요."
        res.skipped.append(note)
        for rec in res.records:
            rec.questions.append(note)
    fields = (("사업장", "workplace"), ("귀속월", "period"), ("지급일", "pay_date"))
    differing = [label for label, field in fields if len({getattr(r, field) for r in res.records}) > 1]
    if differing:
        for rec in res.records:
            src = rec.row_source
            loc = titles.get(src.sheet) if src else None
            if not loc and src and src.page:
                loc = f"{src.page}쪽"
            rec.questions.append(f"급여표별 제목이 달라요. {loc or '해당 표'}에서 {'·'.join(differing)} 항목을 확인해 주세요.")


def flag_document(grids, res):
    """표 개체와 문단이 섞인 원본의 리뷰, 뒷표가 잘린 채로 앞표만 확정되는 문제를 점검한다."""
    from collections import defaultdict
    flag_titles(grids, res)
    notes = []
    for g in grids:
        strikes = {cell.ref.cell for cell in g.cells.values() if cell.strike}
        if strikes:
            linked = set()
            for rec in res.records:
                values = [rec.gross, rec.deduction_total, rec.net, *(a.amount for a in rec.items)]
                refs = [rec.row_source, *(v.source for v in values if v)]
                hits = {ref.cell for ref in refs if ref} & strikes
                if hits:
                    linked.update(hits)
                    where = ", ".join(sorted(hits)[:4])
                    rec.questions.append(f"문서 원본에 취소선이 있어요. {where}의 직원과 금액이 이번 달 지급 대상인지 확인해 주세요.")
            if strikes - linked:
                where = ", ".join(sorted(strikes - linked)[:4])
                notes.append(f"문서 원본에 취소선이 있어요. {where}에서 어느 직원의 어떤 항목을 제외하는지 확인해 주세요.")
        if g.print_layout == "paragraph":
            notes.append("문단으로 작성된 급여대장 — 탭이나 세로줄로 구분한 직원별 항목 순서를 대조해 주세요.")
        if g.print_layout in ("mixed", "nested"):
            notes.append("급여표의 바깥 틀이나 문단 구분이 있어요. 직원별 원본 위치와 항목 순서를 대조해 주세요.")
        roles = defaultdict(set)
        for cell in g.cells.values():
            table = re.match(r"표\d+(?: 안쪽)?", cell.ref.cell or "")
            if table and isinstance(cell.value, str) and not any(c.isdigit() for c in cell.value):
                if hit := H.lookup(cell.value):
                    roles[table[0]].add(hit)
        complete = {(H.GROSS, "지급총액"), (H.DEDTOT, "공제총액"), (H.NET, "실지급액")}
        payroll = {name: fields for name, fields in roles.items()
                   if {(H.ID, "성명"), (H.ID, "생년월일")} <= fields
                   and any(k in (H.PAY, H.DED) for k, _ in fields)}
        if any(complete <= fields for fields in payroll.values()):
            missing = [name for name, fields in payroll.items() if not complete.intersection(fields)]
            if missing:
                note = f"문서의 일부 급여표에 합계 항목이 없어요. {', '.join(missing[:5])}의 열이 잘렸는지 확인해 주세요."
                notes.append(note)
                res.skipped.append(note)
    for rec in res.records:
        rec.questions.extend(notes)


def flag_pages(grids, res):
    """끝 쪽이 해석되지 않은 상황에서 일부 직원만 정상으로 보이지 않게 한다."""
    if not res.records:
        return
    flag_titles(grids, res)
    expected = grids[0].pdf_people if grids else None
    if expected is not None:
        actual = [(r.row_source.page, r.row_source.row) for r in res.records if r.row_source]
        complete = bool(expected) and list(expected) == actual and len(actual) == len(res.records)
        if not complete:
            note = "PDF에 읽지 못한 급여표 후보가 있어요. 제목 없이 이어진 쪽의 직원 수와 열 위치를 확인해 주세요."
        else:
            note = "PDF에 이어진 급여표가 있어요. 쪽 경계의 직원과 지급·공제 항목 순서를 원본에서 대조해 주세요."
        res.skipped.append(note)
        for rec in res.records:
            # 같은 직원의 같은 배치 확인은 PDF 쪽별 대조 한 번으로 묶는다. 금액 오류 등은 별도다.
            if complete and rec.layout == "다단 급여대장":
                rec.questions = [q for q in rec.questions if not q.startswith("여러 줄 급여대장 배치 확인 —")]
            rec.questions.append(note)
    turns = grids[0].pdf_turns if grids else {}
    if turns:
        mixed = [p for p, angle in turns.items() if not angle]
        if mixed:
            pages = ", ".join(f"{p}쪽" for p in mixed[:5])
            note = f"PDF에 읽지 못한 급여표 후보가 있어요. {pages}의 글자 방향이 섞여 있어요. 표 방향을 맞춘 원본을 요청해 주세요."
            res.skipped.append(note)
            for rec in res.records:
                rec.questions.append(note)
        else:
            pages = ", ".join(f"{p}쪽" for p in list(turns)[:5])
            if len(turns) > 5:
                pages += f" 외 {len(turns)-5}개 쪽"
            continued = any(g.print_layout == "continued" for g in grids)
            for rec in res.records:
                rec.notes.append(f"PDF {pages}의 회전된 글자 표를 바로 세워 읽었어요.")
                if not continued and not any("PDF 개인 명세서 대조" in q for q in rec.questions):
                    rec.questions.append("PDF 회전 쪽 대조 — 직원 수와 지급·공제 열의 위치를 쪽별로 확인해 주세요.")
    kinds = {g.kind for g in grids}
    if "ocr" in kinds:
        note = "스캔본(OCR)의 직원 수와 이름, 지급·공제 금액을 원본과 대조해 주세요."
        if "pdf" in kinds:
            note = "글자 표와 스캔본(OCR)이 섞여 있어요. 각 쪽에서 읽은 직원 수와 중복 여부를 대조해 주세요."
            res.skipped.append(note)
        for rec in res.records:
            if not any("스캔본(OCR)" in q for q in rec.questions):
                rec.questions.append(note)
    if len(grids) < 2:
        return
    covered = {r.row_source.page for r in res.records if r.row_source and r.row_source.page}
    cards = any(g.print_layout == "card" for g in grids)
    for g in grids:
        tail = cards and any(re.search(r"지급항목|공제항목|실지급액|지급총액|공제총액", H.norm(c.value))
                             for c in g.cells.values())
        if g.print_layout == "continued":
            note = f"PDF 다음 쪽에 항목명이 없어요. {g.sheet}의 지급·공제 열 순서를 앞쪽과 대조해 주세요."
        elif (g.kind in ("pdf", "ocr") and re.fullmatch(r"p\d+", g.sheet)
              and int(g.sheet[1:]) not in covered and g.sheet not in res.joined_pages and (
                  tail or g.print_layout or int(g.sheet[1:]) in turns
                  or (g.kind == "ocr" and (g.cells or res.kind in ("tif", "tiff"))) or any(len(g.row_values(r)) >= 6 and sum(
                      parse_amount(v).value is not None for _, v in g.row_values(r)) >= 5
                      for r in range(1, g.nrows+1)))):
            note = f"{res.kind.upper()}에 읽지 못한 급여표 후보가 있어요. {g.sheet}에 빠진 직원이 있는지 확인해 주세요."
        else:
            continue
        res.skipped.append(note)
        for rec in res.records:
            rec.questions.append(note)
