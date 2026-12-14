"""가상 파일로 로컬 브라우저 리허설. pip install playwright 후 python scripts/check_demo.py.

Playwright에 이미 설치된 Chrome 또는 Edge를 사용한다. 메일·모델은 호출하지 않고
임시 저장소와 임의 포트를 사용한다. --shots outputs/final/screens 로 화면을 보관한다.
"""
import argparse
import logging
import os
from pathlib import Path
import sys
import tempfile
import threading

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]


def check(browser, base, shots):
    errors = []
    page = browser.new_page(viewport={"width": 1366, "height": 768}, locale="ko-KR")
    page.set_default_timeout(6000)
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("console", lambda msg: errors.append((msg.location["url"], msg.text)) if msg.type == "error" else None)
    page.on("response", lambda response: errors.append((response.status, response.url))
            if response.status >= 400 else None)
    page.on("dialog", lambda dialog: dialog.accept())

    def snap(label):
        page.evaluate("document.fonts.ready")
        overflow = page.evaluate("document.documentElement.scrollWidth - innerWidth")
        if overflow > 1:
            errors.append((label, "화면 가로 넘침", overflow))
        clipped = page.locator("main.mhome, main.mchat").evaluate_all(
            "els => els.filter(el => el.scrollWidth > el.clientWidth + 1).length")
        if clipped:
            errors.append((label, "모바일 본문 가로 넘침"))
        print(label, page.title(), flush=True)
        if shots:
            page.screenshot(path=shots / f"{label}.png", animations="disabled")

    def click(label):
        page.get_by_role("button", name=label).last.click()

    page.goto(base + "/")
    snap("start")
    demo = sorted((ROOT / "data" / "demo").glob("*.csv"))
    with page.expect_navigation():
        page.locator('input[type="file"]').first.set_input_files(str(demo[0]))
    snap("files")
    assert "기본 규칙" in page.locator(".reading-grid").inner_text()
    assert "5 / 5건 일치" in page.locator(".reading-grid").inner_text()
    page.set_viewport_size({"width": 360, "height": 800})
    snap("files-small")
    page.set_viewport_size({"width": 1366, "height": 768})
    page.get_by_role("link", name="읽은 칸과 금액 보기").click()
    assert page.locator(".toolbar").is_visible()
    page.go_back()
    page.get_by_role("link", name="홈", exact=True).click()
    snap("owner")
    page.get_by_role("link", name="명세서·발송", exact=True).click()
    snap("send")
    page.locator(".pick:enabled").first.check()
    page.locator("select[name=channel]").select_option(label="이메일")
    page.locator(".recipient:enabled").first.fill("demo@example.test")
    click("고른 직원 발송")
    assert "모의 발송 1건 완료" in page.locator("body").inner_text()
    snap("sent")
    page.goto(base + "/sent")
    page.locator('a[href^="/statement/"]').first.click()
    snap("statement")
    assert page.request.get(page.url + ".pdf").body().startswith(b"%PDF")
    page.goto(base + "/admin")
    snap("admin")
    with page.expect_navigation():
        page.locator('input[type="file"]').first.set_input_files([str(x) for x in demo[1:4]])
    page.goto(base + "/admin")
    snap("many")
    page.get_by_role("searchbox").fill("2026-08")
    assert page.locator(".client-row:visible").count() == 1
    page.locator('[data-state="sent"]').click()
    assert page.locator("#client-empty").is_visible()
    page.locator('[data-state="todo"]').click()
    page.locator(".client-row:visible").get_by_text("검토하기", exact=False).click()
    snap("check")
    page.get_by_text("확인하기", exact=True).first.click()
    snap("review")
    candidate = page.locator("form.stdpick")
    assert candidate.locator("input[name=std]:checked").input_value() == "연장근로수당"
    assert candidate.locator("input[name=rule]").is_checked()
    candidate.locator("input[name=reason]").fill("가상 계약서와 원본 연장 시간 확인")
    click("이 항목으로 정하기")
    assert "확정" in page.locator(".toolbar").inner_text()
    page.goto(base + "/admin")
    page.get_by_role("searchbox").fill("2026-09")
    assert page.locator(".client-row:visible").get_attribute("data-status") == "ready"
    page.get_by_role("searchbox").fill("")
    snap("delegation")
    page.set_viewport_size({"width": 360, "height": 800})
    snap("admin-small")
    page.goto(base + "/m")
    snap("mobile-start")
    for label in ["네, 시작", "내 메일 연결", "네이버", "시연 메일함", "맞아요", "나중에", "시연용 번호", "좋아요"]:
        click(label)
    page.locator("#tskip0").click()
    hero = page.locator("#hero")
    assert "7월 급여" in hero.inner_text() and "남은 직원 4명" in hero.inner_text()
    snap("mobile-home")
    hero.get_by_text("발송 대상 확인").click()
    snap("mobile-confirm")
    click("지금 보내기")
    assert "발송 완료" in page.locator("body").inner_text()
    page.goto(base + "/m?p=2026-07")
    page.locator("#hero").get_by_text("받은 알림톡 보기").click()
    snap("mobile-sent")
    page.get_by_text("명세서 보기", exact=True).first.click()
    snap("employee")
    page.goto(base + "/m/roster")
    snap("mobile-roster")
    assert page.locator("input[name=phone]").first.is_visible()
    page.get_by_text("엑셀·CSV 명부 가져오기").click()
    page.locator("input[name=roster]").set_input_files({
        "name": "시연명부.csv", "mimeType": "text/csv",
        "buffer": "성명,생년월일,휴대폰\n김가온,2000-12-12,010-0000-1001".encode("utf-8-sig")})
    click("미리보기")
    assert "1행을 읽었어요" in page.locator("body").inner_text()
    page.goto(base + "/m/settings")
    snap("mobile-settings")
    page.goto(base + "/m/archive")
    snap("mobile-archive")
    assert page.request.post(base + "/m/reset").ok
    page.set_viewport_size({"width": 320, "height": 700})
    page.goto(base + "/m")
    snap("mobile-start-small")
    click("데모카페로 바로 체험하기")
    assert "7월 급여" in hero.inner_text() and "발송 이력 보기" in hero.inner_text(), hero.inner_text()
    snap("mobile-quick")
    for i, month in enumerate([8, 9, 10, 11, 11, 12]):
        click("다음 시연 메일 받기")
        assert f"{month}월 급여" in hero.inner_text(), hero.inner_text()
        snap(f"mobile-mail-{i}")
    page.set_viewport_size({"width": 1366, "height": 768})
    snap("mobile-wide")
    if errors:
        raise AssertionError(errors)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--shots", type=Path)
    parser.add_argument("--channel", default="chrome")
    args = parser.parse_args()
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        os.environ.update(JOBER_OUTPUT_DIR=tmp, JOBER_MAIL_POLL_MIN="0", JOBER_LLM="0", JOBER_AI_HEADERS="0")
        sys.path.insert(0, str(ROOT / "app"))
        import run
        server = make_server("127.0.0.1", 0, run.app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        browser = pw.chromium.launch(channel=args.channel)
        try:
            check(browser, f"http://127.0.0.1:{server.server_port}", args.shots)
        finally:
            browser.close()
            server.shutdown()
            thread.join()
            server.server_close()


if __name__ == "__main__":
    main()
