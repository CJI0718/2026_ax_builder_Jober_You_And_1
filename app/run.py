"""ver0 시연 웹 (Flask, 로컬 전용).

실행: python app/run.py  →  http://127.0.0.1:5000
- data/raw 의 시험 급여대장을 시작할 때 일괄 처리한다.
- 업로드 파일은 outputs/uploads/ 에만 저장한다 (git 제외).
- 발송은 모의(실제 전송 없음). 이력은 outputs/send_log.jsonl.
- "결과 저장" → outputs/결과/<사업장>/<귀속월>/ 에 명세서 PDF(확정 건) · 급여데이터 xlsx · json.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
from decimal import Decimal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from flask import (Flask, Response, abort, redirect, render_template, request,  # noqa: E402
                   url_for)
from werkzeug.utils import secure_filename  # noqa: E402

from jober_payroll.export import save_results, write_statement_pdf  # noqa: E402
from jober_payroll.pipeline import (SUPPORTED, cross_check, process_file,  # noqa: E402
                                    record_to_dict, summarize)
from jober_payroll.schema import ItemKind, Status  # noqa: E402
from jober_payroll.verify import legal_checklist, won  # noqa: E402

RAW = os.path.join(ROOT, "data", "raw")
OUT = os.path.join(ROOT, "outputs")
UPLOADS = os.path.join(OUT, "uploads")
SEND_LOG = os.path.join(OUT, "send_log.jsonl")
CHANNELS = ["카카오 알림톡", "이메일", "문자(SMS/LMS)"]

app = Flask(__name__)
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.jinja_env.filters["won"] = won

STATE = {"results": {}, "index": {}, "processed_at": None}


def _key(source, fname):
    return f"{source}:{fname}"


def load_all():
    results = {}
    for f in sorted(os.listdir(RAW)):
        if f.lower().endswith(SUPPORTED) and not f.startswith("~$"):
            results[_key("sample", f)] = process_file(os.path.join(RAW, f))
    if os.path.isdir(UPLOADS):
        for f in sorted(os.listdir(UPLOADS)):
            if f.lower().endswith(SUPPORTED):
                results[_key("upload", f)] = process_file(os.path.join(UPLOADS, f))
    cross_check(list(results.values()))
    STATE["results"] = results
    STATE["index"] = {r.record_id: (k, r) for k, res in results.items() for r in res.records}
    STATE["processed_at"] = dt.datetime.now().strftime("%H:%M:%S")


def _ensure():
    if not STATE["results"]:
        load_all()


def read_log():
    if not os.path.exists(SEND_LOG):
        return []
    with open(SEND_LOG, encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


@app.route("/")
def dashboard():
    _ensure()
    rows = []
    for k, res in STATE["results"].items():
        s = summarize(res)
        s["key"], s["source"] = k, k.split(":", 1)[0]
        rows.append(s)
    tot = {x: sum(r[x] for r in rows) for x in ("n", "확정", "보류", "제외")}
    return render_template("dashboard.html", rows=rows, tot=tot, processed_at=STATE["processed_at"],
                           nsent=len(read_log()))


@app.post("/reload")
def reload():
    load_all()
    return redirect(url_for("dashboard"))


@app.post("/upload")
def upload():
    f = request.files.get("file")
    if not f or not f.filename:
        return redirect(url_for("dashboard"))
    name = secure_filename(f.filename) if not any(ord(ch) > 127 for ch in f.filename) else os.path.basename(f.filename)
    if not name.lower().endswith(SUPPORTED):
        return render_template("message.html", title="지원하지 않는 형식",
                               body=f"xlsx·csv·pdf만 올릴 수 있어요: {name}"), 400
    os.makedirs(UPLOADS, exist_ok=True)
    path = os.path.join(UPLOADS, name)
    f.save(path)
    load_all()
    return redirect(url_for("file_view", key=_key("upload", name)))


@app.route("/file/<path:key>")
def file_view(key):
    _ensure()
    res = STATE["results"].get(key) or abort(404)
    period = request.args.get("period", "")
    status = request.args.get("status", "")
    recs = [r for r in res.records if (not period or r.period == period) and (not status or r.status.value == status)]
    periods = sorted({r.period for r in res.records if r.period})
    return render_template("file.html", key=key, res=res, recs=recs, periods=periods, period=period,
                           status=status, s=summarize(res), channels=CHANNELS)


@app.route("/statement/<rid>")
def statement(rid):
    _ensure()
    key, rec = STATE["index"].get(rid) or abort(404)
    review = request.args.get("view") == "review"
    calc_rows = [i for i in rec.pay_items() if i.calc_basis]
    sent = [x for x in read_log() if x["record_id"] == rid]
    return render_template("statement.html", rec=rec, key=key, review=review, calc_rows=calc_rows,
                           legal=legal_checklist(rec), pays=[i for i in rec.pay_items() if i.amount.value],
                           deds=[i for i in rec.deduction_items() if i.amount.value],
                           channels=CHANNELS, sent=sent, Status=Status)


@app.route("/statement/<rid>.pdf")
def statement_pdf(rid):
    """확정 건만 PDF 발급 (보류·제외는 거부)."""
    _ensure()
    _, rec = STATE["index"].get(rid) or abort(404)
    if rec.status != Status.CONFIRMED:
        abort(403)
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "s.pdf")
        if not write_statement_pdf(rec, p):
            abort(500)
        data = open(p, "rb").read()
    from urllib.parse import quote
    name = f"임금명세서_{rec.workplace}_{rec.period}_{rec.employee.name}.pdf"
    return Response(data, mimetype="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@app.post("/send")
def send():
    _ensure()
    ids = request.form.getlist("rid")
    channel = request.form.get("channel", CHANNELS[0])
    now = dt.datetime.now().isoformat(timespec="seconds")
    os.makedirs(OUT, exist_ok=True)
    with open(SEND_LOG, "a", encoding="utf-8") as f:
        for rid in ids:
            hit = STATE["index"].get(rid)
            if not hit:
                continue
            _, rec = hit
            ok = rec.status == Status.CONFIRMED
            f.write(json.dumps({
                "at": now, "record_id": rid, "file": rec.file, "workplace": rec.workplace,
                "period": rec.period, "name": rec.employee.name, "birth": rec.employee.birth,
                "channel": channel, "net": str(rec.net.value) if rec.net and rec.net.value is not None else None,
                "result": "모의 발송 완료 (실제 전송 없음)" if ok else f"차단: {rec.status.value} 건은 발송 불가",
                "contact": "연락처 명부 미연결 — 공식 배포 ZIP 확보 후 매칭 예정",
            }, ensure_ascii=False) + "\n")
    return redirect(url_for("sent"))


@app.post("/save")
def save():
    """선택한 파일(key) 또는 전체를 outputs/결과/<사업장>/<귀속월>/ 에 보관."""
    _ensure()
    key = request.form.get("key")
    targets = [STATE["results"][key]] if key else list(STATE["results"].values())
    s = save_results(targets, OUT)
    s["root"] = os.path.abspath(s["root"])
    for f in s["folders"]:
        f["rel"] = os.path.relpath(f["path"], ROOT)
        f["files"] = sorted(os.listdir(f["path"]))
        f["pdfs"] = sorted(os.listdir(os.path.join(f["path"], "명세서")))
    return render_template("saved.html", s=s, key=key)


@app.route("/sent")
def sent():
    return render_template("sent.html", log=list(reversed(read_log())))


@app.route("/export/<path:key>.json")
def export(key):
    _ensure()
    res = STATE["results"].get(key) or abort(404)
    body = json.dumps({"summary": summarize(res), "records": [record_to_dict(r) for r in res.records]},
                      ensure_ascii=False, indent=2, default=str)
    return Response(body, mimetype="application/json; charset=utf-8")


if __name__ == "__main__":
    load_all()
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=False)
