"""합성 스캔을 실제 업로드하고 판독 오류와 원본 조각을 대조한다. OCR 사용이 가능한 PC에서 실행."""
from argparse import ArgumentParser
import logging
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "src"), str(ROOT / "app")]
from scripts.bench_scans import render


def rehearse(browser, base, run, mobile, path, sample, args):
    page = browser.new_page(viewport={"width": 1366, "height": 860})
    page.set_default_timeout(30000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("response", lambda r: errors.append(r.status) if r.status >= 400 else None)
    page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base+"/") else route.abort())

    def capture(label):
        page.evaluate("document.fonts.ready")
        width = page.viewport_size["width"]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), (label, width)
        if args.shots:
            page.screenshot(path=args.shots / f"{args.kind}-{label}-{width}.png")

    page.goto(base+"/admin")
    with page.expect_file_chooser() as fc:
        page.locator("form[data-upload] button").first.click()
    fc.value.set_files(path)
    page.get_by_text("가상카페", exact=True).first.wait_for()
    key, result = next(iter(run.STATE["results"].items()))
    people = result.records
    selected = 0 if args.kind == "scan200" else -1
    who = people[selected]
    assert who.status.value == "보류" and any("OCR" in q for q in who.questions)
    m = mobile.M()
    m.profile.update(company=who.workplace, office="시연사무소", office_addr="office@example.test")
    m.set_stage("ready")
    with run.app.test_request_context("/m"):
        mobile.review_period(m, who.workplace, who.period)
        assert "data:image" not in str(mobile.row_slice(who, key))
    m.save()
    other = {r.employee.name for r in people if r.employee.name != who.employee.name}
    res = page.goto(base+"/review/"+who.record_id)
    assert "no-store" in res.headers["cache-control"]
    assert "스캔 판독값" in page.locator("h4").first.inner_text()
    assert not any(name in page.locator("table.orig").first.inner_text() for name in other)
    links = page.locator(".vals tr").filter(has_text="식대").locator(".cell-link")
    links.first.click()
    scan = page.locator("#scan-peek")
    assert scan.is_visible()
    value = scan.locator("b").inner_text()
    image = scan.locator("img")
    image.evaluate("el => el.decode()")
    assert image.evaluate("el => 0 < el.naturalWidth < 902 && el.naturalHeight < 183")
    url = image.get_attribute("src")
    assert url.startswith("data:image/png;base64,")
    if args.kind == "scan200":
        assert sample.data.rows[0]["식대"] == 200000
        print("식대 정답 200,000 · 판독", value, flush=True)
    capture("review")
    page.locator("#cell-note button").click()
    assert page.evaluate("document.activeElement === document.querySelector('.vals tr.current .cell-link')")
    page.locator(".vals tr").filter(has_text="기본급").locator(".cell-link").first.click()
    assert scan.is_visible() and image.get_attribute("src") != url
    page.set_viewport_size({"width": 390, "height": 844})
    links.first.click()
    assert image.get_attribute("src") == url
    capture("compare")
    res = page.goto(base+"/m/row/"+who.record_id)
    assert "no-store" in res.headers["cache-control"]
    source = page.locator(".msource")
    assert not any(name in source.inner_text() for name in other)
    row = source.locator("tr").filter(has_text="식대").first
    assert row.locator("img").get_attribute("src") == url and value in row.inner_text()
    assert source.locator("img").evaluate_all("els => els.every(img => img.naturalWidth && img.naturalHeight)")
    for width in (390, 320, 768):
        page.set_viewport_size({"width": width, "height": 844})
        row.evaluate("el => el.scrollIntoView({block: 'center'})")
        capture("phone")
    if args.kind == "scan200" and value == "20,000":
        page.goto(base+"/review/"+who.record_id)
        page.set_viewport_size({"width": 1366, "height": 860})
        meal = page.locator(".vals tr").filter(has_text="식대").first
        meal.locator("summary").click()
        meal.locator("input[name=value]").fill("200,000")
        meal.locator("input[name=reason]").fill("가상 원본과 식대 대조")
        meal.locator("button").click()
        page.wait_for_load_state("load")
        assert "200,000" in meal.locator("summary").inner_text()
        links.first.click()
        assert scan.locator("b").inner_text() == "20,000" and image.get_attribute("src") == url
        assert all(r.status.value == "보류" for _, r in run.STATE["index"].values())
        form = page.locator("form:has(input[name=op][value=ack]):has(input[name=code][value=ocr_scan])")
        assert form.count() == 1 and not form.locator("input[name=scope]").count()
        capture("corrected")
        page.goto(base+"/m/row/"+who.record_id)
        page.set_viewport_size({"width": 390, "height": 844})
        assert "수정값 200,000" in row.inner_text() and "20,000" in row.inner_text()
        row.evaluate("el => el.scrollIntoView({block: 'center'})")
        capture("updated")
        page.goto(base+"/review/"+who.record_id)
        form.locator("input[name=reason]").fill("합성 정답표와 스캔의 직원·날짜·금액 대조")
        form.locator("button").click()
        page.wait_for_load_state("load")
        assert run.STATE["index"][who.record_id][1].status.value == "확정"
        assert sum(r.status.value == "보류" for _, r in run.STATE["index"].values()) == len(people)-1
        assert not run.read_log()
        print("식대 수정 후 보류 유지 · 직원 1명만 확인 · 발송 0건")
        page.goto(base+"/m/row/"+who.record_id)
    assert not errors, errors
    print(args.kind, args.channel, "금액 대조", source.locator("img").count(), "칸 · 직원별 격리 확인")


def main():
    cli = ArgumentParser()
    cli.add_argument("--channel", choices=["chrome", "msedge"], default="chrome")
    cli.add_argument("--kind", choices=["scan200", "scan150", "phone", "exif", "tiff", "hybrid"], default="scan150")
    cli.add_argument("--shots", type=Path)
    args = cli.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    with TemporaryDirectory() as tmp, sync_playwright() as pw:
        os.environ.update(JOBER_OUTPUT_DIR=tmp, JOBER_AI_HEADERS="0", JOBER_LLM="0", JOBER_MAIL_POLL_MIN="0")
        sys.argv = ["run.py"]
        import run
        import mobile
        run.PRELOAD_SAMPLES = False
        run.load_all()
        assert Path(tmp).resolve() == Path(run.OUT).resolve()
        path, sample = render(Path(tmp), 993001 if args.kind == "scan200" else 991933, 0, args.kind)
        with make_server("127.0.0.1", 0, run.app) as http:
            thread = threading.Thread(target=http.serve_forever, daemon=True)
            thread.start()
            try:
                browser = pw.chromium.launch(channel=args.channel)
                rehearse(browser, "http://127.0.0.1:"+str(http.server_port), run, mobile, path, sample, args)
                browser.close()
            finally:
                http.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
