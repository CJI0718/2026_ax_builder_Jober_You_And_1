"""ver1 시연 웹 (Flask, 로컬 전용).

화면은 두 가지: 경영주용(회사·급여 담당자 — 회사 하나 · 귀속월 하나의 업무 흐름) / 대리인용(세무·노무 사무소 — 거래처 여러 곳)
  /                       회사 고르기 (시제품: 로그인 대신)
  /c/<사업장>/<귀속월>/     홈 → 자료함 → 확인 → 명세서·발송 → 회사 설정
  /admin                  대리인용 보기 (올린 파일·거래처 전체, 시험 데이터 검증용)

ver1 추가: 검토·수정 화면(원본 나란히 보기) → 다시 검산 → 확정, 위임 규칙, 승인 이력,
          사무소 확인 요청문 초안, 회사별 명세서 설정. 조치·이력은 outputs/review/ (git 제외).

실행: python app/run.py  →  http://127.0.0.1:5000
- 빈 상태로 시작한다. 급여대장을 올리면(여러 개 한 번에 가능) 처리한다.
  `python app/run.py --samples` 로 켜면 data/raw 시험 급여대장 15개를 미리 불러온다.
- 업로드 파일은 outputs/uploads/ 에만 저장한다 (git 제외).
- "처음 상태로" → 업로드·발송 이력·저장 결과를 지우고 빈 화면으로.
- 발송은 모의(실제 전송 없음). 이력은 outputs/send_log.jsonl.
- "결과 저장" → outputs/결과/<저장본>/<사업장>/<귀속월>/ 에 명세서 PDF(확정 건) · 급여데이터 xlsx · json.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from decimal import Decimal

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from flask import (Flask, Response, abort, has_request_context, redirect, render_template, request,  # noqa: E402
                   url_for)
from werkzeug.utils import secure_filename  # noqa: E402
from werkzeug.routing import BaseConverter, ValidationError  # noqa: E402
import worklist  # noqa: E402
import ai_settings  # noqa: E402
import file_scope  # noqa: E402
import desk_roster  # noqa: E402

from jober_payroll import offices as OF  # noqa: E402
from jober_payroll import delivery  # noqa: E402
from jober_payroll.send_history import HistoryError, SendHistory  # noqa: E402
from jober_payroll.comparison import repeated_rows  # noqa: E402
from jober_payroll.context import missing_workplace  # noqa: E402
from jober_payroll import review as RV  # noqa: E402
from jober_payroll import suggest as SG  # noqa: E402
from jober_payroll.headers import norm as hnorm  # noqa: E402
from jober_payroll.normalize import calendar_date, valid_birth  # noqa: E402
from jober_payroll.std_items import BY_CODE as STD_ITEMS  # noqa: E402
from jober_payroll.export import logo_png, save_batch, write_statement_pdf  # noqa: E402
from jober_payroll.pipeline import (SUPPORTED, finish, process_file,  # noqa: E402
                                    record_to_dict, summarize)
from jober_payroll.schema import ItemKind, Status  # noqa: E402
from jober_payroll.verify import hours_text, legal_checklist, memo_candidates, won  # noqa: E402

RAW = os.path.join(ROOT, "data", "raw")
OUT = os.environ.get("JOBER_OUTPUT_DIR") or os.path.join(ROOT, "outputs")
UPLOADS = os.path.join(OUT, "uploads")
SEND_LOG = os.path.join(OUT, "send_log.jsonl")
REVIEW_DIR = os.path.join(OUT, "review")
CHANNELS = ["카카오 알림톡", "이메일", "문자(SMS/LMS)"]

class CompanyName(BaseConverter):
    """사업장명 하나를 URL 한 구간으로 유지한다. '/'는 서버에서 라우팅 전에 풀린다."""

    def to_url(self, value):
        if "/" in value or "\\" in value or value in (".", "..") or value.startswith("~w-"):
            return "~w-" + value.encode("utf-8").hex()
        return super().to_url(value)

    def to_python(self, value):
        if not value.startswith("~w-"):
            return value
        try:
            decoded = bytes.fromhex(value[3:]).decode("utf-8")
        except ValueError:
            raise ValidationError() from None
        if not decoded or self.to_url(decoded) != value:
            raise ValidationError()
        return decoded


app = Flask(__name__)
app.url_map.converters["company"] = CompanyName
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.jinja_env.filters["won"] = won
app.jinja_env.filters["hours"] = hours_text
app.jinja_env.filters["oplabel"] = lambda op: RV.OP_LABELS.get(op, op)
app.jinja_env.globals["describe"] = RV.describe
app.jinja_env.globals["version"] = delivery.version
app.jinja_env.globals["reading"] = worklist.reading
app.jinja_env.globals["demo_target"] = delivery.target
app.jinja_env.globals["repeated"] = lambda rec: _repeated(rec)
from jober_payroll.audit import worst as _audit_worst  # noqa: E402 — docs/20 공제 검산 배지
app.jinja_env.globals["audit_worst"] = _audit_worst

STATE = {"results": {}, "index": {}, "processed_at": None, "paths": {}}
STORE = RV.Store(REVIEW_DIR)
PRELOAD_SAMPLES = "--samples" in sys.argv
_web = sys.modules[__name__]


def candidates_for(rec):
    """과거의 별도 헤더 추천기에도 제목 전용 자료를 넘기지 않는다."""
    key, _ = STATE["index"].get(rec.record_id, (None, None))
    result = STATE["results"].get(key)
    allow = bool(result and result.ai_provider == "openai" and ai_settings.current(_web) == "openai")
    return SG.candidates_for(rec, allow_ai=allow)


def _key(source, fname):
    return f"{source}:{fname}"


@app.errorhandler(404)
def missing_page(error):
    return render_template("message.html", title="이 화면을 다시 열 수 없어요",
                           body="원본을 교체하거나 자료를 초기화하면 이전 링크가 만료될 수 있어요. 현재 목록에서 다시 선택해 주세요."), 404


@app.errorhandler(413)
def too_large(error):
    size = app.config.get("MAX_CONTENT_LENGTH")
    hint = f"한 번에 {size / (1024 * 1024):g}MB 미만으로 " if size else ""
    return render_template("message.html", title="파일 용량이 너무 커요",
                           body=f"{hint}파일을 나눠 올리거나 엑셀 원본을 선택해 주세요."), 413


def load_all(prepared=None):
    STATE.pop("desk_rosters", None)
    results, paths = {}, {}
    if PRELOAD_SAMPLES:
        for f in sorted(os.listdir(RAW)):
            if f.lower().endswith(SUPPORTED) and not f.startswith("~$") and _key("sample", f) not in STORE.hidden_files:
                paths[_key("sample", f)] = os.path.join(RAW, f)
    if os.path.isdir(UPLOADS):
        for f in sorted(os.listdir(UPLOADS)):
            if f.lower().endswith(SUPPORTED):
                paths[_key("upload", f)] = os.path.join(UPLOADS, f)
    for k, p in paths.items():
        results[k] = prepared[k] if prepared and k in prepared else ai_settings.read_file(_web, p)
    finish(list(results.values()), STORE)
    STATE["file_scope"] = file_scope.pending(STORE, results)
    STATE["results"], STATE["paths"] = results, paths
    STATE["index"] = {r.record_id: (k, r) for k, res in results.items() for r in res.records}
    STATE["repeated"] = repeated_rows(r for res in results.values() for r in res.records)
    STATE["processed_at"] = dt.datetime.now().strftime("%H:%M:%S")


def _ensure():
    if STATE["processed_at"] is None:
        load_all()


def send_history():
    """한 요청의 목록, 인원 계산, 보내기에서 동일한 이력을 본다."""
    if not has_request_context():
        return SendHistory(SEND_LOG)
    if "jober.history" not in request.environ:
        request.environ["jober.history"] = SendHistory(SEND_LOG)
    return request.environ["jober.history"]


def read_log():
    return send_history().rows


@app.errorhandler(HistoryError)
def history_error(exc):
    return render_template("message.html", title="발송 이력 확인이 필요해요", body=str(exc), history_issue=""), 409


def _q(v):
    from urllib.parse import quote
    return quote(v or "", safe="")


def _cookie(name):
    """회사·귀속월 쿠키 (한글이라 URL 인코딩해 저장)."""
    from urllib.parse import unquote
    v = request.cookies.get(name)
    return unquote(v) if v else None


def reviewer():
    return (request.cookies.get("reviewer") or "담당자").strip()[:20] or "담당자"


_QUEUE_VIEWS = {"next_review", "review_view", "review_act", "review_undo", "statement"}


def _queue_mode():
    if not has_request_context() or request.endpoint not in _QUEUE_VIEWS:
        return None
    key = request.args.get("queue")
    if not key and request.endpoint == "next_review":
        key = request.args.get("scope")  # 이전 전체 검토 링크
    return key if key in ("all", "office") else None


@app.url_defaults
def _keep_review_queue(endpoint, values):
    """화면의 URL로만 범위를 이어 간다. 같은 브라우저의 다른 회사 탭에는 적용하지 않는다."""
    if endpoint in _QUEUE_VIEWS and "queue" not in values and (mode := _queue_mode()):
        values["queue"] = mode


@app.context_processor
def _inject():
    co = None
    va = request.view_args or {}
    wp, period = (va["wp"], va["period"]) if "wp" in va and "period" in va else (_cookie("co_wp"), _cookie("co_period"))
    if "rid" in va and va["rid"] in STATE["index"]:      # 검토·명세서 화면: 그 직원의 회사·귀속월
        _r = STATE["index"][va["rid"]][1]
        wp, period = _r.workplace, _pkey(_r)
    if request.endpoint == "settings" and "workplace" in va:
        wp = va["workplace"]
        periods = _companies().get(wp, {}).get("periods", [])
        if period not in periods:
            period = periods[-1] if periods else None
    if request.endpoint in ("dashboard", "home_root", "file_view", "sent", "approval_log"):
        wp = None
    if wp and STATE["results"]:
        recs = _co_records(wp, period)
        if recs:
            co = {"wp": wp, "period": period, "periods": _companies().get(wp, {}).get("periods", []),
                  "hold": sum(1 for _, r in recs if r.status == Status.REVIEW)}
    history = request.environ.get("jober.history")
    return {"reviewer": reviewer(), "nrules": len(STORE.rules), "co": co, "agency_queue": _queue_mode(),
            "history_issue": history.problem if history else ""}


def _where():
    """올린 파일이 어디서 처리되는지 화면에 사실대로 적는다 (docs/24: 인터넷 서버에서도 '내 PC에서만'이라고 나오던 것)."""
    if app.config.get("PT_MODE"):
        return "PT 모드 · 내 PC에서 처리 · 가상 자료 전용 · 외부 전송 없음"
    place = ("인터넷 시험 서버에서 처리 — 가상 데이터만 올려 주세요"
             if app.config.get("HOSTED") or os.environ.get("JOBER_PASSWORD") else "내 PC에서 처리")
    ai = upload_ai_notice() or "외부 전송 없음"
    return f"{place}, {ai}"


app.jinja_env.globals["where_processed"] = _where


@app.template_global()
def upload_ai_notice():
    choice = ai_settings.current(_web)
    if choice == "openai":
        return "자동 판독이 어려운 급여대장은 표 내용이 OpenAI로 전송될 수 있어요."
    if choice != "off":
        return "규칙으로 읽기 어려우면 승인된 열 제목만 OpenGateway로 보내요."
    return ""


def _ocr_issue(path):
    """OCR 실행 불가와 실행 후 직원 표를 찾지 못한 경우를 구분한다."""
    try:
        scans = [g for g in RV._grids(path) if g.kind == "ocr"]
        if any(str(c.value).startswith("OCR 불가") for g in scans for c in g.cells.values()):
            return "스캔본·사진은 이 서버에서 읽을 수 없어요. 글자를 선택할 수 있는 PDF나 원본 급여대장을 요청해 주세요."
        if scans:
            return "스캔에서 직원 표를 찾지 못했어요. 글자를 선택할 수 있는 PDF나 항목명과 금액이 선명한 원본을 요청해 주세요."
    except Exception:
        return None


def _unread():
    """직원을 한 명도 못 읽은 파일과 이유 — 회사 고르기에 안 나타나므로 따로 알린다."""
    out = []
    for k, res in STATE["results"].items():
        if res.records or k.startswith("sample:"):
            continue
        log = " ".join(res.skipped + res.errors)
        if issue := worklist.upload_issue(res):
            why = issue
        elif "호출 실패" in log:
            code = re.search(r"HTTP (\d{3})", log)
            why = {"401": "AI 키가 맞지 않아요 (OPENAI_API_KEY 확인)", "403": "AI 키에 이 모델을 쓸 권한이 없어요",
                   "404": "AI 키의 프로젝트에서 이 모델을 쓸 수 없어요",
                   "429": "AI 사용 한도나 잔액이 부족해요 (OpenAI 결제·한도 확인)"}.get(code.group(1) if code else "")
            if "OPENAI_API_KEY 없음" in log:
                why = "AI 키가 설정되지 않았어요 (OPENAI_API_KEY 확인)"
            elif "OPENAI_API_KEY 형식 오류" in log:
                why = "AI 키 모양이 이상해요. 키만 다시 복사해 넣어 주세요 (OPENAI_API_KEY)"
            elif not why:
                why = "AI 호출에 실패했어요. 연결 상태와 모델 설정을 확인해 주세요."
                detail = re.search(r"HTTP \d{3}(?: [a-z][a-z0-9_]{1,45}(?![\w-]))?", log)
                if detail:
                    why += f" ({detail.group()})"
        elif "AI 사용 상한" in log:
            why = "오늘 AI로 읽을 수 있는 파일 수를 다 썼어요"
        elif any("값이 서로 너무 멀리" in err for err in res.errors):
            why = "원본의 값이 너무 멀리 떨어져 있어요. 제목과 단위, 표를 새 시트에 모아 다시 올려 주세요."
        elif any(err.startswith(("파일 열기 실패: 암호가 걸린", "파일 열기 실패: 배포용 한글")) for err in res.errors):
            why = "보호된 문서라 읽을 수 없어요. 작성처에 열람 가능한 급여대장을 요청해 주세요."
        elif any(err.startswith("파일 열기 실패: 문단") for err in res.errors):
            why = "문단마다 항목의 수나 순서가 달라요. 탭이나 세로줄을 확인하거나 칸이 나뉜 표를 요청해 주세요."
        elif any(err.startswith("파일 열기 실패: 겹친 표") for err in res.errors):
            why = "겹친 표의 직원 범위를 구별하기 어려워요. 바깥 틀을 빼고 급여표만 저장해 주세요."
        elif any("파일 열기 실패" in err for err in res.errors):
            why = "파일을 열지 못했어요. 실제 형식과 확장자, 암호 설정이나 파일 손상 여부를 확인해 주세요."
        elif issue := _ocr_issue(STATE["paths"][k]):
            why = issue
        else:
            why = "직원 표를 찾지 못했어요" + ("" if "LLM 보조" in log else " (AI 보조가 꺼져 있어요)")
        out.append((res.file, why))
    return out


# ───────────────────────── 회사(사업장) · 귀속월 단위

def _pkey(r):
    return r.period or "미상"


def _companies():
    """{사업장: {n, periods, 확정, 보류, 제외, files}} — 한 파일에 여러 회사가 있으면 회사별로 나뉜다."""
    out = {}
    for k, res in STATE["results"].items():
        for r in res.records:
            c = out.setdefault(r.workplace, {"n": 0, "periods": set(), "확정": 0, "보류": 0, "제외": 0, "files": set()})
            c["n"] += 1
            c["periods"].add(_pkey(r))
            c[r.status.value] = c.get(r.status.value, 0) + 1
            c["files"].add(k)
    for c in out.values():
        c["periods"] = sorted(c["periods"])
    return out


def _co_records(wp, period=None):
    return [(k, r) for k, res in STATE["results"].items() for r in res.records
            if r.workplace == wp and (period is None or _pkey(r) == period)]


def _co_files(wp, period):
    keys = []
    for k, r in _co_records(wp, period):
        if k not in keys:
            keys.append(k)
    return keys


def _locked_files(keys):
    """검토 요청본 문구가 있고 아직 확정본 확인을 받지 않은 파일."""
    return [k for k in keys if RV.draft_open(STATE["results"][k], STORE)]


def _draft_info(key, wp, period):
    """확정본 확인은 파일 전체, 화면의 확인 단추와 사무소 요청은 해당 거래처·월·파일 버전에 묶는다."""
    res = STATE["results"][key]
    scope = sorted({(r.workplace, _pkey(r)) for r in res.records})
    revision = hashlib.sha256(json.dumps([key, res.sha, wp, period, scope]).encode()).hexdigest()
    asked = [x for x in STORE.inquiries_for(res.file)
             if x.get("kind") == "확정본 요청" and x.get("revision") == revision]
    summary = ""
    if len(scope) > 1:
        summary = (f"이 파일은 사업장 {len({w for w, p in scope})}곳, 귀속월 {len({p for w, p in scope})}개를 담고 있어요. "
                   "확정본 확인은 파일 전체에 적용돼요.")
    return {"revision": revision, "asked": asked, "scope": summary}


def _repeated(rec):
    return rec.record_id in STATE.get("repeated", ())


def _co_render(tpl, wp, period, **kw):
    """회사 화면 공통: 쿠키에 현재 회사·귀속월을 기억한다 (시제품 — 로그인 대신)."""
    from flask import make_response
    resp = make_response(render_template(tpl, wp=wp, period=period, **kw))
    resp.set_cookie("co_wp", _q(wp), max_age=60 * 60 * 24 * 30)
    resp.set_cookie("co_period", _q(period), max_age=60 * 60 * 24 * 30)
    return resp


def _co_or_404(wp, period):
    _ensure()
    recs = _co_records(wp, period)
    if not recs:
        if wp in _companies():
            return redirect(url_for("co_home", wp=wp, period=_companies()[wp]["periods"][-1]))
        return redirect(url_for("home_root", pick=1, msg=f"'{wp}'에 해당하는 직원이 없어요 (사업장명을 지정했거나 파일을 뺐을 수 있어요). 회사를 다시 골라 주세요."))
    return recs


def _summary(recs):
    scope = STATE.get("file_scope", {}).get((recs[0][1].workplace, recs[0][1].period)) if recs else None
    hold = [r for _, r in recs if r.status == Status.REVIEW]
    ok = [r for _, r in recs if r.status == Status.CONFIRMED]
    ex = [r for _, r in recs if r.status == Status.EXCLUDED]
    net = sum((r.net.value for r in ok + hold if r.net and r.net.value is not None), Decimal(0))
    dates = sorted({r.pay_date for _, r in recs if r.pay_date and r.status != Status.EXCLUDED})
    missing = sum(1 for r in ok + hold if not r.net or r.net.value is None)
    return {"n": len(recs), "hold": hold, "ok": ok, "ex": ex, "net": net, "dates": dates, "missing": missing,
            "repeated": sum(_repeated(r) for _, r in recs), "scope": scope}


def _period_comparison(wp, period, recs):
    """읽기가 끝난 두 달만 대조한다. 미확정·중복 자료나 파일 선택 대기 중에는 합계를 비교하지 않는다."""
    import period_compare

    before = period_compare.previous(period)
    if not before or missing_workplace(wp):
        return None

    def ready(pairs):
        s = _summary(pairs)
        if (not s["ok"] or s["hold"] or s["missing"] or s["repeated"] or s["scope"]
                or _locked_files({key for key, _ in pairs})):
            return []
        return s["ok"]

    current = ready(recs)
    if not current:
        return None
    prior = ready(_co_records(wp, before))
    if not prior:
        return None
    earlier = period_compare.previous(before)
    older = ready(_co_records(wp, earlier)) if earlier else []
    result = period_compare.compare(wp, period, current, prior, older)
    if result:
        by_id = {r.record_id: r for r in current + prior + older}
        result["versions"] = {rid: _review_revision(by_id[rid]) for change in result["changes"]
                              for rid in (change["current"], change["prior"], change["older"])}
    return result


def _co_sent(wp, period):
    return [x for x in read_log() if x.get("workplace") == wp and (x.get("period") or "미상") == period]


@app.get("/favicon.ico")
def favicon():
    return app.send_static_file("payroll.svg")


@app.route("/")
def home_root():
    """회사 고르기. 실제 서비스에서는 로그인한 회사로 바로 들어간다."""
    _ensure()
    cos = _companies()
    last = _cookie("co_wp")
    if last in cos and not request.args.get("pick"):
        p = _cookie("co_period")
        return redirect(url_for("co_home", wp=last, period=p if p in cos[last]["periods"] else cos[last]["periods"][-1]))
    rows = sorted(cos.items(), key=lambda kv: (missing_workplace(kv[0]), kv[0]))
    # 전에 보던 회사가 있는데 파일이 하나도 없다 = 파일을 뺐거나 서버가 다시 켜지며 지워짐 (처음 상태로 버튼은 쿠키도 지운다)
    return render_template("picker.html", rows=rows, msg=request.args.get("msg"), unread=_unread(), has_demo=bool(_mobile.demo_files()),
                           missing_workplace=missing_workplace, lost=last if last and not STATE["results"] else None)


@app.route("/c/<company:wp>/<period>/")
def co_home(wp, period):
    recs = _co_or_404(wp, period)
    if not isinstance(recs, list):
        return recs
    s = _summary(recs)
    keys = _co_files(wp, period)
    locked = [(k, STATE["results"][k]) for k in _locked_files(keys)]
    drafts = {k: _draft_info(k, wp, period) for k, _ in locked}

    todos = worklist.topics(s["hold"])
    # 금액 근거로 쓰지 않은 메모만 '참고'로 (메모로 항목을 추가한 직원은 제외)
    memos = [r for r in s["ok"] if r.memo and not any(i.synthetic and (i.amount.source.cell or "").startswith("메모 근거")
                                                        for i in r.items)]
    sent = _co_sent(wp, period)
    done = delivery.completed(sent)
    sent_ok = {delivery.version(r) for r in s["ok"] if delivery.version(r) in done}
    ready = [] if send_history().problem else [r for k, r in recs if r.status == Status.CONFIRMED
             and not _repeated(r) and k not in {key for key, _ in locked} and delivery.version(r) not in done]
    ledgers = {k: v for k, v in RV.same_ledger(STATE["results"]).items() if k in keys}
    office = sum(g["count"] for g in todos if g["owner"] == RV.OWNER_OFFICE)
    # 보험료 확인은 발송 잠금과 별도로 요약한다.
    from collections import Counter as _C
    _ln, _nn, _nr, _saved, _rows = _notice_lines(wp, period, recs)
    ins_layers = ("공제검산", "유형신호", "법정하한", "고지대조")
    ins = _C(a.state for _, r in recs for a in r.audits if a.layer in ins_layers)
    ins_checks = []          # 직원별로 묶어 한 줄씩: (레코드, [확인 필요 결과])
    for _, r in recs:
        bad = [a for a in r.audits if a.layer in ins_layers and a.state == "확인 필요"]
        if bad:
            ins_checks.append((r, bad))
    has_notice = bool(_saved)
    return _co_render("co_home.html", wp, period, s=s, keys=keys, locked=locked, drafts=drafts, todos=todos, memos=memos,
                      ins=ins, ins_checks=ins_checks, has_notice=has_notice, ready=ready, sent_count=len(sent_ok),
                      ledgers=ledgers, office=office, comparison=_period_comparison(wp, period, recs),
                      msg=request.args.get("msg"))


@app.post("/c/<company:wp>/<period>/final")
def co_final(wp, period):
    """검토 요청본 문구가 있는 파일: '세무사 확정본 맞음' 확인 또는 '사무소에 확정본 요청'."""
    _ensure()
    key = request.form.get("key")
    res = STATE["results"].get(key) or abort(404)
    if request.form.getlist("key") != [key] or key not in _co_files(wp, period):
        abort(404)
    info = _draft_info(key, wp, period)
    choice = request.form.getlist("do")
    if (choice not in (["confirm"], ["ask"]) or not RV.draft_open(res, STORE)
            or request.form.getlist("revision") != [info["revision"]]
            or (choice == ["ask"] and info["asked"])):
        return render_template("message.html", title="확정본 상태를 다시 확인해 주세요",
                               body="파일 또는 요청 상태가 달라져 이전 화면의 선택은 처리하지 않았어요.",
                               resume_url=url_for("co_home", wp=wp, period=period, _anchor="draft")), 409
    try:
        same = RV.file_sha(STATE["paths"][key]) == res.sha
    except (KeyError, OSError):
        same = False
    if not same:
        return render_template("message.html", title="원본 파일이 변경됐어요",
                               body="확정본 확인과 요청을 중단했어요. 거래처 현황에서 ‘전체 다시 처리’를 눌러 주세요."), 409
    by, reason = reviewer(), (request.form.get("reason") or "").strip()
    if choice == ["confirm"]:
        STORE.add_action("confirm_final", {"file": res.file, "sha": res.sha}, {"signals": [x["text"] for x in res.signals]},
                         by, reason or "세무사 확정본임을 확인", {"file": res.file, "workplace": wp, "period": period})
        msg = f"'{res.file}'을(를) 세무사 확정본으로 확인했어요. 발송 잠금을 풀었고 승인 이력에 남겼어요."
    else:
        sig = res.signals[0] if res.signals else {"text": "", "loc": ""}
        text = (f"[확정본 확인 요청] {wp} {period} 급여대장\n\n안녕하세요. {wp} 급여 담당자입니다.\n"
                f"받은 급여대장 '{res.file}'에 “{sig['text']}”({sig['loc']})라고 적혀 있어, 세무사님 확인이 끝난 확정본인지 여쭙습니다.\n"
                "확정본이면 회신만, 수정이 있으면 고친 파일을 보내 주세요. 회신 후 직원들에게 임금명세서를 보내겠습니다. 감사합니다.")
        to, _ = OF.recipient(STORE, wp, res.origin)
        STORE.record_inquiry(res.file, wp, "이메일", 1, by, text, kind="확정본 요청", to=to["name"] if to else "",
                             revision=info["revision"])
        msg = "사무소에 확정본 확인 요청문을 만들었어요 (모의 — 실제로 보내지 않음). 회신을 받으면 확정본 확인을 눌러 주세요."
    return redirect(url_for("co_home", wp=wp, period=period, msg=msg))


@app.route("/c/<company:wp>/<period>/files")
def co_files(wp, period):
    recs = _co_or_404(wp, period)
    if not isinstance(recs, list):
        return recs
    keys = _co_files(wp, period)
    ledgers = RV.same_ledger(STATE["results"])
    done = delivery.completed(_co_sent(wp, period))
    locked = set(_locked_files(keys))
    ready = set() if send_history().problem else {delivery.version(r) for key, r in recs if r.status == Status.CONFIRMED
             and not _repeated(r) and key not in locked and delivery.version(r) not in done}
    rows = []
    for k in keys:
        res = STATE["results"][k]
        mine = [r for r in res.records if r.workplace == wp and _pkey(r) == period]
        rows.append({"key": k, "res": res, "n": len(mine), "others": len({r.workplace for r in res.records} - {wp}),
                     "repeated": sum(_repeated(r) for r in mine),
                     "layouts": sorted({r.layout for r in mine}), "draft": RV.draft_open(res, STORE),
                     "hold": sum(r.status == Status.REVIEW for r in mine),
                     "verified": sum(len(r.checks) >= 3 and all(c.ok for c in r.checks) for r in mine),
                     "delegated": sum(bool(r.delegated) for r in mine),
                     "reference": next((r for r in mine if r.status == Status.REVIEW), mine[0]),
                     "final": RV.final_confirmation(res, STORE), "ledger": ledgers.get(k),
                     "stale": sum(len(r.stale) for r in mine), "sample": k.startswith("sample:"),
                     "origin": res.origin, "office": OF.match(STORE, wp, res.origin)})
    return _co_render("co_files.html", wp, period, rows=rows, s=_summary(recs), ready=len(ready),
                      locked=bool(locked), msg=request.args.get("msg"))


@app.route("/c/<company:wp>/<period>/check")
def co_check(wp, period):
    recs = _co_or_404(wp, period)
    if not isinstance(recs, list):
        return recs
    order = {Status.REVIEW: 0, Status.CONFIRMED: 1, Status.EXCLUDED: 2}
    rows = sorted((r for _, r in recs), key=lambda r: (order.get(r.status, 3), r.section or "", r.employee.name))
    groups = worklist.topics(rows)
    group = next((g for i, g in enumerate(groups) if str(i) == request.args.get("topic")), None)
    if group:
        rows = [r for r in rows if r.record_id in group["records"]]
    spans = {r.record_id: span for r in rows if (span := RV.source_span(r))}
    source_order = bool(spans) and request.args.get("order") != "name"
    if source_order:
        rows.sort(key=lambda r: (order.get(r.status, 3), worklist.queue_key(r)))
    matched = sum(len(r.checks) == 3 and all(c.ok for c in r.checks) for r in rows if r.record_id in spans)
    return _co_render("co_check.html", wp, period, rows=rows, s=_summary(recs), classify=RV.classify,
                      groups=groups, group=group, review_title=worklist.review_title, spans=spans,
                      source_order=source_order, matched=matched)


def _notice_lines(wp, period, recs):
    """docs/20: 저장된 공단 고지내역이 있으면 대조해 레코드에 '고지대조' 확인 결과를 다시 붙인다."""
    from jober_payroll import notice as NT
    rows = [r for _, r in recs if r.income_type.value != "사업소득"]
    for r in rows:
        r.audits = [a for a in r.audits if a.layer != "고지대조"]
    saved = NT.load_saved(OUT, wp, period)
    if not saved:
        return [], [], 0, None, rows
    nr, notes = NT.read_notice(saved)
    order = {"확인 필요": 0, "참고": 1}
    lines = sorted(NT.reconcile(rows, nr, period), key=lambda l: (order.get(l.state, 2), l.name))
    return lines, notes, len(nr), saved, rows


@app.route("/c/<company:wp>/<period>/insurance", methods=["GET", "POST"])
def co_insurance(wp, period):
    """docs/20: 4대보험 맞춰보기 — 공제 검산(요율표 재계산) + 공단 고지내역 대조 + 이번 달 일정."""
    from jober_payroll import notice as NT
    from jober_payroll.audit import CHECK as A_CHECK, INFO as A_INFO
    recs = _co_or_404(wp, period)
    if not isinstance(recs, list):
        return recs
    msg = request.args.get("msg")
    saved = NT.load_saved(OUT, wp, period)
    if request.method == "POST":
        if request.form.get("do") == "profile":
            from jober_payroll.audit import audit_all
            hc = (request.form.get("headcount") or "").strip()
            vals = {"headcount": int(hc) if hc.isdigit() and 0 < int(hc) < 100000 else None,
                    "form": request.form.get("form") if request.form.get("form") in ("개인", "법인") else "",
                    "durunuri": request.form.get("durunuri") == "on"}
            STORE.save_profile(wp, vals, reviewer())
            audit_all([r for res in STATE["results"].values() for r in res.records], profiles=STORE.profiles)
            return redirect(url_for("co_insurance", wp=wp, period=period, msg="사업장 정보를 저장하고 다시 계산했어요."))
        if request.form.get("do") == "clear":
            if saved:
                os.remove(saved)
            return redirect(url_for("co_insurance", wp=wp, period=period, msg="고지내역을 지웠어요."))
        f = request.files.get("notice")
        if not f or not f.filename:
            return redirect(url_for("co_insurance", wp=wp, period=period, msg="고지내역 파일을 골라 주세요."))
        ext = os.path.splitext(f.filename)[1].lower()
        if ext not in (".csv", ".xlsx", ".xlsm"):
            return redirect(url_for("co_insurance", wp=wp, period=period, msg="CSV 또는 엑셀(xlsx) 파일만 받아요."))
        base = NT.store_path(OUT, wp, period)
        os.makedirs(os.path.dirname(base), exist_ok=True)
        for old in (base + ".csv", base + ".xlsx"):
            if os.path.exists(old):
                os.remove(old)
        f.save(base + (".csv" if ext == ".csv" else ".xlsx"))
        return redirect(url_for("co_insurance", wp=wp, period=period, msg=f"'{f.filename}'을(를) 대조했어요."))
    lines, nnotes, nrows, saved, rows = _notice_lines(wp, period, recs)
    cols = ("국민연금", "건강보험", "장기요양보험", "고용보험", "지방소득세")
    table = []
    for r in sorted(rows, key=lambda x: x.employee.name):
        cell = {}
        for c in cols:
            a = next((x for x in r.audits if x.layer == "공제검산" and x.name == c), None)
            v = next((i.amount.value for i in r.items if i.name_std == c and i.amount.value is not None), None)
            cell[c] = (v, a)
        flags = [a for a in r.audits if (a.layer in ("유형신호", "법정하한") or a.name == "두루누리") and a.state in (A_CHECK, A_INFO)]
        pair = next((a for a in r.audits if a.name == "연금·건보 보수월액"), None)
        table.append({"r": r, "cell": cell, "flags": flags, "pair": pair})
    seen, cal = set(), []
    for r in rows:
        for a in r.audits:
            if a.layer in ("달력", "사업장") and (a.name, a.detail) not in seen:
                seen.add((a.name, a.detail))
                cal.append(a)
    y, m = (int(period[:4]), int(period[5:7])) if period[:4].isdigit() else (None, None)
    nxt = (f"{y + (m == 12)}-{(m % 12) + 1:02d}" if y else None)
    from collections import Counter
    stat = Counter(l.state for l in lines)
    return _co_render("co_insurance.html", wp, period, table=table, cols=cols, lines=lines, stat=stat, nnotes=nnotes,
                      prof=STORE.profiles.get(wp, {}),
                      nrows=nrows, saved=os.path.basename(saved) if saved else None, cal=cal, nxt=nxt, msg=msg)


def _delivery_rows(wp, period, recs):
    locked_keys = set(_locked_files(_co_files(wp, period)))
    pending = (wp, period) in STATE.get("file_scope", {})
    sent = _co_sent(wp, period)
    done = delivery.completed(sent)
    rows = []
    for k, r in recs:
        if r.status == Status.EXCLUDED:
            continue
        previous = done.get(delivery.version(r))
        rows.append({"r": r, "locked": k in locked_keys, "sent": previous,
                     "can": not pending and not send_history().problem and r.status == Status.CONFIRMED
                            and k not in locked_keys and not previous and not _repeated(r)})
    rows.sort(key=lambda x: (not x["can"], x["r"].section or "", x["r"].employee.name))
    return rows, locked_keys, sent


@app.route("/c/<company:wp>/<period>/send")
def co_send(wp, period):
    recs = _co_or_404(wp, period)
    if not isinstance(recs, list):
        return recs
    rows, locked_keys, sent = _delivery_rows(wp, period, recs)
    return _co_render("co_send.html", wp, period, rows=rows, s=_summary(recs), locked=bool(locked_keys),
                      channels=CHANNELS, sent=list(reversed(sent)), msg=request.args.get("msg"))


@app.get("/c/<company:wp>/<period>/roster.xlsx")
def roster_template(wp, period):
    recs = _co_or_404(wp, period)
    if not isinstance(recs, list):
        return recs
    rows, _, _ = _delivery_rows(wp, period, recs)
    example = app.config.get("PT_MODE") and request.args.get("example") == "1"
    name = "demo-roster.xlsx" if example else "roster.xlsx"
    return Response(desk_roster.template(wp, period, rows, example),
                    mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@app.route("/c/<company:wp>/<period>/roster", methods=["GET", "POST"])
def co_roster(wp, period):
    recs = _co_or_404(wp, period)
    if not isinstance(recs, list):
        return recs
    rows, _, _ = _delivery_rows(wp, period, recs)
    key = (wp, period)
    roster, err, view, code = [], "", None, 200
    if request.method == "POST":
        # 1회 대조를 시작하기만 해도 이전 명부의 연락처로 모의 발송할 수 없게 한다.
        STATE.get("desk_rosters", {}).pop(key, None)
        if len(request.files.getlist("roster")) != 1:
            err = "한 회사의 직원 명부 한 개를 올려 주세요."
        else:
            roster, err = desk_roster.import_rows(request.files["roster"], wp, period)
        if not err:
            view = desk_roster.preview(STATE, key, rows, roster)
    elif request.args.get("stale"):
        err = "명부 대조가 만료됐거나 급여 내역이 달라져 보내지 않았어요. 현재 명부를 다시 올려 주세요."
        code = 409
    resp = _co_render("co_roster.html", wp, period, rows=rows, s=_summary(recs), err=err,
                      n=len(roster), view=view, channels=[c for c in CHANNELS if c != "이메일"])
    resp.headers["Cache-Control"] = "no-store"
    return resp, code


@app.post("/c/<company:wp>/<period>/roster/send")
def roster_send(wp, period):
    recs = _co_or_404(wp, period)
    if not isinstance(recs, list):
        return recs
    rows, _, _ = _delivery_rows(wp, period, recs)
    f = request.form
    ids = f.getlist("rid")
    channel = f.get("channel")
    if (channel not in CHANNELS or channel == "이메일" or len(f.getlist("channel")) != 1
            or len(ids) != len(set(ids)) or len(f.getlist("preview")) != 1
            or any(k.startswith("contact_") for k in f)):
        abort(400)
    recipients = desk_roster.consume(STATE, (wp, period), rows, f["preview"], ids)
    if not recipients:
        return redirect(url_for("co_roster", wp=wp, period=period, stale=1))
    return _deliver(ids, channel, recipients, (wp, period))


@app.route("/c/<company:wp>/<period>/settings")
def co_settings(wp, period):
    recs = _co_or_404(wp, period)
    if not isinstance(recs, list):
        return recs
    keys = _co_files(wp, period)
    rules = [x for x in STORE.rules if x["params"].get("workplace") == wp]
    inq = [(k, STATE["results"][k], RV.office_inquiry(STATE["results"][k])) for k in keys]
    log = [x for x in reversed(STORE.read_log()) if x.get("workplace") == wp][:8]
    # 이 회사 급여대장들에서 읽은 작성처 — 등록 안 된 사무소는 '등록하기' 제안
    origins, seen = [], set()
    for k in keys:
        o = STATE["results"][k].origin
        if o and o.get("name"):
            m = OF.match(STORE, wp, o)
            if not m and OF.norm(o["name"]) not in seen:
                seen.add(OF.norm(o["name"]))
                origins.append({"file": STATE["results"][k].file, **o, "roles": OF.DEFAULT_ROLES.get(o["kind"], [])})
    return _co_render("co_settings.html", wp, period, cfg=STORE.settings(wp), rules=rules, labels=RV.RULE_LABELS,
                      inq=inq, log=log, logo=_logo_url(wp), offices=OF.offices(STORE, wp), suggest=origins,
                      roles=OF.ROLES, kinds=OF.KINDS, default_roles=OF.DEFAULT_ROLES)


@app.post("/c/<company:wp>/<period>/offices")
def co_offices(wp, period):
    """회사별 세무·노무 사무소 등록·역할 변경·삭제."""
    _ensure()
    f, by = request.form, reviewer()
    op = f.get("op")
    if op == "add":
        name = (f.get("name") or "").strip()
        if name:
            OF.add_office(STORE, wp, name, f.get("kind", "기타"), f.getlist("roles"), f.get("contact", ""), by,
                          f.get("source") or "직접 입력")
    elif op == "update":
        OF.update_office(STORE, wp, f.get("oid"), f.getlist("roles"), f.get("contact"), by)
    elif op == "remove":
        OF.remove_office(STORE, wp, f.get("oid"), by)
    return redirect(url_for("co_settings", wp=wp, period=period) + "#office")


def _breakdown(records):
    from collections import Counter
    c = Counter(r.confirmed_by for r in records if r.status == Status.CONFIRMED)
    return {"자동": c.get("자동", 0), "위임 규칙": c.get("위임 규칙", 0), "담당자 확인": c.get("담당자 확인", 0)}


def _owners(records):
    from collections import Counter
    c = Counter(RV.OWNER_OFFICE if RV.classify(q).code in r.escalated else RV.classify(q).owner
                for r in records if r.status == Status.REVIEW for q in r.questions)
    return {"담당자": c.get(RV.OWNER_STAFF, 0), "사무소": c.get(RV.OWNER_OFFICE, 0)}


@app.post("/reviewer")
def set_reviewer():
    resp = redirect(request.form.get("next") or url_for("home_root"))
    resp.set_cookie("reviewer", (request.form.get("name") or "담당자").strip()[:20], max_age=60 * 60 * 24 * 30)
    return resp


@app.route("/admin")
def dashboard():
    _ensure()
    rows = []
    ledgers = RV.same_ledger(STATE["results"])
    for k, res in STATE["results"].items():
        s = summarize(res)
        s["key"], s["source"] = k, k.split(":", 1)[0]
        s["office"] = RV.office_inquiry(res)["n"]
        s["asked"] = bool(STORE.inquiries_for(res.file))
        s["ledger"] = ledgers.get(k)
        # docs/20: 세무사무소가 거래처를 한눈에 — 4대보험 공제 검산 결과
        from collections import Counter as _C
        s["ins"] = _C(a.state for r in res.records for a in r.audits if a.layer in ("공제검산", "유형신호", "법정하한"))
        rows.append(s)
    tot = {x: sum(r[x] for r in rows) for x in ("n", "확정", "보류", "제외")}
    allrecs = [r for res in STATE["results"].values() for r in res.records]
    log = read_log()
    pending = STATE.get("file_scope", {})
    clients, counts = worklist.clients(STATE["results"], set(_locked_files(STATE["results"])), log,
                                       STATE.get("repeated", ()), history_issue=bool(send_history().problem),
                                       pending=pending)
    counts["queue"] = len(worklist.review_queue(allrecs, pending))
    counts["office_queue"] = len(worklist.review_queue(allrecs, pending, office=True))
    return render_template("dashboard.html", rows=rows, tot=tot, processed_at=STATE["processed_at"],
                           clients=clients, counts=counts, unread=_unread(),
                           nsent=len(delivery.completed(log)), how=_breakdown(allrecs), owners=_owners(allrecs))


@app.post("/reload")
def reload():
    load_all()
    return redirect(url_for("dashboard"))


@app.post("/reset")
def reset():
    """시연용: 올린 파일·발송 이력·저장 결과를 지우고 빈 상태로."""
    send_history().check()
    shutil.rmtree(UPLOADS, ignore_errors=True)
    if not os.path.exists(UPLOADS):
        shutil.rmtree(os.path.join(OUT, "ai", "files"), ignore_errors=True)
    shutil.rmtree(os.path.join(OUT, "결과"), ignore_errors=True)
    shutil.rmtree(REVIEW_DIR, ignore_errors=True)
    if os.path.exists(SEND_LOG):
        os.remove(SEND_LOG)
    global STORE
    STORE = RV.Store(REVIEW_DIR)
    load_all()
    resp = redirect(url_for("home_root", pick=1))
    resp.delete_cookie("co_wp")
    resp.delete_cookie("co_period")
    return resp


@app.post("/demo")
def demo():
    """데모카페 시연 파일 한 개를 같은 처리 경로로 읽는다. 기존 동명 파일은 보존한다."""
    month = request.form.get("month")
    if month not in ("07", "08"):
        abort(400)
    if _mobile.real():
        abort(404)
    # PC에서 여는 단일 연습 파일과 급여 비서의 시연 메일함은 서로 다른 월을 쓸 수 있다.
    from pathlib import Path
    path = next((str(p) for p in (Path(ROOT) / "data/demo").glob(f"*_2026-{month}_*.csv")), None)
    if not path:
        return redirect(url_for("home_root", pick=1, msg="시연 파일이 없어요. 급여대장을 직접 올려 주세요."))
    name = os.path.basename(path)
    target = os.path.join(UPLOADS, name)
    os.makedirs(UPLOADS, exist_ok=True)
    if not os.path.exists(target):
        shutil.copyfile(path, target)
    elif RV.file_sha(path) != RV.file_sha(target):
        return redirect(url_for("home_root", pick=1, msg="같은 이름의 다른 파일이 있어요. 자료함에서 먼저 확인해 주세요."))
    load_all()
    records = STATE["results"][_key("upload", name)].records
    if not records:
        return redirect(url_for("home_root", pick=1))
    r = records[0]
    return redirect(url_for("co_home", wp=r.workplace, period=_pkey(r)))


@app.post("/upload")
def upload():
    """회사별 자료함으로 연결하고, 일부만 읽은 경우 다시 확인할 파일을 알려 준다."""
    files = [f for f in request.files.getlist("file") if f and f.filename]
    if not files:
        return redirect(url_for("dashboard"))
    names, bad, conflict = [], [], []
    os.makedirs(UPLOADS, exist_ok=True)
    # 같은 이름의 다른 파일은 묵시적으로 교체하지 않는다. 같은 내용의 재업로드는 한 건이다.
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        for f in files:
            name = _safe_name(f.filename)
            if not name.lower().endswith(SUPPORTED):
                bad.append(name or "파일명 확인 필요")
                continue
            target = os.path.join(UPLOADS, name)
            staged = os.path.join(tmp, name)
            f.save(staged)
            if os.path.isfile(target):
                # Windows에서는 이름의 대소문자만 달라도 같은 파일이다.
                name = next((old for old in os.listdir(UPLOADS)
                             if os.path.normcase(old) == os.path.normcase(name)), name)
                if RV.file_sha(target) != RV.file_sha(staged):
                    conflict.append(name)
                    continue
            else:
                os.replace(staged, target)
            if name not in names:
                names.append(name)
    if not names and not conflict:
        return render_template("message.html", title="지원하지 않는 형식",
                               body="엑셀, CSV, PDF, 한글(HWP·HWPX), 워드(DOCX), 이미지를 선택해 주세요. "
                                    "옛 워드(.doc)나 Google 문서는 DOCX 또는 PDF로 저장해 주세요. "
                                    "엑셀에서 만든 임시 파일은 건너뛰어요."), 400
    load_all()
    read = [STATE["results"][_key("upload", n)] for n in names if _key("upload", n) in STATE["results"]]
    wps = {(r.workplace, _pkey(r)) for res in read for r in res.records}
    success = sum(bool(res.records) for res in read)
    issues = []
    if conflict:
        issues.append(f"같은 이름의 다른 파일 {len(conflict)}개는 기존 파일을 유지했어요. 자료함에서 새 버전으로 교체하세요. "
                      + ", ".join(conflict[:3]))
    if bad:
        issues.append(f"지원하지 않는 파일 {len(bad)}개는 건너뛰었어요.")
    if len(names) > success:
        issues.append(f"{len(names) - success}개 파일에서 직원을 찾지 못했어요.")
    partial = [res.file for res in read if res.records and res.errors]
    if partial:
        issues.append("일부 시트를 읽지 못했어요. 발송 전에 파일별 인원과 원본을 대조해 주세요. " + ", ".join(partial[:3]))
    if request.form.get("next") == "admin":
        return redirect(url_for("dashboard", uploaded=len(names), warning=" ".join(issues) or None))
    if issues:
        msg = (f"{success}개 파일을 읽었어요. " if success else "") + " ".join(issues)
        return redirect(url_for("home_root", pick=1, msg=msg, warning=1))
    if len({w for w, _ in wps}) == 1:
        wp = next(iter(wps))[0]
        period = max(p for w, p in wps)
        return redirect(url_for("co_files", wp=wp, period=period, msg=f"{success}개 파일을 읽었어요"))
    return redirect(url_for("home_root", pick=1, msg=f"{success}개 파일을 읽었어요. 회사를 골라 주세요."))


def _scope_for_file(key):
    if key.startswith("upload:"):
        name = key.split(":", 1)[1]
        return next((case for case in STATE.get("file_scope", {}).values()
                     if name in case["entry"]["hashes"]), None)


@app.route("/file/<path:key>")
def file_view(key):
    _ensure()
    res = STATE["results"].get(key) or abort(404)
    period = request.args.get("period", "")
    status = request.args.get("status", "")
    recs = [r for r in res.records if (not period or r.period == period) and (not status or r.status.value == status)]
    periods = sorted({r.period for r in res.records if r.period})
    return render_template("file.html", key=key, res=res, recs=recs, periods=periods, period=period,
                           status=status, s=summarize(res), channels=CHANNELS, how=_breakdown(res.records),
                           inquiry=RV.office_inquiry(res), classify=RV.classify, msg=request.args.get("msg"),
                           stale_n=sum(len(r.stale) for r in res.records), done=delivery.completed(read_log()),
                           locked=bool(_locked_files([key])), pending_choice=_scope_for_file(key),
                           ledger=RV.same_ledger(STATE["results"]).get(key),
                           ledger_of=next((k for k, v in RV.same_ledger(STATE["results"]).items() if v["other_key"] == key), None))


def _safe_name(fn):
    base = os.path.basename(fn.replace("\\", "/")).strip()
    base = re.sub(r'[\x00-\x1f<>:"|?*]', "_", base).rstrip(". ")
    stem, ext = os.path.splitext(base)
    if not stem.strip(" .") or stem.startswith("~$"):
        return ""
    if re.fullmatch(r"(?i:con|prn|aux|nul|com\d|lpt\d)", stem.split(".")[0]):
        stem = "_" + stem
    if len(stem.encode("utf-8")) > 160 or len(stem) > 95:
        import hashlib
        stem = (stem.encode("utf-8")[:144].decode("utf-8", "ignore")[:80] + "_"
                + hashlib.sha256(stem.encode("utf-8")).hexdigest()[:10])
    base = stem + ext
    return secure_filename(base) if base.isascii() else base


def _counts(res):
    from collections import Counter
    c = Counter(r.status.value for r in res.records)
    return {"n": len(res.records), "확정": c.get("확정", 0), "보류": c.get("보류", 0), "제외": c.get("제외", 0)}


def _drop(key):
    """목록에서 파일을 뺀다. 올린 파일은 지우고, 미리 불러온 시험 파일은 원본을 두고 목록에서만 뺀다."""
    if key.startswith("upload:"):
        p = os.path.join(UPLOADS, key.split(":", 1)[1])
        if os.path.exists(p):
            ai_settings.remove_upload(_web, p)
    else:
        STORE.hide_file(key)


@app.post("/file/<path:key>/remove")
def file_remove(key):
    _ensure()
    if choice := _scope_for_file(key):
        return redirect(url_for("mobile.resolve_scope", wp=choice["wp"], period=choice["period"], source="pc"))
    res = STATE["results"].get(key) or abort(404)
    STORE.log({"event": "파일 빼기", "by": reviewer(), "file": res.file, "sha": res.records[0].file_sha if res.records else "",
               "counts": _counts(res), "reason": (request.form.get("reason") or "").strip()})
    _drop(key)
    load_all()
    return redirect(request.form.get("next") or url_for("dashboard"))


@app.post("/file/<path:key>/replace")
def file_replace(key):
    """고친 급여대장을 받았을 때: 새 파일을 올리고 이전 버전을 뺀다. 이전 버전에 했던 조치는 새 파일에 적용하지 않는다."""
    _ensure()
    if choice := _scope_for_file(key):
        return redirect(url_for("mobile.resolve_scope", wp=choice["wp"], period=choice["period"], source="pc"))
    old = STATE["results"].get(key) or abort(404)
    up = request.files.get("file")
    if not up or not up.filename:
        return redirect(url_for("file_view", key=key))
    name = _safe_name(up.filename)
    if not name.lower().endswith(SUPPORTED):
        return render_template("message.html", title="지원하지 않는 형식",
                               body="엑셀, CSV, PDF, 한글, 워드, 이미지 파일을 선택해 주세요."), 400
    before = _counts(old)
    old_sha = old.sha
    new_key = _key("upload", name)
    os.makedirs(UPLOADS, exist_ok=True)
    target = os.path.join(UPLOADS, name)

    def keep(message):
        return redirect(url_for("file_view", key=key, msg=message + " 기존 파일은 그대로 두었어요.", warning=1))

    if new_key != key and os.path.exists(target):
        return keep("교체할 파일 이름이 이미 자료함에 있어요. 파일명을 바꿔 주세요.")
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        staged = os.path.join(tmp, name)
        up.save(staged)
        try:
            new = ai_settings.read_file(_web, staged)
        except Exception:
            return keep("수정본을 읽지 못했어요. 파일과 형식을 확인해 주세요.")
        if not new.records or new.errors:
            return keep("수정본에서 직원 표 전체를 읽지 못했어요. 원본 파일을 확인해 주세요.")
        old_pairs = {(r.workplace, r.period) for r in old.records if r.period and r.workplace_source}
        new_pairs = {(r.workplace, r.period) for r in new.records if r.period and r.workplace_source}
        if old_pairs and old_pairs != new_pairs:
            return keep("사업장 또는 귀속월이 달라요. 다른 달 자료는 새 파일로 올려 주세요.")
        # 새 파일을 읽고 확인하기 전까지 이전 파일을 삭제하지 않는다.
        original = STATE["paths"][key]
        backup = os.path.join(tmp, "original.bak")
        if key.startswith("upload:"):
            os.replace(original, backup)
        else:
            STORE.hide_file(key)
        try:
            os.replace(staged, target)
            load_all(prepared={new_key: new})
        except Exception:
            if os.path.exists(target):
                os.replace(target, staged)
            if os.path.exists(backup):
                os.replace(backup, original)
            else:
                STORE.unhide_file(key)
            return keep("수정본을 반영하지 못했어요. 다시 시도해 주세요.")
    after = _counts(new) if new else {}
    STORE.log({"event": "파일 교체", "by": reviewer(), "file": name, "old_file": old.file, "old_sha": old_sha,
               "sha": new.records[0].file_sha if new and new.records else "", "before": before, "after": after,
               "reason": (request.form.get("reason") or "").strip()})
    msg = (f"새 버전으로 교체했어요 ('{old.file}' → '{name}'). 처음부터 다시 읽었고, 이전 버전에 했던 조치는 적용하지 않았어요. "
           f"확정 {before['확정']} → {after.get('확정', 0)} · 보류 {before['보류']} → {after.get('보류', 0)}")
    nxt = request.form.get("next")
    if nxt:
        return redirect(nxt + ("&" if "?" in nxt else "?") + "msg=" + __import__("urllib.parse").parse.quote(msg))
    return redirect(url_for("file_view", key=new_key, msg=msg))


@app.post("/file/<path:key>/use-original")
def file_use_original(key):
    """후보가 하나이며 담당자가 지금 버전을 확인했을 때만 PDF를 별도 보관한다."""
    _ensure()
    if choice := _scope_for_file(key):
        return redirect(url_for("mobile.resolve_scope", wp=choice["wp"], period=choice["period"], source="pc"))
    pdf = STATE["results"].get(key) or abort(404)
    led = RV.same_ledger(STATE["results"]).get(key)
    if not led or request.form.get("revision") != led["revision"]:
        return render_template("message.html", title="자료가 변경됐어요",
                               body="파일이나 확인 상태가 바뀌어 정리를 중단했어요. 현재 자료함에서 두 파일을 다시 대조해 주세요."), 409
    if led["unverified"] and request.form.get("identity") != "checked":
        return render_template("message.html", title="직원 식별 정보 확인이 필요해요",
                               body="원본에서 생년월일 또는 사번을 확인한 뒤 같은 장부일 때만 정리해 주세요."), 400
    other = STATE["results"][led["other_key"]]
    for k, source in ((key, pdf), (led["other_key"], other)):
        path = STATE["paths"][k]
        if not os.path.isfile(path) or RV.file_sha(path) != source.sha:
            return render_template("message.html", title="원본이 변경됐어요",
                                   body="거래처 현황의 ‘전체 다시 처리’로 현재 자료를 불러와 주세요."), 409
    before = _counts(pdf)
    if key.startswith("upload:"):
        archive = os.path.join(REVIEW_DIR, "paired")
        os.makedirs(archive, exist_ok=True)
        archived = os.path.join(tempfile.mkdtemp(dir=archive), os.path.basename(pdf.file))
        os.replace(STATE["paths"][key], archived)
    else:
        STORE.hide_file(key)
    try:
        load_all()
    except Exception:
        if key.startswith("upload:"):
            os.replace(archived, os.path.join(UPLOADS, os.path.basename(pdf.file)))
        else:
            STORE.unhide_file(key)
        raise
    STORE.log({"event": "파일 교체", "by": reviewer(), "file": other.file, "old_file": pdf.file,
               "old_sha": pdf.records[0].file_sha if pdf.records else "", "sha": other.records[0].file_sha if other.records else "",
               "before": before, "after": _counts(other),
               "reason": f"장부 정리 · 직원 {led['n']}명 금액 일치, 식별 정보 직접 대조 {led['unverified']}명 · PDF 별도 보관"})
    after = _counts(STATE["results"][led["other_key"]])
    msg = (f"PDF('{pdf.file}')는 별도로 보관하고 '{other.file}'을 기준으로 씁니다. "
           f"확정 {after['확정']}건 · 보류 {after['보류']}건")
    wp, period = request.form.get("wp"), request.form.get("period")
    if wp and period and _co_records(wp, period):
        return redirect(url_for("co_files", wp=wp, period=period, msg=msg))
    return redirect(url_for("file_view", key=led["other_key"], msg=msg))


@app.route("/statement/<rid>")
def statement(rid):
    _ensure()
    key, rec = STATE["index"].get(rid) or abort(404)
    review = request.args.get("view") == "review"
    calc_rows = [i for i in rec.pay_items() if i.calc_basis]
    sent = [x for x in read_log() if x.get("version") == delivery.version(rec)]
    return render_template("statement.html", rec=rec, key=key, review=review, calc_rows=calc_rows,
                           legal=legal_checklist(rec), pays=[i for i in rec.pay_items() if i.amount.value],
                           deds=[i for i in rec.deduction_items() if i.amount.value],
                           channels=CHANNELS, sent=sent, Status=Status, cfg=STORE.settings(rec.workplace),
                           logo=_logo_url(rec.workplace), done=bool(delivery.completed(sent)), locked=bool(_locked_files([key])))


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
        if not write_statement_pdf(rec, p, *_settings_for(rec.workplace)):
            return redirect(url_for("statement", rid=rid, print_help=1))
        with open(p, "rb") as f:
            data = f.read()
    from urllib.parse import quote
    name = f"임금명세서_{rec.workplace}_{rec.period}_{rec.employee.name}.pdf"
    return Response(data, mimetype="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@app.post("/send")
def send():
    _ensure()
    ids = list(dict.fromkeys(request.form.getlist("rid")))
    channel = request.form.get("channel", CHANNELS[0])
    if not ids or channel not in CHANNELS:
        return render_template("message.html", title="발송 대상과 채널을 확인해 주세요",
                               body="명세서와 발송 채널을 고른 다음 다시 시도해 주세요."), 400
    return _deliver(ids, channel)


def _deliver(ids, channel, roster=None, company=None):
    now = dt.datetime.now().isoformat(timespec="seconds")
    locked = set(_locked_files(list(STATE["results"])))
    done = delivery.completed(read_log())
    addresses = {rid: request.form.get("contact_" + rid, "") for rid in ids}
    duplicates = delivery.duplicate_targets(addresses, channel)
    sent_n = 0
    reasons = []
    with send_history().batch() as entries:
        for rid in ids:
            hit = STATE["index"].get(rid)
            if not hit:
                reasons.append("원본 변경 또는 삭제")
                continue
            key, rec = hit
            v = delivery.version(rec)
            contact = roster[rid] if roster is not None else delivery.target(rec, channel, addresses[rid])
            reason = ""
            if roster is None and request.form.get("version_" + rid) != v:
                reason = "화면을 연 뒤 명세서 변경"
            elif (rec.workplace, rec.period) in STATE.get("file_scope", {}):
                reason = "같은 달 파일의 직원 범위 확인 필요"
            elif _repeated(rec):
                reason = "같은 급여 내역 중복 확인 필요"
            elif key in locked:
                reason = "세무사 확정본 확인 전"
            elif rec.status != Status.CONFIRMED:
                reason = f"{rec.status.value} 건은 발송 불가"
            elif v in done:
                reason = "이미 발송한 명세서"
            elif rid in duplicates:
                reason = "같은 받는 곳이 여러 명에게 입력됨"
            elif not contact or len(request.form.getlist("contact_" + rid)) > 1:
                reason = "받는 곳 형식 확인"
            if reason:
                reasons.append(reason)
            else:
                sent_n += 1
                done[v] = True
            entries.append({
                "at": now, "record_id": rid, "file": rec.file, "workplace": rec.workplace,
                "period": rec.period, "name": rec.employee.name, "birth": rec.employee.birth,
                "channel": channel, "net": format(rec.net.value, "f") if rec.net and rec.net.value is not None else None,
                "result": f"차단: {reason}" if reason else "모의 발송 완료 (실제 전송 없음)",
                "version": v, "sha": rec.file_sha, "contact": contact or "형식 확인",
                "by": reviewer(), "confirmed_by": rec.confirmed_by,
            })
    msg = f"모의 발송 {sent_n}건 완료"
    if reasons:
        msg += f" · {len(reasons)}건 차단 (" + ", ".join(dict.fromkeys(reasons)) + ")"
    wp, period = company or (request.form.get("wp"), request.form.get("period"))
    if wp and period:
        return redirect(url_for("co_send", wp=wp, period=period,
                                msg=msg, blocked=len(reasons)))
    return redirect(url_for("sent", msg=msg, blocked=len(reasons)))


@app.post("/save")
def save():
    """파일·회사·월을 먼저 제한한 뒤 이 저장본에서 만든 결과만 내려받게 한다."""
    _ensure()
    key = request.form.get("key")
    if key and key not in STATE["results"]:
        abort(404)
    targets = [STATE["results"][key]] if key else list(STATE["results"].values())
    wp, period = request.form.get("wp"), request.form.get("period")
    if "wp" in request.form or "period" in request.form:
        if not wp or not period:
            abort(404)
        from dataclasses import replace
        targets = [replace(res, records=[r for r in res.records if r.workplace == wp and _pkey(r) == period])
                   for res in targets]
        if not any(t.records for t in targets):
            abort(404)
    if not any(t.records for t in targets):
        return render_template("message.html", title="저장할 급여 내역이 없어요",
                               body="파일별 인식 결과에서 직원 명단과 귀속월을 확인해 주세요."), 422
    try:
        batch = save_batch(targets, OUT, _settings_for)
    except (OSError, ValueError, RuntimeError):
        app.logger.exception("급여 결과 보관 실패")
        return render_template("message.html", title="결과를 저장하지 못했어요",
                               body="기존 저장본은 유지돼요. 저장 공간과 폴더 권한을 확인하고 다시 시도해 주세요."), 503
    return redirect(url_for("saved", batch=batch), code=303)


def _saved_batch(batch):
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{24}", batch):
        abort(404)
    folder = os.path.join(os.path.abspath(OUT), "결과", batch)
    try:
        with open(os.path.join(folder, "저장내역.json"), encoding="utf-8") as f:
            s = json.load(f)
        if (not isinstance(s, dict) or not isinstance(s.get("folders"), list) or
                os.path.getsize(os.path.join(folder, "결과.zip")) != s.get("size")):
            abort(404)
    except (OSError, ValueError):
        abort(404)
    return folder, s


@app.get("/saved/<batch>")
def saved(batch):
    folder, s = _saved_batch(batch)
    return Response(render_template("saved.html", s=s, batch=batch, path=folder),
                    headers={"Cache-Control": "private, no-store"})


@app.get("/saved/<batch>/download")
def saved_zip(batch):
    from flask import send_from_directory
    folder, _ = _saved_batch(batch)
    response = send_from_directory(folder, "결과.zip", as_attachment=True,
                                   download_name=f"자버_급여_{batch[:15]}.zip", mimetype="application/zip")
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.route("/sent")
def sent():
    _ensure()
    current = {delivery.version(r): rid for rid, (_, r) in STATE["index"].items()}
    log = list(reversed(read_log()))
    if request.args.get("wp"):
        log = [x for x in log if x["workplace"] == request.args["wp"] and
               (not request.args.get("period") or x.get("period") == request.args["period"])]
    blocked = sum(x["result"].startswith("차단") for x in log)
    return render_template("sent.html", log=log, current=current, msg=request.args.get("msg"), blocked=blocked)


@app.route("/export/<path:key>.json")
def export(key):
    _ensure()
    res = STATE["results"].get(key) or abort(404)
    body = json.dumps({"summary": summarize(res), "records": [record_to_dict(r) for r in res.records]},
                      ensure_ascii=False, indent=2, default=str)
    return Response(body, mimetype="application/json; charset=utf-8")


# ───────────────────────── ver1: 검토·수정

def _settings_for(workplace):
    cfg = STORE.settings(workplace)
    logo = os.path.join(STORE.logo_dir, cfg["logo"]) if cfg.get("logo") else None
    return cfg, (logo if logo and os.path.exists(logo) else None)


def _logo_url(workplace):
    cfg = STORE.settings(workplace)
    if cfg.get("logo") and os.path.exists(os.path.join(STORE.logo_dir, cfg["logo"])):
        return url_for("logo", name=cfg["logo"])
    return None


@app.route("/logo/<path:name>")
def logo(name):
    from flask import send_from_directory
    return send_from_directory(STORE.logo_dir, name)


def _memo_cands(rec):
    if not rec.memo or rec.gross is None or rec.gross.value is None:
        return []
    from jober_payroll.headers import lookup
    diff = rec.gross.value - sum((i.amount.value for i in rec.pay_items() if i.amount.value is not None), Decimal(0))
    return [{"word": w, "value": v, "std": (lookup(w) or (None, w))[1]} for w, v in memo_candidates(rec.memo, diff)]


def _review_revision(rec):
    snapshot = [rec.file_sha, delivery.version(rec), rec.status.value, rec.questions, rec.delegated,
                [a["id"] for a in rec.actions], rec.escalated]
    return hashlib.sha256(json.dumps(snapshot, ensure_ascii=False).encode()).hexdigest()


def _stale_review(rid):
    return redirect(url_for("review_view", rid=rid, k="err",
                            msg="다른 화면에서 내용이 바뀌어 반영하지 않았어요. 최신 금액과 확인할 내용을 다시 봐 주세요."))


@app.route("/review/<rid>")
def review_view(rid):
    _ensure()
    if "comparison" in request.args:
        hit = STATE["index"].get(rid)
        if not hit or request.args["comparison"] != _review_revision(hit[1]):
            return render_template("message.html", title="대조했던 급여가 바뀌었어요",
                                   body="현재 회사와 귀속월을 선택한 뒤 지난달과 다시 비교해 주세요.",
                                   resume_url=url_for("home_root", pick=1)), 409
    key, rec = STATE["index"].get(rid) or abort(404)
    res = STATE["results"][key]
    _notice_lines(rec.workplace, _pkey(rec), _co_records(rec.workplace, _pkey(rec)))   # docs/20: 저장된 고지내역 대조를 붙여 둠
    win = RV.original_window(STATE["paths"][key], rec, res.tables, scan_previews=True)
    qs = [(q, RV.classify(q)) for q in rec.questions]
    mode = _queue_mode()
    if mode == "office":
        qs.sort(key=lambda x: not worklist.needs_office(rec, x[0]))
    remaining = _review_rows(mode, rec)
    number = next((n for n, r in enumerate(remaining, 1) if r.record_id == rid), None)
    items = [gap.item for gap in rec.amount_gaps if gap.item] + rec.items
    amounts = [(f"{i.kind.value}:{i.name_raw}", i.kind.value, i.name_raw, i.name_std, i.amount) for i in items] + \
        [(t, "합계", lab, lab, a) for t, lab, a in (("gross", "지급총액", rec.gross),
                                                 ("deduction_total", "공제총액", rec.deduction_total),
                                                 ("net", "실지급액", rec.net))]
    return render_template("review.html", rec=rec, key=key, res=res, win=win, qs=qs, amounts=amounts,
                           source_span=RV.source_span(rec), individual_ack=RV.INDIVIDUAL_ACK,
                           remaining=len(remaining), position=number, more=len(remaining) > int(bool(number)),
                           balance=worklist.check_amounts(rec),
                           legal=legal_checklist(rec), Status=Status, cands=_memo_cands(rec),
                           std_cands=candidates_for(rec), revision=_review_revision(rec),
                           can_remember=not rec.identity_conflicts and bool(valid_birth(rec.employee.birth, rec.period) or rec.employee.emp_no),
                           calc_items=[i for i in rec.pay_items() if i.amount.value],
                           msg=request.args.get("msg"), msgkind=request.args.get("k", ""),
                           linked=RV.linked_candidates(rec), ledger=RV.same_ledger(STATE["results"]).get(key),
                           individual_title=RV.individual_title(rec),
                           missing_date_n=sum(1 for r in res.records if not r.pay_date), file_n=len(res.records)), {
                               "Cache-Control": "private, no-store"}


def _result_msg(before, rec, extra="", head="조치를 반영하고"):
    if before == rec.status:
        tail = "그대로 " + rec.status.value + (f" — 남은 확인 {len(rec.questions)}건" if rec.questions else "")
    else:
        tail = f"{before.value} → {rec.status.value}"
    return f"{head} 처음부터 다시 검산했어요: {tail}{extra}"


@app.post("/review/<rid>/act")
def review_act(rid):
    _ensure()
    _, rec = STATE["index"].get(rid) or abort(404)
    f = request.form
    if "revision" in f and f["revision"] != _review_revision(rec):
        return _stale_review(rid)
    op, reason, by = f.get("op", ""), (f.get("reason") or "").strip(), reviewer()
    before = rec.status
    scope_file = f.get("scope") == "file"
    sha = rec.file_sha
    target = {"file": rec.file, "sha": sha} if scope_file else {"rid": rid, "sha": sha}
    one = {"rid": rid, "sha": sha}
    ctx = {"record_id": rid, "file": rec.file, "workplace": rec.workplace, "name": rec.employee.name,
           "period": rec.period, "status_before": before.value}
    extra = ""
    try:
        if scope_file and op == "ack" and RV.individual_title(rec):
            raise ValueError("급여표마다 사업장이나 날짜가 달라요. 직원별로 근거를 확인해 주세요.")
        if scope_file and op in RV.TITLE_ACTIONS and RV.individual_title(rec):
            raise ValueError("급여표마다 제목이 달라요. 현재 직원의 사업장과 날짜만 입력해 주세요.")
        if op == "set_amount":
            if not reason:
                raise ValueError("금액을 고칠 때는 사유(예: 원본 확인, 사무소 회신)를 꼭 적어 주세요.")
            RV.check_target(rec, f.get("target"))
            v = RV.parse_won(f.get("value"))
            STORE.add_action(op, one, {"target": f["target"], "value": str(v)}, by, reason, ctx)
        elif op == "set_workplace":
            v = (f.get("value") or "").strip()
            if not v:
                raise ValueError("사업장명을 입력해 주세요.")
            STORE.add_action(op, target, {"value": v}, by, reason, ctx)
        elif op == "set_pay_date":
            v = (f.get("value") or "").strip()
            if not calendar_date(v):
                raise ValueError("지급일을 달력에 있는 날짜로 입력해 주세요. 예시 2026-08-25")
            if scope_file:
                target = {"file": rec.file, "only_missing": True, "sha": sha}
            STORE.add_action(op, target, {"value": v}, by, reason, ctx)
        elif op == "set_period":
            v = (f.get("value") or "").strip()
            if not calendar_date(v + "-01"):
                raise ValueError("귀속월을 1월부터 12월 사이로 입력해 주세요. 예시 2026-08")
            STORE.add_action(op, target, {"value": v}, by, reason, ctx)
        elif op == "set_birth":
            if "생년월일" in rec.identity_conflicts:
                raise ValueError("원본의 생년월일이 서로 달라요. 작성처에서 수정한 파일로 교체해 주세요.")
            v = (f.get("value") or "").strip()
            if not valid_birth(v, rec.period):
                raise ValueError("생년월일을 확인해 주세요. 달력에 있는 날짜이고 귀속월보다 늦지 않아야 해요.")
            STORE.add_action(op, one, {"value": v}, by, reason, ctx)
        elif op == "set_weekly":
            h = RV.parse_hours(f.get("value"))
            need_rate = "시급" not in rec.attendance or (rec.attendance["시급"].source.cell or "").startswith(("담당자", "위임"))
            rate = RV.parse_won(f.get("rate")) if (f.get("rate") or "").strip() else None
            if need_rate and rate is None:
                raise ValueError("이 급여대장에는 시급이 없어요. 근로계약서의 시급도 함께 넣어 주세요.")
            if rate is not None and rate <= 0:
                raise ValueError("시급을 확인해 주세요.")
            if f.get("rule") == "on":
                e = rec.employee
                birth = e.birth if valid_birth(e.birth, rec.period) else ""
                if not (birth or e.emp_no):
                    raise ValueError("생년월일 또는 사번이 있어야 다음 달에도 적용할 수 있어요. 이번 달만 입력해 주세요.")
                params = {"workplace": rec.workplace, "name": e.name, "birth": birth, "emp_no": e.emp_no or "", "hours": str(h)}
                if rate is not None:
                    params["rate"] = str(rate)
                r = STORE.add_rule("weekly_hours", params, by, reason or "근로계약서 주 소정근로시간", ctx)
                extra = f" · 위임 규칙 {r['id']} 저장 (이 직원의 다른 달에도 적용)"
            else:
                STORE.add_action("set_att", one, {"key": "주근무시간", "value": str(h)}, by, reason, ctx)
                if rate is not None:
                    STORE.add_action("set_att", one, {"key": "시급", "value": str(rate)}, by, reason, ctx)
        elif op == "escalate":
            code = f.get("code")
            if code not in {k.code for k in RV.KINDS}:
                abort(400)
            STORE.add_action("escalate", one, {"code": code}, by, reason or "근로계약서로 확인이 안 돼 사무소에 문의", ctx)
            extra = " · 사무소 확인 요청문에 넣었어요"
        elif op == "set_hours":
            k = f.get("key")
            if k not in ("연장시간", "야간시간", "휴일시간", "근로시간", "근무일수"):
                abort(400)
            h = RV.parse_hours(f.get("value"), days=k == "근무일수")
            STORE.add_action("set_att", one, {"key": k, "value": str(h)}, by, reason, ctx)
        elif op == "set_calc_basis":
            RV.check_target(rec, f.get("item"), pay_only=True)
            text = (f.get("text") or "").strip()
            if len(text) < 4:
                raise ValueError("계산방법을 적어 주세요 (예: 월 기본급 ÷ 30일 × 근무일수).")
            STORE.add_action(op, one, {"item": f["item"], "text": text}, by, reason, ctx)
        elif op == "set_item_std":
            std, key = f.get("std"), f.get("item", "")
            RV.check_target(rec, key, pay_only=True)
            if std not in STD_ITEMS or STD_ITEMS[std].kind != "지급":
                raise ValueError("표준 항목을 하나 골라 주세요.")
            entry = next((e for e in candidates_for(rec).values() if e["item_key"] == key), None)
            if entry is None:  # 사전으로 읽었지만 성격을 바꿀 수 있는 항목 (예: 연차미사용수당 → 고정 연차수당)
                it = next((i for i in rec.items if f"{i.kind.value}:{i.name_raw}" == key), None)
                if it is not None and it.name_std != std and RV.can_rechoose(it.name_std, std):
                    entry = {"raw": it.name_raw}
            if entry is None:
                raise ValueError("이 항목을 찾지 못했어요. 화면을 새로 고쳐 주세요.")
            why = reason or f"후보 선택: '{entry['raw']}' → {std}"
            if f.get("rule") == "on":
                params = {"workplace": rec.workplace, "kind": "지급", "header": hnorm(entry["raw"]),
                          "raw": entry["raw"], "std": std}
                r = STORE.add_rule("column_std", params, by, why, ctx)
                extra = f" · 위임 규칙 {r['id']} 저장 ({rec.workplace}의 '{entry['raw']}' 열은 다음부터 {std}, 합계 검산은 매달 다시 함)"
            else:
                STORE.add_action("set_item_std", one, {"item": key, "std": std}, by, why, ctx)
        elif op == "approve_memo":
            c = next((x for x in _memo_cands(rec) if x["word"] == f.get("word")), None)
            if c is None:
                raise ValueError("메모 후보를 찾지 못했어요. 화면을 새로 고쳐 주세요.")
            why = reason or f"메모 '{rec.memo}' 확인"
            STORE.add_action("add_item", one, {"kind": "지급", "name": c["word"], "std": c["std"],
                                                        "value": str(c["value"]), "basis": rec.memo}, by, why, ctx)
            if f.get("rule") == "on":
                r = STORE.add_rule("memo_item", {"workplace": rec.workplace, "std": c["std"]}, by, why, ctx)
                extra = f" · 위임 규칙 {r['id']} 저장 ({rec.workplace}의 같은 유형 메모는 다음부터 자동 반영)"
        elif op == "apply_linked":
            picks = f.getlist("pick")
            if not picks:
                raise ValueError("반영할 후보를 하나 이상 골라 주세요.")
            # 입력을 모두 대조하고 나서 한 번에 반영한다. 과거 화면의 합계로 덮어쓰지 않는다.
            current = {str(i): c for i, c in enumerate(RV.linked_candidates(rec))}
            if len(set(picks)) != len(picks):
                return _stale_review(rid)
            for i in picks:
                if (i not in current or f.get(f"t{i}") != current[i]["target"]
                        or RV.parse_won(f.get(f"v{i}")) != current[i]["new"]):
                    return _stale_review(rid)
            group = hashlib.sha1(f"{rid}{dt.datetime.now()}".encode()).hexdigest()[:6]
            for i in picks:
                t, v = current[i]["target"], current[i]["new"]
                STORE.add_action("set_amount", one, {"target": t, "value": str(v), "group": group}, by,
                                 reason or "고친 금액에 맞춘 연동 재계산", ctx)
            extra = f" · 연동 후보 {len(picks)}건 반영"
        elif op == "ack":
            code = f.get("code")
            if code not in RV.ACKABLE and code not in RV.WAIVABLE:
                raise ValueError("이 사유는 확인 처리로 닫을 수 없어요. 값을 넣거나 금액을 고쳐야 풀립니다.")
            if not reason:
                raise ValueError("확인 처리에는 근거(예: 사무소 회신 내용)를 꼭 적어 주세요.")
            questions = [q for q in rec.questions if RV.classify(q).code == code]
            question = f.get("question") or (questions[0] if len(questions) == 1 else None)
            if question not in questions:
                return _stale_review(rid)
            if scope_file and code in RV.INDIVIDUAL_ACK:
                raise ValueError(RV.INDIVIDUAL_ACK[code])
            args = {"code": code} if scope_file else {"code": code, "question": question}
            STORE.add_action("ack", target, args, by, reason, ctx)
        else:
            abort(400)
    except ValueError as e:
        return redirect(url_for("review_view", rid=rid, msg=str(e), k="err"))
    load_all()
    _, rec2 = STATE["index"][rid]
    return redirect(url_for("review_view", rid=rid, msg=_result_msg(before, rec2, extra),
                            k="ok" if rec2.status == Status.CONFIRMED else "hold"))


@app.post("/review/<rid>/undo/<aid>")
def review_undo(rid, aid):
    _ensure()
    _, rec = STATE["index"].get(rid) or abort(404)
    if (("revision" in request.form and request.form["revision"] != _review_revision(rec))
            or not any(a["id"] == aid for a in rec.actions)):
        return _stale_review(rid)
    before = rec.status
    STORE.undo_action(aid, reviewer())
    load_all()
    _, rec2 = STATE["index"][rid]
    return redirect(url_for("review_view", rid=rid, msg=_result_msg(before, rec2, head="조치를 취소하고"),
                            k="ok" if rec2.status == Status.CONFIRMED else "hold"))


def _review_rows(mode, current):
    records = (r for _, r in STATE["index"].values())
    if mode:
        return worklist.review_queue(records, STATE.get("file_scope", {}), office=mode == "office")
    wp, period = ((current.workplace, _pkey(current)) if current else (_cookie("co_wp"), _cookie("co_period")))
    local = [r for r in records if r.status == Status.REVIEW
             and (not wp or (r.workplace, _pkey(r)) == (wp, period))]
    return sorted(local, key=lambda r: (any(worklist.needs_office(r, q) for q in r.questions), r.file, r.record_id))


@app.route("/next-review")
def next_review():
    """대리인은 거래처 간 이동, 회사 단위 검토는 현재 사업장과 귀속월 내에서 이동."""
    _ensure()
    mode = _queue_mode()
    after = request.args.get("after")
    current = STATE["index"].get(after, (None, None))[1]
    rows = _review_rows(mode, current)
    if not rows:
        return redirect(url_for("dashboard"))
    if mode and current:
        cursor = worklist.queue_key(current)
        if request.args.get("direction") == "prev":
            nxt = next((r for r in reversed(rows) if worklist.queue_key(r) < cursor), rows[-1])
        else:
            nxt = next((r for r in rows if worklist.queue_key(r) > cursor), rows[0])
    else:
        pos = next((i for i, r in enumerate(rows) if r.record_id == after), -1)
        nxt = rows[(pos + 1) % len(rows)]
    return redirect(url_for("review_view", rid=nxt.record_id))


@app.route("/rules")
def rules():
    _ensure()
    use = {}
    for res in STATE["results"].values():
        for r in res.records:
            for d in r.delegated:
                use.setdefault(d.split(":", 1)[0], []).append(r)
    return render_template("rules.html", rules=STORE.rules, use=use, labels=RV.RULE_LABELS)


@app.post("/rules/<rid>/delete")
def rule_delete(rid):
    STORE.remove_rule(rid, reviewer())
    load_all()
    return redirect(url_for("rules"))


@app.route("/log")
def approval_log():
    return render_template("log.html", log=list(reversed(STORE.read_log())))


@app.route("/inquiry/<path:key>")
def inquiry(key):
    _ensure()
    res = STATE["results"].get(key) or abort(404)
    wp = _inq_wp(res)
    to, why = OF.recipient(STORE, wp, res.origin)
    return render_template("inquiry.html", key=key, res=res, inq=RV.office_inquiry(res), wp=wp, to=to, why=why,
                           sent=STORE.inquiries_for(res.file), channels=["이메일", "카카오 알림톡", "문자(SMS/LMS)"])


def _inq_wp(res):
    """요청문 기준 회사: 지금 보고 있는 회사가 이 파일에 있으면 그 회사, 아니면 첫 직원의 회사."""
    cur = _cookie("co_wp")
    wps = [r.workplace for r in res.records]
    return cur if cur in wps else (wps[0] if wps else "")


@app.post("/inquiry/<path:key>")
def inquiry_send(key):
    """모의 발송: 실제로 보내지 않고 이력만 남긴다."""
    _ensure()
    res = STATE["results"].get(key) or abort(404)
    inq = RV.office_inquiry(res)
    wp = _inq_wp(res)
    to, _ = OF.recipient(STORE, wp, res.origin)
    STORE.record_inquiry(res.file, wp, request.form.get("channel", "이메일"),
                         inq["n"], reviewer(), request.form.get("text") or inq["text"], to=to["name"] if to else "")
    return redirect(url_for("inquiry", key=key))


@app.route("/settings/<company:workplace>", methods=["GET", "POST"])
def settings(workplace):
    _ensure()
    if request.method == "POST":
        f = request.form
        color = f.get("color") or ""
        vals = {"display_name": (f.get("display_name") or "").strip()[:40],
                "color": color if re.fullmatch(r"#[0-9a-fA-F]{6}", color) else "#1d2433",
                "footer": (f.get("footer") or "").strip()[:200],
                "logo": STORE.settings(workplace).get("logo", "")}
        for b in ("show_dept", "show_pay_date_top", "show_attendance_always"):
            vals[b] = f.get(b) == "on"
        up = request.files.get("logo")
        if up and up.filename and f.get("remove_logo") != "on":
            ext = os.path.splitext(up.filename)[1].lower()
            if ext not in (".png", ".jpg", ".jpeg"):
                return render_template("message.html", title="로고 형식", body="로고는 png·jpg만 올릴 수 있어요."), 400
            try:
                png = logo_png(up.stream)
            except ValueError:
                return render_template("message.html", title="로고 확인",
                                       body="이미지를 읽지 못했어요. 1,600만 화소 이하의 PNG나 JPG를 선택해 주세요. 기존 설정은 유지했어요."), 400
            os.makedirs(STORE.logo_dir, exist_ok=True)
            name = hashlib.sha256(workplace.encode() + png).hexdigest()[:24] + ".png"
            with open(os.path.join(STORE.logo_dir, name), "wb") as f_logo:
                f_logo.write(png)
            vals["logo"] = name
        if f.get("remove_logo") == "on":
            vals["logo"] = ""
        STORE.save_settings(workplace, vals, reviewer())
        return redirect(url_for("settings", workplace=workplace, saved=1, back=request.args.get("back", "")))
    sample = next((r for res in STATE["results"].values() for r in res.records
                   if r.workplace == workplace and r.status == Status.CONFIRMED), None)
    return render_template("settings.html", workplace=workplace, cfg=STORE.settings(workplace), locked=RV.LEGAL_LOCKED,
                           sample=sample, logo=_logo_url(workplace), saved=request.args.get("saved"),
                           back=request.args.get("back"))


# 모바일 급여 비서 (/m · /e/<token>)
import mobile as _mobile  # noqa: E402
_mobile.register(sys.modules[__name__])
ai_settings.register(_web)


if __name__ == "__main__":
    load_all()
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=False)
