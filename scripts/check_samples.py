"""발표용 서버에서 배포 가상 자료의 회사·파일·직원 화면과 PDF를 모두 확인한다.

python scripts/check_samples.py
발송 없이 임시 저장소만 사용한다. 확인한 숫자와 오래 걸린 화면을 마지막에 표시한다.
"""
from __future__ import annotations

import argparse
from collections import Counter
from io import BytesIO
import json
from pathlib import Path, PurePosixPath
import tempfile
from time import perf_counter
from urllib.parse import quote
from zipfile import ZipFile

import openpyxl
import pymupdf

from pt import prepare, require


def check_archive(c, index):
    save = c.post("/save")
    require(save.status_code == 303, "전체 저장")
    saved = c.get(save.location)
    require(saved.status_code == 200 and "8건의 이름·지급일·금액이 겹쳐요" in saved.text, "저장 결과와 중복 안내")
    response = c.get(save.location + "/download")
    require(response.status_code == 200 and response.mimetype == "application/zip", "급여 ZIP 다운로드")
    with ZipFile(BytesIO(response.data)) as z:
        names = z.namelist()
        require(z.testzip() is None and len({x.casefold() for x in names}) == len(names), "압축 무결성과 파일명")
        seen, expected = set(), set()
        for name in (x for x in names if x.endswith(".json")):
            report = json.loads(z.read(name))
            path = PurePosixPath(name)
            xlsx = path.with_suffix(".xlsx").as_posix()
            expected.update([name, xlsx])
            book = openpyxl.load_workbook(BytesIO(z.read(xlsx)), read_only=True)
            try:
                rows = list(book["요약"].values)[1:]
                require(len(rows) == len(report["records"]), "엑셀과 JSON 행 수")
                for row, r in zip(rows, report["records"]):
                    rid = r["record_id"]
                    require(rid not in seen and rid in index, "저장본 직원 ID")
                    seen.add(rid)
                    rec = index[rid][1]
                    require(row[0] == rec.status.value and row[2] == rec.employee.name, "상태·이름")
                    require(report["workplace"] == rec.workplace and row[7] == rec.period, "회사와 귀속월")
                    require(row[11] == (rec.net.value if rec.net else None), "실지급액")
                    ref = r["statement_file"]
                    require((row[14] or None) == ref, "엑셀과 JSON의 PDF 참조 일치")
                    require(bool(ref) == (r["status"] == "확정"), "명세서 발급 대상")
                    if ref:
                        pdf = (path.parent / ref).as_posix()
                        require(pdf not in expected and z.read(pdf).startswith(b"%PDF"), "직원별 PDF 파일")
                        expected.add(pdf)
            finally:
                book.close()
        require(seen == set(index) and set(names) == expected, "누락·중복·다른 파일 없음")
        print("내려받은 ZIP", dict(Counter(PurePosixPath(n).suffix for n in names)), "대조", len(seen), "건")


def check_samples(run):
    run.app.config.update(TESTING=True)
    c = run.app.test_client()
    stats, times = Counter(), []
    failures = []

    def visit(path, expect=200):
        start = perf_counter()
        page = c.get(path)
        times.append((perf_counter() - start, path))
        if page.status_code != expect:
            failures.append(f"{path} → HTTP {page.status_code} (예상 {expect})")
        stats[page.status_code] += 1
        return page

    visit("/?pick=1")
    visit("/admin")
    require(c.post("/pt/agency").status_code == 302, "대리인 화면의 가상 거래처 버튼")
    results, index = run.STATE["results"], run.STATE["index"]
    require(len(results) == 15, "파일 15개")
    require(len(index) == sum(len(r.records) for r in results.values()) == 91, "직원 내역 91건과 고유 ID")
    for path in ("/admin", "/sent", "/log", "/rules", "/?pick=1"):
        visit(path)
    for wp, company in run._companies().items():
        name = quote(wp, safe="")
        visit(f"/settings/{name}")
        for p in company["periods"]:
            stats["사업장·월"] += 1
            for tab in ("", "files", "check", "insurance", "send", "settings"):
                visit(f"/c/{name}/{p}/{tab}")
    for key, res in results.items():
        name = quote(key, safe="")
        visit(f"/file/{name}")
        visit(f"/inquiry/{name}")
        exported = visit(f"/export/{name}.json").get_json()
        require(len(exported["records"]) == len(res.records) > 0, "표준 JSON 행 수")
    for rid, (key, rec) in index.items():
        stats[rec.status.value] += 1
        visit(f"/review/{rid}")
        visit(f"/statement/{rid}")
        visit(f"/statement/{rid}?view=review")
        if rec.status != run.Status.CONFIRMED:
            visit(f"/statement/{rid}.pdf", 403)
            continue
        pdf = visit(f"/statement/{rid}.pdf")
        if pdf.status_code != 200:
            continue
        with pymupdf.open(stream=pdf.data, filetype="pdf") as doc:
            stats["PDF"] += 1
            stats["페이지"] += len(doc)
            text = "".join("".join(p.get_text() for p in doc).split())
            for label, value in [("성명", rec.employee.name), ("총액", run.won(rec.gross.value)),
                                 ("공제", run.won(rec.deduction_total.value)), ("실지급", run.won(rec.net.value))]:
                if "".join(value.split()) not in text:
                    failures.append(f"{rid} PDF {label} 미일치")
    print("가상 파일", len(results), "개 · 사업장", len(run._companies()), "곳 ·", dict(stats))
    print("응답 시간 상위 3건", [(round(t, 3), url) for t, url in sorted(times, reverse=True)[:3]])
    check_archive(c, index)
    require(not run.read_log(), "발송 이력 없음")
    require(not failures, f"{len(failures)}건 오류 / " + ", ".join(failures[:8]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--embedded", action="store_true", help="시스템 글꼴을 빼고 PyMuPDF 내장 한글 글꼴로 검사")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="jober-samples-") as tmp:
        run = prepare(Path(tmp))
        if args.embedded:
            from jober_payroll import export
            export._FONT_DIRS = []
        check_samples(run)
