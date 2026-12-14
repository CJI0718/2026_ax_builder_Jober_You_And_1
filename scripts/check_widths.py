"""긴 한영 혼용 사업장명·파일명·사번으로 발표 화면의 너비를 점검한다. 가상 자료만 사용."""
import argparse
import csv
import io
import logging
from pathlib import Path
import tempfile
import threading

from flask import url_for
from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

from pt import ROOT, prepare


def sample():
    """오류 한 명, 발송 가능 네 명. 별도 합계 행은 넣지 않는다."""
    wp = "한별" + "PayrollProjectStudio" * 3 + "오피스"
    name = wp + "_서울북부사업부_2026-07_급여대장_담당자검토용.csv"
    with next((ROOT / "data/demo").glob("*07*.csv")).open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))[:-1]
    rows[0][0] = rows[0][0].replace("데모카페", wp)
    rows[1].insert(0, "사번")
    for i, row in enumerate(rows[2:], 1):
        row.insert(0, f"HQENGINEERINGPROJECT2026{i:04}")
    rows[2][-1] = "2,996,122"
    f = io.StringIO()
    csv.writer(f).writerows(rows)
    return wp, dict(name=name, mimeType="text/csv", buffer=f.getvalue().encode("utf-8-sig"))


def setup(page, base, run):
    wp, csv_file = sample()
    page.goto(base + "/m")

    def click(label):
        page.get_by_role("button", name=label).last.click()

    click("직접 설정")
    click("파일을 직접 올릴게요")
    with page.expect_navigation(timeout=30000):
        page.locator('.mupload input[type="file"]').set_input_files(csv_file)
    click("시연용 연락처로 채우기")
    click("시연용 번호로 채우기")
    click("좋아요")
    page.locator("#tskip0").click()
    (key, result), = run.STATE["results"].items()
    assert len(result.records) == 5
    assert all(r.workplace == wp and r.period == "2026-07" for r in result.records)
    first, second, *_ = result.records
    assert [r.status.value for r in result.records] == ["보류"] + ["확정"] * 4
    with run.app.test_request_context():
        views = {"start": "/?pick=1", "admin": "/admin", "file": url_for("file_view", key=key),
                 "review": "/review/" + first.record_id + "?queue=all",
                 "statement": "/statement/" + second.record_id, "inquiry": url_for("inquiry", key=key)}
        for view in ("co_home", "co_check", "co_send", "co_files", "co_settings", "co_insurance", "co_roster"):
            views[view] = url_for(view, wp=wp, period="2026-07")
    for view in ("", "contacts", "roster", "settings", "archive", "month/2026-07",
                 "row/" + first.record_id, "confirm/2026-07", "office/2026-07"):
        views["m-" + (view.split("/")[0] or "home")] = "/m" + ("/" + view if view else "")
    return views

MEASURE = """() => {
  const delta = document.documentElement.scrollWidth - innerWidth;
  const big = [];
  for(const el of document.querySelectorAll('body *')){
    if (!el.clientWidth || ['INPUT','TEXTAREA','SELECT','OPTION'].includes(el.tagName)) continue;
    const dx = el.scrollWidth - el.clientWidth;
    const st = getComputedStyle(el);
    if (dx <= 2 || ['auto','scroll'].includes(st.overflowX) || st.textOverflow === 'ellipsis') continue;
    if (!el.checkVisibility() || el.closest('.sr-only, thead, details:not([open])')) continue;
    big.push(el.tagName+'.'+el.className+':'+dx);
  }
  return [delta,big.slice(-10)];
}"""


def check(browser, base, run, shots):
    errors = []
    ctx = browser.new_context(viewport={"width": 320, "height": 740}, locale="ko-KR")
    ctx.set_default_timeout(8000)
    ctx.on("response", lambda r: errors.append((r.status, r.url)) if r.status >= 400 else None)
    ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
    page = ctx.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    views = setup(page, base, run)
    widths = (320, 360, 390, 600, 601, 768, 940, 1001, 1024, 1366)
    for key, url in views.items():
        page.goto(base + url)
        page.evaluate("document.fonts.ready")
        assert page.url == base + url, (key, page.url)
        if key == "review":
            page.locator(".vals .edit summary").first.click()
        for width in widths:
            page.set_viewport_size({"width": width, "height": 740})
            delta, big = page.evaluate(MEASURE)
            if delta > 1 or big:
                errors.append((key, width, delta, big))
            if shots and ((width == 1001 and key in ("start", "co_settings")) or delta > 1 or big):
                if key == "start":
                    page.locator(".cogrid").scroll_into_view_if_needed()
                if key == "review":
                    page.locator(".vals .edit form").first.scroll_into_view_if_needed()
                page.screenshot(path=shots / f"{key}-{width}.png", animations="disabled")
    print(f"{len(views)} screens x {len(widths)} widths = {len(views)*len(widths)} checks, {len(errors)} errors")
    if errors:
        raise AssertionError(errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=["chrome", "msedge"], default="chrome")
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    if args.shots:
        args.shots.mkdir(exist_ok=True, parents=True)
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        run = prepare(Path(tmp))
        host = make_server("127.0.0.1", 0, run.app)
        worker = threading.Thread(target=host.serve_forever, daemon=True)
        worker.start()
        browser = pw.chromium.launch(channel=args.channel)
        try:
            check(browser, f"http://127.0.0.1:{host.server_port}", run, args.shots)
        finally:
            browser.close()
            host.shutdown()
            worker.join()
            host.server_close()
