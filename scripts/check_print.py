"""가상 자료 15개의 확정 명세서를 브라우저에서 인쇄하고 이름과 세 합계를 확인한다.

python scripts/check_print.py --channel chrome
로컬 임시 저장소를 사용한다. 프린터로 보내지 않고 PDF를 메모리에서 비교한다.
"""
import argparse
from collections import Counter
import logging
from pathlib import Path
import tempfile
import threading

from playwright.sync_api import sync_playwright
import pymupdf
from werkzeug.serving import make_server

from pt import prepare, require


def check(browser, base, run, width=360, shots=None, review=False):
    errors = []
    context = browser.new_context(locale="ko-KR")
    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
    page = context.new_page()
    page.set_default_timeout(8000)
    page.on("pageerror", lambda error: errors.append(str(error)))
    counts = Counter()
    page.set_viewport_size({"width": width, "height": 780})
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    sampled = set()
    for rid, (_, rec) in run.STATE["index"].items():
        if rec.status != run.Status.CONFIRMED:
            continue
        query = "?view=review" if review else "?print_help=1"
        response = page.goto(f"{base}/statement/{rid}" + query)
        require(response.status == 200, "명세서 열기")
        page.get_by_role("button", name="인쇄" if review else "인쇄 창 열기", exact=True).wait_for()
        page.evaluate("document.fonts.ready")
        kind = "formula" if any(i.calc_basis for i in rec.pay_items()) else "salary"
        if shots and kind not in sampled:
            sampled.add(kind)
            page.screenshot(path=shots / f"{kind}.png", full_page=True)
        overflow = page.evaluate("document.documentElement.scrollWidth - innerWidth")
        if overflow > 1:
            errors.append((rid, f"{width}px 화면 가로 넘침", overflow))
        split = page.locator(".paper td.r, .paper .netbox b").evaluate_all("""
            cells => cells.flatMap(cell => {
              const node = cell.firstChild;
              if (!node || !/^-?[0-9,]+$/.test(node.textContent.trim())) return [];
              const range = document.createRange();
              range.selectNodeContents(node);
              const lines = new Set([...range.getClientRects()].map(r => Math.floor(r.top)));
              return lines.size > 1 ? [node.textContent.trim()] : [];
            })""")
        if split:
            errors.append((rid, "줄바꿈된 금액", split))
        page.emulate_media(media="print")
        if page.locator(".paper .src:visible").count():
            errors.append((rid, "검토용 원본 좌표가 인쇄에 포함됨"))
        data = page.pdf(prefer_css_page_size=True)
        page.emulate_media(media="screen")
        with pymupdf.open("pdf", data) as doc:
            counts[len(doc)] += 1
            text = "".join("".join(p.get_text() for p in doc).split())
            for value in (rec.employee.name, run.won(rec.gross.value), run.won(rec.deduction_total.value),
                          run.won(rec.net.value), "임금명세서"):
                if "".join(value.split()) not in text:
                    errors.append((rid, value, "인쇄 누락"))
            if any(t in text for t in ["인쇄창열기", "가상자료전용", "대리인용보기", "발송(모의)", "(원본'", "담당자수정", "합계열에서만든항목"]):
                errors.append((rid, "도구 모음이 인쇄됨"))
    print("인쇄 페이지 수별 명세서", dict(counts), "오류", len(errors), errors[:5])
    require(counts == {1: 56} and not errors, "한 장씩 56명 인쇄 · 이름과 세 합계 · 좁은 화면")
    require(not run.read_log(), "발송 이력 없음")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--width", type=int, default=360)
    parser.add_argument("--shots", type=Path)
    parser.add_argument("--review", action="store_true")
    args = parser.parse_args()
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        run = prepare(Path(tmp), samples=True)
        with make_server("127.0.0.1", 0, run.app) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            browser = pw.chromium.launch(channel=args.channel)
            try:
                check(browser, f"http://127.0.0.1:{server.server_port}", run, args.width, args.shots, args.review)
            finally:
                browser.close()
                server.shutdown()
                worker.join()


if __name__ == "__main__":
    main()
