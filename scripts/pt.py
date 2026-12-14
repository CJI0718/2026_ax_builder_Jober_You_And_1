"""로컬 발표 전용 실행기. 기본 앱과 저장 위치·메뉴를 분리하고 매번 빈 상태에서 시작한다."""
from __future__ import annotations

import argparse
from datetime import datetime
import logging
import os
from pathlib import Path
import sys
import tempfile
import webbrowser

ROOT = Path(__file__).resolve().parents[1]


def prepare(folder: Path, samples=False, *, final=False):
    os.environ.update(JOBER_LLM="0", JOBER_AI_HEADERS="0", JOBER_MAIL_POLL_MIN="0",
                      JOBER_OUTPUT_DIR=str(folder))
    sys.path.insert(0, str(ROOT / "app"))
    import run
    from pt_lab import bp
    from flask import redirect, url_for
    if Path(run.OUT).resolve() != folder.resolve():
        raise RuntimeError("이미 다른 저장소로 실행한 앱이에요. PT.cmd를 새로 열어 주세요.")
    run.app.config.update(PT_MODE=True, PT_LAB=True, MAX_CONTENT_LENGTH=32 * 1024 * 1024,
                          PT_SOURCE="data/demo2027" if final else "data/demo")
    run.app.register_blueprint(bp)
    run.PRELOAD_SAMPLES = samples

    @run.app.post("/pt/agency")
    def pt_agency():
        run.PRELOAD_SAMPLES = True
        run.load_all()
        return redirect(url_for("dashboard"))

    run.app.jinja_env.globals["pt_samples"] = lambda: run.PRELOAD_SAMPLES
    run.load_all()
    return run


def require(ok, label):
    if not ok:
        raise RuntimeError(f"시연 사전 검사 실패 — {label}")


def check(run):
    """발송은 건너뛰고 실제 데모 경로, PDF, 모바일 설정과 가상 거래처를 검사한다."""
    run.app.config["TESTING"] = True
    c = run.app.test_client()
    final = run.app.config.get("PT_SOURCE") == "data/demo2027"
    require(len(run._mobile.demo_files()) == (9 if final else 7), "시연용 CSV 개수를 확인해 주세요.")
    require("PT 모드" in c.get("/").text, "시작 화면")
    practice = c.get("/pt/practice.csv")
    require(practice.status_code == 200 and '2,996,122' in practice.data.decode("utf-8-sig"), "수정 연습용 CSV")
    for case, cell in (("C1", "F8"), ("C2", "O3"), ("C3", "B17"), ("C4", "I6")):
        lab = c.get(f"/pt/compare?case={case}&issue=1").text
        require(lab.count("검산 4/5") == 3 and f"{cell}에서 100,000원 차이" in lab, f"{case} 검산")
    require(not run.STATE["index"], "판독 비교 후 업무함 비어 있음")
    print("PASS  가상 엑셀 4종, 규칙과 저장 배치 2종에서 각각 실지급액 오류 1건 발견")
    require("5명에게" in c.post("/demo", data={"month": "07"}, follow_redirects=True).text, "7월 급여대장")
    require(len(run.STATE["index"]) == 5, "7월 직원 5명")
    rid = next(iter(run.STATE["index"]))
    pdf = c.get(f"/statement/{rid}.pdf")
    require(pdf.status_code == 200 and pdf.data.startswith(b"%PDF"), "명세서 PDF")
    print(f"PASS  7월 직원 5명, PDF {len(pdf.data):,} bytes")
    first, second = (("1월", "2월") if final else ("7월", "8월"))
    require(first + " 급여" in c.post("/m/try", follow_redirects=True).text, "모바일 시작")
    require(second + " 급여" in c.post("/m/act", data={"action": "next_mail"}, follow_redirects=True).text, second + " 시연 메일")
    require(len(run._summary(run._co_records("데모카페", "2027-02" if final else "2026-08"))["hold"]) == 1,
            second + " 보류 1건")
    require(all(c.get(path).status_code == 302 for path in ["/m/mail/connect", "/m/mail/google",
                                                           run._mobile.GC.CALLBACK_PATH]), "외부 메일 연결 차단")
    require('id="mic"' not in c.get("/m").text, "음성인식 꺼짐")
    print(f"PASS  모바일 {first}~{second}, 보류 1명, 외부 메일 및 음성인식 꺼짐")
    require(c.post("/pt/agency", follow_redirects=True).status_code == 200, "거래처 현황")
    samples = [r for k, r in run.STATE["results"].items() if k.startswith("sample:")]
    require(len(samples) == 15 and all(s.records for s in samples), "data/raw 가상 자료 15개")
    require(not run.read_log(), "발송 이력 비어 있음")
    print(f"PASS  가상 자료 {len(samples)}개, 급여 내역 {sum(len(s.records) for s in samples)}건, 발송 0건")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", help="임시 폴더에서 사전 검사만 실행")
    ap.add_argument("--no-browser", action="store_true", help="브라우저 자동 열기 생략")
    ap.add_argument("--port", type=int, default=0, help="로컬 포트 지정 (기본은 자동 선택)")
    ap.add_argument("--samples", action="store_true", help="배포된 가상 급여대장 15개로 시작")
    ap.add_argument("--final", action="store_true", help="최종 시연 대본의 2027년 1~6월 메일함으로 시작")
    args = ap.parse_args()
    if not 0 <= args.port <= 65535:
        ap.error("포트는 0~65535 범위로 지정해 주세요.")
    if args.check:
        with tempfile.TemporaryDirectory(prefix="jober-rehearsal-") as folder:
            check(prepare(Path(folder), final=args.final))
        return
    parent = ROOT / "outputs" / "pt"
    parent.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=datetime.now().strftime("%Y%m%d-%H%M%S-"), dir=parent))
    run = prepare(folder, samples=args.samples, final=args.final)
    from werkzeug.serving import make_server
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    with make_server("127.0.0.1", args.port, run.app) as server:
        url = f"http://127.0.0.1:{server.server_port}"
        print(f"\n자버 급여 PT  |  가상 자료 전용  |  외부 모델·메일 연결 꺼짐\n"
              f"업무 시작   {url}/?pick=1\n대리인용    {url}/admin\n모바일 비서 {url}/m\n"
              f"판독 비교   {url}/pt/compare\n"
              f"저장 폴더   {folder}\n이 창을 열어 두세요. 끝내려면 Ctrl+C를 누르세요.\n", flush=True)
        if not args.no_browser:
            webbrowser.open_new_tab(url + ("/m" if args.final else "/?pick=1"))
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
