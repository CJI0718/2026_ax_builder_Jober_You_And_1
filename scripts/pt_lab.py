"""로컬 PT 전용. 동일한 가상 엑셀을 규칙과 과거 두 배치표로 읽고 CSV 기준값과 대조한다."""
from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path
import tempfile

from flask import Blueprint, render_template, request, send_file
import openpyxl

from jober_payroll import pipeline
from jober_payroll.llm import assist, challenge, config, layout, views
from jober_payroll.verify import sums_passed, verify_all

bp = Blueprint("lab", __name__, url_prefix="/pt")
RUNS = Path(config.ROOT) / "loop" / "llm" / "runs"
# 주소와 파일 이름은 모두 고정. 12/10 ReAct 기록은 모드 구분 필드 도입 전이다.
CASES = {
    "C1": ("한 사람 세 줄", "F8",  "20261214-222554", "20261210-204328"),
    "C2": ("코드와 범례",   "O3",  "20261214-222555", "20261210-204353"),
    "C3": ("세로 명세",     "B17", "20261214-222556", "20261210-204417"),
    "C4": ("지급·공제 좌우", "I6", "20261214-222557", "20261210-204439"),
}
METHODS = {"rule": "규칙", "cascade": "Cascade", "react": "ReAct"}


@bp.get("/practice.csv")
def practice():
    """직접 업로드·수정할 수 있는 가상 파일. 첫 직원의 실지급액 한 칸만 다르게 만든다."""
    path = next((Path(config.ROOT) / "data" / "demo").glob("*_2026-07_*.csv"))
    with path.open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.reader(source))
    rows[0][0] = rows[0][0].replace("데모카페", "가상연습카페")
    net = rows[1].index("세후 지급액")
    rows[2][net] = f"{int(rows[2][net].replace(',', '')) + 100_000:,}"
    buf = io.StringIO()
    csv.writer(buf).writerows(row for row in rows if row and row[0].strip() != "합계")
    return send_file(io.BytesIO(buf.getvalue().encode("utf-8-sig")), as_attachment=True,
                     download_name="가상연습카페_급여대장_2026-07.csv", mimetype="text/csv")


def workbook(directory, case, issue):
    _, address, *_ = CASES[case]
    path = next(Path(f) for f, label in challenge.make(directory)[:4] if label.startswith(case + " "))
    if issue:
        book = openpyxl.load_workbook(path)
        book.active[address].value += 100_000
        book.save(path)
        book.close()
    return path


def replay(path, stamp, method, grids):
    saved = json.loads((RUNS / f"{stamp}_{path.name}.json").read_text(encoding="utf8"))
    info = saved["summary"]
    if (info["file"] != path.name or info["source"] != "모델"
            or info.get("mode", "react") != method):
        raise ValueError("다른 양식 또는 방식의 기록")
    result = layout.apply(saved["spec"], grids)
    for row in result.records:
        row.questions.append(assist.TRUST_Q)
    verify_all(result.records)
    return result


def compare(path, case):
    if config.enabled() or os.environ.get("JOBER_AI_HEADERS") != "0":
        raise RuntimeError("외부 연결을 끈 발표 모드에서만 사용할 수 있어요.")
    truth = challenge.truth()
    rule = pipeline.process_file(str(path))
    pipeline.finish([rule])
    grids = views.views(str(path))
    results = {}
    for method, stamp in zip(METHODS, (None, *CASES[case][2:])):
        try:
            result = replay(path, stamp, method, grids) if stamp else rule
            # 같은 사람이 중복되거나 주소가 빠졌을 때도 성공한 것처럼 보여 주지 않는다.
            rows = {(r.employee.name, r.period): r for r in result.records}
            if (len(rows) != len(result.records) or rows.keys() != truth.keys()
                    or any(not a or not a.source or not a.source.cell for r in rows.values()
                           for a in (r.gross, r.deduction_total, r.net))):
                raise ValueError("대조할 직원 또는 원본 위치 부족")
            results[method] = dict(score=challenge.score(result, truth),
                                   people=[(rows[key], sums_passed(rows[key])) for key in truth])
        except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError):
            results[method] = None
    return results, len(truth)


@bp.get("/compare")
def show():
    case = request.args.get("case", "C1")
    if case not in CASES:
        case = "C1"
    issue = request.args.get("issue") == "1"
    method = request.args.get("method", "rule")
    if method not in METHODS:
        method = "rule"
    with tempfile.TemporaryDirectory(prefix="jober-example-") as directory:
        path = workbook(directory, case, issue)
        if request.args.get("download") == "1":
            name = path.stem + ("_오류예시" if issue else "_정상예시") + path.suffix
            return send_file(io.BytesIO(path.read_bytes()), as_attachment=True, download_name=name,
                             mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        results, total = compare(path, case)
    index = request.args.get("person", 0, type=int)
    return render_template("pt_lab.html", co=None, cases=CASES, case=case, methods=METHODS, method=method,
                           issue=issue, results=results, total=total, index=index if 0 <= index < total else 0)
