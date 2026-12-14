"""처리 결과 보관: 사업장/귀속월 폴더에 명세서 PDF · 표준 데이터 xlsx · JSON 을 남긴다.

outputs/결과/<사업장>/<YYYY-MM>/
  명세서/<성명>_<생년월일 또는 사번>.pdf    ← 확정 건만 (보류·제외는 발급하지 않음)
  급여데이터__<원본파일>.xlsx              ← 요약 · 항목상세(원본 위치) · 확인필요 · 처리정보
  급여데이터__<원본파일>.json              ← 같은 내용, 다른 시스템 연동용

같은 사업장·귀속월이 두 원본(예: xlsx와 pdf)에서 나오면 데이터 파일은 원본별로 따로,
명세서는 먼저 저장된 것을 두고 다음 것은 이름 뒤에 원본 파일명을 붙인다.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import io
import json
import os
import re
import secrets
import zipfile
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from .pipeline import record_to_dict, summarize
from .schema import PayrollRecord, Status
from .verify import hours_text, legal_checklist, won

_TPL = Environment(loader=FileSystemLoader(os.path.join(os.path.dirname(__file__), "templates")), autoescape=True)
_TPL.filters["won"] = won
_TPL.filters["hours"] = hours_text

_FONT_DIRS = ["C:/Windows/Fonts", "/usr/share/fonts/truetype/nanum", "/Library/Fonts", os.path.expanduser("~/Library/Fonts")]
_FONT_PAIRS = [("NanumGothic.ttf", "NanumGothicBold.ttf"), ("malgun.ttf", "malgunbd.ttf")]  # 나눔이 작아 빠름

_FONT_CSS = """
@font-face {{font-family: kr; src: url({reg});}}
@font-face {{font-family: kr; src: url({bold}); font-weight: bold;}}
"""
_SHEET_CSS = """
* {{font-family: kr; font-size: 9.5pt;}}
h1 {{text-align: center; font-size: 17pt; margin: 0 0 6pt 0;}}
h2 {{font-size: 11pt; margin: 12pt 0 4pt 0;}}
table.meta {{width: 100%; color: #555; margin-bottom: 6pt;}}
table.t {{width: 100%; border-collapse: collapse;}}
table.t th, table.t td {{border: 0.6pt solid #999; padding: 3pt 5pt;}}
table.t th {{background-color: #eef1f6; text-align: left;}}
.r {{text-align: right;}} .c {{text-align: center;}}
.s {{font-size: 8.5pt;}} .net b {{font-size: 12pt;}}
.note {{color: #666; font-size: 8pt; margin-top: 10pt;}}
"""


@lru_cache(maxsize=1)
def _embedded():
    """PyMuPDF에 포함된 한국어용 글꼴. 별도 설치나 다운로드 없이 쓴다."""
    import pymupdf as fitz
    try:
        font = fitz.Font("korea")
        if all(font.has_glyph(ord(c)) for c in "임금명세서원"):
            return font.buffer
    except (RuntimeError, ValueError):
        pass
    return None


def _font():
    for d in _FONT_DIRS:
        for reg, bold in _FONT_PAIRS:
            if os.path.isfile(os.path.join(d, reg)):
                return d, reg, bold if os.path.isfile(os.path.join(d, bold)) else reg
    if _embedded():
        return None, "korean.ttf", "korean.ttf"
    return None


def logo_png(stream) -> bytes:
    """확장자와 별도로 실제 로고를 읽고 인쇄용 크기로 맞춘다."""
    from PIL import Image, ImageOps
    try:
        with Image.open(stream, formats=("PNG", "JPEG")) as im:
            if im.width * im.height > 16_000_000:
                raise ValueError("로고가 너무 큽니다.")
            im.thumbnail((810, 102))
            image = ImageOps.exif_transpose(im).convert("RGBA")
            # 인쇄 시 높이가 34로 고정되므로 가로로 긴 로고에도 여백 확보
            if image.width > 8 * image.height:
                padded = Image.new("RGBA", (image.width, (image.width + 7) // 8))
                padded.paste(image, (0, (padded.height - image.height) // 2))
                image = padded
            buf = io.BytesIO()
            image.save(buf, format="PNG")
            return buf.getvalue()
    except (OSError, Image.DecompressionBombError, SyntaxError) as exc:
        raise ValueError("로고를 읽을 수 없습니다.") from exc


def _safe(name: str, limit=42) -> str:
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", str(name)).strip(" .") or "이름없음"
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]", s.split(".")[0].strip(), re.I):
        s = "_" + s
    if len(s) > limit:
        s = s[:limit - 9] + "_" + hashlib.sha256(s.encode()).hexdigest()[:8]
    return s


def _unique(used, name):
    """Windows의 대소문자 구분과 관계없이 같은 저장본 안에서는 덮어쓰지 않는다."""
    candidate = name
    n = 1
    while candidate.casefold() in used:
        n += 1
        candidate = f"{name}__{n}"
    used.add(candidate.casefold())
    return candidate


def statement_html(rec: PayrollRecord, cfg: dict | None = None, logo: str | None = None) -> str:
    """cfg: 회사별 명세서 설정(review.DEFAULT_SETTINGS 형태). 법정 기재사항은 설정과 상관없이 항상 들어간다."""
    from .review import DEFAULT_SETTINGS
    cfg = {**DEFAULT_SETTINGS, **(cfg or {})}
    pays = [i for i in rec.pay_items() if i.amount.value]
    deds = [i for i in rec.deduction_items() if i.amount.value]
    return _TPL.get_template("statement_pdf.html").render(
        rec=rec, pays=pays, deds=deds, rows=max(len(pays), len(deds)),
        calc_rows=[i for i in pays if i.calc_basis], cfg=cfg, logo=logo)


def _render_pdf(rec, html, font, logo):
    import pymupdf as fitz
    d, reg, bold = font
    if d:
        arch = fitz.Archive(d)
    else:
        arch = fitz.Archive()
        arch.add((_embedded(), reg))
    if logo:
        arch.add((logo, "logo.png"))
    css = _FONT_CSS.format(reg=reg, bold=bold) + _SHEET_CSS.format()
    story = fitz.Story(html=html, user_css=css, archive=arch)
    buf = io.BytesIO()
    writer = fitz.DocumentWriter(buf)
    page = fitz.paper_rect("a4")
    area = page + (42, 42, -42, -42)
    try:
        for _ in range(10):  # 한 페이지에 들어갈 수 없는 행에서 끝없이 재시도하지 않는다.
            dev = writer.begin_page(page)
            try:
                more, _ = story.place(area)
                story.draw(dev)
            finally:
                writer.end_page()
            if not more:
                break
        else:
            return None
    finally:
        writer.close()
    with fitz.open("pdf", buf.getvalue()) as doc:
        doc.subset_fonts()
        doc.set_metadata({"title": f"임금명세서 {rec.employee.name} {rec.period or ''}", "creator": "jober_payroll ver1"})
        return doc.tobytes(garbage=4, deflate=True)


def write_statement_pdf(rec: PayrollRecord, path: str, cfg: dict | None = None, logo_path: str | None = None) -> bool:
    """PDF 변환이 어려울 때 같은 내용의 독립 인쇄용 HTML을 남기고 False를 반환한다."""
    logo = None
    if logo_path:
        try:
            logo = logo_png(logo_path)
        except ValueError:  # 이전에 등록된 손상된 로고는 본문 출력을 막지 않는다.
            pass
    font = _font()
    if font:
        html = statement_html(rec, cfg, "logo.png" if logo else None)
        try:
            pdf = _render_pdf(rec, html, font, logo)
        except (RuntimeError, ValueError):
            pdf = None
        if pdf:
            Path(path).write_bytes(pdf)
            return True
    src = "data:image/png;base64," + base64.b64encode(logo).decode("ascii") if logo else None
    body = statement_html(rec, cfg, src)
    css = _SHEET_CSS.format().replace("font-family: kr", "font-family: 'Malgun Gothic',sans-serif")
    print_page = (
        '<!doctype html><html lang="ko"><meta charset="utf-8"><title>임금명세서</title>'
        '<meta name="viewport" content="width=device-width, initial-scale=1"><style>'
        + css + "body{max-width:180mm;margin:8mm auto;padding:0 4mm;overflow-wrap:anywhere}"
        "tr{break-inside:avoid}@page{size:A4;margin:12mm}@media print{body{margin:0;padding:0}}"
        "</style><body>" + body + "</body></html>"
    )
    Path(path).with_suffix(".html").write_text(print_page, encoding="utf-8")
    return False


def _who(rec):
    e = rec.employee
    return _safe(f"{e.name}_{e.birth or e.emp_no or '식별정보없음'}")


def write_xlsx(recs: list[PayrollRecord], res, path: str, pdf_names: dict):
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = openpyxl.Workbook()
    head = Font(bold=True)
    fill = PatternFill("solid", fgColor="EEF1F6")

    def sheet(ws, header, rows, widths):
        from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
        ws.append(header)
        for c in ws[1]:
            c.font, c.fill = head, fill
        for row_index, r in enumerate(rows, 2):
            # 대장에 기재된 문자열(수식 원문, 사번, 메모 등)은 엑셀에서도 그대로 표시한다.
            values = [ILLEGAL_CHARACTERS_RE.sub(" ", v) if isinstance(v, str) else v for v in r]
            ws.append(values)
            for c, v in enumerate(values, 1):
                if isinstance(v, str):
                    ws.cell(row_index, c).data_type = "s"
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
        ws.freeze_panes = "A2"

    def num(a):
        return None if a is None or a.value is None else (int(a.value) if a.value == int(a.value) else float(a.value))

    ws = wb.active
    ws.title = "요약"
    sheet(ws, ["상태", "확정 방식", "성명", "생년월일", "사번", "부서·구역", "소득구분", "귀속월", "지급일", "지급총액", "공제총액", "실지급액",
               "법정기재사항", "확인할 것", "명세서 파일"],
          [[r.status.value, r.confirmed_by or "", r.employee.name, r.employee.birth, r.employee.emp_no, r.employee.dept or r.section,
            r.income_type.value, r.period, r.pay_date, num(r.gross), num(r.deduction_total), num(r.net),
            f"{sum(1 for x in legal_checklist(r) if x[2] == 'ok')}/6", "\n".join(r.questions), pdf_names.get(r.record_id, "")]
           for r in recs],
          [7, 11, 10, 12, 10, 12, 12, 9, 12, 12, 12, 12, 10, 60, 30])
    for row in ws.iter_rows(min_row=2):
        for c in row[9:12]:
            c.number_format = "#,##0"
        row[13].alignment = Alignment(wrap_text=True, vertical="top")

    ws = wb.create_sheet("항목상세")
    sheet(ws, ["성명", "생년월일", "구분", "원본 항목명", "표준 항목명", "금액(원)", "원본 위치", "정규화 메모", "계산방법", "계산방법 근거",
               "담당자 수정"],
          [[r.employee.name, r.employee.birth, i.kind.value, i.name_raw, i.name_std, num(i.amount),
            i.amount.source.label(), i.amount.note, i.calc_basis, i.basis_evidence,
            (f"원본 {won(i.amount.edit['orig'])} → {won(i.amount.value)} · {i.amount.edit['by']} · {i.amount.edit['reason']}"
             if i.amount.edit else "")] for r in recs for i in r.items]
          + [[r.employee.name, r.employee.birth, t, "", t, num(a), a.source.label() if a else "", a.note if a else "", ""]
             for r in recs for t, a in (("지급총액", r.gross), ("공제총액", r.deduction_total), ("실지급액", r.net)) if a],
          [10, 12, 7, 16, 14, 12, 26, 26, 60, 45, 45])
    for row in ws.iter_rows(min_row=2):
        row[5].number_format = "#,##0"

    ws = wb.create_sheet("확인필요")
    sheet(ws, ["성명", "생년월일", "상태", "확인할 것", "참고"],
          [[r.employee.name, r.employee.birth, r.status.value, q, ""] for r in recs for q in r.questions]
          + [[r.employee.name, r.employee.birth, r.status.value, "",
              f"담당자 확인으로 닫음: {x['question']} — {x['by']} {x['at']} · 사유 {x['reason']}"] for r in recs for x in r.resolved]
          + [[r.employee.name, r.employee.birth, r.status.value, "", f"위임 규칙 적용: {d}"] for r in recs for d in r.delegated]
          + [[r.employee.name, r.employee.birth, r.status.value, "", n] for r in recs for n in r.notes],
          [10, 12, 7, 80, 80])

    # docs/20 공제 검산 — 판정과 별개인 확인 결과 (세무사무소가 공단 고지액과 맞춰 볼 때 쓰는 시트)
    ws = wb.create_sheet("공제검산")
    sheet(ws, ["성명", "생년월일", "귀속월", "층", "항목", "결과", "내용", "근거"],
          [[r.employee.name, r.employee.birth, r.period, a.layer, a.name, a.state, a.detail, a.basis]
           for r in recs for a in getattr(r, "audits", [])],
          [10, 12, 9, 9, 16, 9, 90, 50])
    for row in ws.iter_rows(min_row=2):
        row[6].alignment = Alignment(wrap_text=True, vertical="top")

    ws = wb.create_sheet("처리정보")
    s = summarize(res)
    first = recs[0]
    info = [("원본 파일", res.file), ("처리 시각", dt.datetime.now().isoformat(timespec="seconds")),
            ("사업장", first.workplace), ("사업장 근거", first.workplace_source),
            ("귀속월", first.period), ("귀속월 근거", first.period_source),
            ("지급일 근거", first.pay_date_source), ("배치", ", ".join(s["layouts"])),
            ("이 폴더 인원", len(recs)),
            ("확정/보류/제외", "/".join(str(sum(1 for r in recs if r.status == st)) for st in
                                    (Status.CONFIRMED, Status.REVIEW, Status.EXCLUDED))),
            ("원칙", "금액은 코드가 원본 셀에서 읽음. 계산방법은 산식으로 원본 금액을 재현한 경우만 기재. 명세서는 확정 건만 발급.")]
    sheet(ws, ["항목", "내용"], info, [16, 90])
    wb.save(path)
    wb.close()


def save_results(results, out_root: str, settings_for=None) -> dict:
    """results: FileResult 목록. settings_for(workplace) → (cfg, logo_path). 반환: 저장 요약."""
    return _write_results(results, os.path.join(out_root, "결과"), settings_for)


def _write_results(results, base, settings_for):
    groups = defaultdict(list)
    for n, res in enumerate(results):
        for r in res.records:
            groups[(r.workplace, r.period or "귀속월미상", res.file, n)].append(r)
    summary = {"root": base, "folders": [], "pdf": 0, "xlsx": 0, "json": 0, "html_fallback": 0}
    company_names, companies = set(), {}
    stems, employees = defaultdict(set), defaultdict(set)
    for (wp, period, fname, n), recs in sorted(groups.items()):
        if wp not in companies:
            companies[wp] = _unique(company_names, _safe(wp, 32))
        folder = os.path.join(base, companies[wp], _safe(period, 16))
        os.makedirs(os.path.join(folder, "명세서"), exist_ok=True)
        stem = _unique(stems[folder], _safe(os.path.splitext(fname)[0]))
        pdf_names = {}
        for r in recs:
            if r.status != Status.CONFIRMED:
                continue
            name = _who(r)
            if name.casefold() in employees[folder]:
                name = _safe(f"{name}__{stem}", 48)
            name = _unique(employees[folder], name)
            rel = os.path.join(folder, "명세서", name)
            cfg, logo = settings_for(r.workplace) if settings_for else (None, None)
            ok = write_statement_pdf(r, rel + ".pdf", cfg, logo)
            pdf_names[r.record_id] = f"명세서/{name}.{'pdf' if ok else 'html'}"
            summary["pdf" if ok else "html_fallback"] += 1
        xlsx, report = f"급여데이터__{stem}.xlsx", f"급여데이터__{stem}.json"
        write_xlsx(recs, results[n], os.path.join(folder, xlsx), pdf_names)
        with open(os.path.join(folder, report), "w", encoding="utf-8") as f:
            json.dump({"source_file": fname, "workplace": wp, "period": period,
                       "saved_at": dt.datetime.now().isoformat(timespec="seconds"),
                       "records": [dict(record_to_dict(r), statement_file=pdf_names.get(r.record_id)) for r in recs]},
                      f, ensure_ascii=False, indent=2, default=str)
        summary["xlsx"] += 1
        summary["json"] += 1
        summary["folders"].append({"path": folder, "workplace": wp, "period": period, "file": fname,
                                   "files": [xlsx, report], "statements": list(pdf_names.values()),
                                   "n": len(recs), "pdf": len(pdf_names)})
    return summary


def save_batch(results, out_root, settings_for=None):
    """웹 저장본. 이 요청에서 만든 파일만 묶고, 모두 성공했을 때 내려받을 수 있게 한다."""
    import tempfile
    from .comparison import repeated_rows
    parent = Path(out_root).resolve() / "결과"
    parent.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now()
    batch = now.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(12)
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        root = Path(tmp) / "new"
        summary = _write_results(results, str(root), settings_for)
        summary.pop("root")
        summary["at"] = now.strftime("%Y-%m-%d %H:%M:%S")
        with zipfile.ZipFile(root / "결과.zip", "x", zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
            for source in summary["folders"]:
                folder = Path(source.pop("path"))
                source["rel"] = folder.relative_to(root).as_posix()
                for name in source["files"] + source["statements"]:
                    path = folder / name
                    archive.write(path, path.relative_to(root).as_posix())
        summary["groups"] = len({f["rel"] for f in summary["folders"]})
        summary["count"] = sum(f["n"] for f in summary["folders"])
        summary["repeated"] = len(repeated_rows(r for res in results for r in res.records))
        summary["size"] = (root / "결과.zip").stat().st_size
        (root / "저장내역.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        root.rename(parent / batch)
    return batch
