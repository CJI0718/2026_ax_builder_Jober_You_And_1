"""가상 파일로 로컬 브라우저 리허설. pip install playwright 후 python scripts/check_demo.py.

Playwright에 이미 설치된 Chrome 또는 Edge를 사용한다. 메일·모델은 호출하지 않고
임시 저장소와 임의 포트를 사용한다. --shots outputs/final/screens 로 화면을 보관한다.
"""
import argparse
import csv
import io
import logging
import os
import re
from pathlib import Path
import sys
import tempfile
import threading
from zipfile import ZipFile

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

ROOT = Path(__file__).resolve().parents[1]


def check(browser, base, shots, pt=False, story=False, history=None, backup=None, corrections=False, formula=False,
          company=False, alerts=False, balance=False, contacts=False, agency=False, roster=False):
    errors = []
    context = browser.new_context(viewport={"width": 1366, "height": 768}, locale="ko-KR")
    context.set_default_timeout(8000)
    context.on("page", lambda opened: opened.on("pageerror", lambda error: errors.append(str(error))))
    context.on("console", lambda msg: errors.append((msg.location["url"], msg.text)) if msg.type == "error" else None)
    context.on("response", lambda response: errors.append((response.status, response.url))
               if response.status >= 400 else None)
    context.on("dialog", lambda dialog: dialog.accept())
    if pt:
        def keep_local(route):
            if route.request.url.startswith(base + "/"):
                route.continue_()
            else:
                errors.append(("외부 요청", route.request.url))
                route.abort()
        context.route("**/*", keep_local)
    page = context.new_page()

    steps = []

    def snap(label, caption="", target=None, action=""):
        # 링크를 누른 직후에는 fonts.ready가 스타일시트보다 먼저 풀릴 수 있다.
        page.wait_for_load_state("load")
        if page.evaluate("""[...document.querySelectorAll('link[rel="stylesheet"]')].some(link => !link.sheet)"""):
            errors.append((label, "스타일시트 로드 실패"))
        if target:
            target.scroll_into_view_if_needed()
        page.evaluate("document.fonts.ready")
        overflow = page.evaluate("document.documentElement.scrollWidth - innerWidth")
        if overflow > 1:
            errors.append((label, "화면 가로 넘침", overflow))
        clipped = page.locator("main.mhome, main.mchat").evaluate_all(
            "els => els.filter(el => el.scrollWidth > el.clientWidth + 1).length")
        if clipped:
            errors.append((label, "모바일 본문 가로 넘침"))
        menu = page.locator(".top nav.tabs")
        if menu.count() and menu.evaluate("el => el.scrollWidth > el.clientWidth + 1"):
            errors.append((label, "주 메뉴 일부가 화면 밖에 있음"))
        print(label, page.title(), flush=True)
        if shots or backup:
            png = page.screenshot(path=shots / f"{label}.png" if shots else None, animations="disabled")
            if backup:
                from pt_backup import step
                steps.append(step(page, png, label, caption, target, action))

    def click(label):
        page.get_by_role("button", name=label).last.click()

    page.goto(base + "/")
    demo = sorted((ROOT / "data" / "demo").glob("*.csv"))
    if roster:
        import openpyxl
        click("7월 · 명세서 발송")
        page.get_by_role("link", name="회사 설정", exact=True).click()
        page.get_by_role("link", name="명부 올리기").click()
        snap("roster-start")
        with page.expect_download() as download:
            page.get_by_role("link", name="시연용 번호가 든 예제").click()
        file = download.value.path().read_bytes()
        wb = openpyxl.load_workbook(io.BytesIO(file))
        wb.active["F2"] = wb.active["F3"].value.replace("-", "")
        altered = io.BytesIO()
        wb.save(altered)

        def match(source):
            page.locator('[name="roster"]').set_input_files({
                "name": "가상 명부.xlsx", "mimeType": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                "buffer": source})
            if page.locator("#roster-send").count():
                assert page.locator("#roster-send").is_hidden() and page.locator("#roster-recheck").is_visible()
            click("대조하기")
            assert "010-0000-" not in page.content()

        match(altered.getvalue())
        assert page.locator(".roster-entry").filter(has_text="같은 번호 중복").count() == 2
        assert "발송 가능 3명" in page.locator(".roster-summary").inner_text()
        page.locator("#roster-all").check()
        assert page.locator('[name="rid"]:checked').count() == 3
        snap("roster-duplicate")
        page.set_viewport_size({"width": 320, "height": 740})
        snap("roster-small", target=page.locator(".roster-entry:visible").first)
        assert not history.exists() or not history.read_bytes()
        match(file)
        assert page.locator("#roster-send button").is_disabled()
        assert "발송 가능 5명" in page.locator(".roster-summary").inner_text()
        page.locator("#roster-all").check()
        page.locator('[name="rid"]').first.uncheck()
        assert page.locator("#roster-all").evaluate("el => el.indeterminate")
        page.locator('select[name="channel"]').select_option("문자(SMS/LMS)")
        assert "4명 선택" in page.locator("#roster-sum").inner_text()
        snap("roster-ready", target=page.locator(".roster-tools"))
        click("선택한 직원 모의 발송")
        assert "모의 발송 4건 완료" in page.locator("body").inner_text()
        assert "010-0000-" not in history.read_text(encoding="utf8")
        page.get_by_role("link", name="발송 이력 4건").click()
        assert "문자(SMS/LMS)" in page.locator("body").inner_text()
        snap("roster-receipt", target=page.locator("#history-count"))
        page.get_by_role("link", name="발송 화면으로").click()
        page.get_by_role("link", name="직원 명부로 한 번에 대조").click()
        match(file)
        assert "발송 가능 1명" in page.locator(".roster-summary").inner_text()
        assert page.locator('[name="rid"]:enabled').count() == 1
        page.set_viewport_size({"width": 1366, "height": 768})
        snap("roster-remaining", target=page.locator(".roster-entries"))
        if errors:
            raise AssertionError(errors)
        return
    if agency:
        page.goto(base + "/admin")
        with page.expect_navigation(timeout=30000):
            click("가상 거래처 불러오기")
        snap("queue-start")
        assert "발송 전 확인 9건" in page.locator(".desk-summary").inner_text()
        page.locator('[data-state="deferred"]').click()
        assert page.locator(".client-row:visible").count() == 2
        reasons = page.locator(".client-row:visible .deferred-reason").all_inner_texts()
        assert sorted(reasons) == ["확정 4건 발송 전 확인 · 사무소 확정본 확인", "확정 5건 발송 전 확인 · 중복 내역 대조"]
        assert "발송 전 확인 9건" in page.locator("#client-count").inner_text()
        assert not page.locator(".client-row:visible .ready-link").count()
        snap("queue-deferred")
        page.locator('[data-state="ready"]').click()
        assert "회사·귀속월 15개 · 발송 가능 47건" in page.locator("#client-count").inner_text()
        assert page.locator(".client-row:visible .ready-link").count() == 15
        page.locator("#client-find").fill("든든결정육점")
        assert "회사·귀속월 1개 · 발송 가능 1건" in page.locator("#client-count").inner_text()
        period = page.locator(".client-row:visible").get_attribute("data-period")
        page.locator("#client-period").select_option(period)
        page.locator("#client-find").fill(period + " 든든결정육점")
        assert page.locator(".client-row:visible").count() == 1
        page.locator("#client-find").fill("없는거래처")
        assert page.locator("#client-empty").is_visible()
        page.locator("#client-clear").click()
        assert page.locator(".client-row:visible").count() == page.locator(".client-row").count()
        assert page.locator("#client-clear").is_disabled()
        page.locator('[data-state="ready"]').click()
        page.locator("#client-period").select_option(period)
        page.locator("#client-find").fill("든든결정육점")
        snap("queue-filter")
        with page.expect_navigation(timeout=30000):
            page.locator(".client-row:visible .ready-link").click()
        page.locator(".pick:enabled").first.wait_for()
        assert page.locator(".pick:enabled").count() == 1, (page.url, page.locator("body").inner_text()[:500])
        page.go_back()
        page.locator("#client-period").wait_for()
        assert page.locator("#client-period").input_value() == period
        assert page.locator('[data-state="ready"]').get_attribute("aria-pressed") == "true"
        page.goto(base + "/admin")
        page.get_by_role("link", name="사무소 검토 7건").click()
        nav = page.locator(".agency-review")
        assert "1 / 7" in nav.inner_text() and "queue=office" in page.url
        first = page.url
        snap("queue-review")
        page.get_by_role("link", name="명세서 미리보기").click()
        page.get_by_role("link", name="원본 대조·수정").click()
        assert page.url == first
        page.set_viewport_size({"width": 320, "height": 720})
        nav.get_by_text("이전 건").click()
        assert "7 / 7" in nav.inner_text()
        snap("queue-last", target=nav)
        nav.get_by_text("처음으로").click()
        assert page.url == first
        nav.get_by_text("거래처 현황").click()
        snap("queue-small", target=page.locator(".desk-summary"))
        page.get_by_role("link", name="거래처 전체 31건 검토").click()
        assert "1 / 31" in nav.inner_text() and "queue=all" in page.url
        page.set_viewport_size({"width": 1366, "height": 768})
        businesses = set()
        for pos in range(1, 32):
            assert f"{pos} / 31" in nav.inner_text()
            businesses.add(page.locator(".top .co b").inner_text())
            if pos < 31:
                nav.get_by_text("다음 보류 건").click()
        assert len(businesses) == 9
        snap("queue-all")
        if errors:
            raise AssertionError(errors)
        assert not history.exists() or not history.read_bytes()
        return
    if contacts:
        page.goto(base + "/m")
        click("데모카페로 바로 체험하기")
        page.locator("#hero").get_by_text("발송 대상 확인").click()
        page.set_viewport_size({"width": 320, "height": 740})
        page.get_by_role("link", name="직원 번호 확인·수정").click()
        phones = page.locator('#rows input[name="phone"]')
        phones.nth(1).fill(phones.first.input_value().replace("-", ""))
        page.locator("#rf button.dark").click()
        assert "같은 번호" in page.get_by_role("alert").inner_text()
        assert page.locator('#rf [aria-invalid="true"]').count() == 2
        snap("contacts-roster", target=phones.nth(1))
        phones.nth(1).fill("010-1111-0001")
        page.locator("#rf button.dark").click()
        assert page.locator(".mconf-r").count() == 5 and "번호 확인 필요" not in page.locator(".mconf").inner_text()
        snap("contacts-ready", target=page.locator(".mconf"))
        page.set_viewport_size({"width": 1366, "height": 768})
        page.goto(base + "/c/데모카페/2026-07/send")
        page.locator(".pick").nth(0).check()
        page.locator(".pick").nth(1).check()
        fields = page.locator(".recipient:enabled")
        action = page.locator("#send-action")
        for channel, a, b, valid in (("카카오 알림톡", "010-0000-0001", "01000000001", "010-1000-0001"),
                                      ("이메일", "first@example.test", "FIRST@EXAMPLE.test", "final@example.test")):
            page.locator("select[name=channel]").select_option(label=channel)
            fields.first.fill(a)
            fields.last.fill(b)
            assert action.is_disabled() and page.locator(".recipient[aria-invalid=true]").count() == 2
            assert page.locator(".send-status.b-보류").count() == 2
            snap("contacts-email" if channel == "이메일" else "contacts-phone", target=fields.first)
            fields.last.fill(valid)
            assert action.is_enabled() and not page.locator("#duplicate-targets").is_visible()
        action.click()
        assert "모의 발송 2건 완료" in page.locator("body").inner_text()
        page.set_viewport_size({"width": 320, "height": 740})
        page.goto(base + "/m/confirm/2026-07")
        assert "이번에 보낼 명세서 3명" in page.locator("body").inner_text()
        assert page.locator(".sent-receipt").count() == 2
        assert page.locator(".sent-receipt").first.get_by_text("이메일 · f***@example.test").count() == 1
        snap("contacts-receipt", target=page.locator(".sent-receipt").last)
        if errors:
            raise AssertionError(errors)
        return
    if balance:
        import pymupdf
        with page.expect_download() as download:
            page.get_by_role("link", name="금액 오류 예제 CSV").click()
        file = download.value
        assert file.suggested_filename == "가상연습카페_급여대장_2026-07.csv", file.suggested_filename
        with page.expect_navigation(timeout=30000):
            page.locator(".upload-zone input[type=file]").set_input_files({
                "name": file.suggested_filename, "mimeType": "text/csv", "buffer": file.path().read_bytes()})
        page.get_by_role("link", name="홈", exact=True).click()
        page.locator(".status-links").get_by_text("확인 필요").click()
        page.get_by_role("row").filter(has_text="하현빈").get_by_text("확인하기").click()
        rid = page.url.split("/review/")[1].split("?")[0]
        line = page.locator('.balance-line[data-total="net"]')
        assert "100,000원 차이" in line.inner_text() and "2,896,122원" in line.inner_text()
        snap("balance-proof", target=line)
        line.locator(".cell-link").click()
        assert "2,996,122" in page.locator("#cell-note").inner_text()
        snap("balance-original", target=page.locator("#cell-note"))
        page.locator("#cell-note button").click()
        page.set_viewport_size({"width": 320, "height": 720})
        for num, value in enumerate(("2,939,999", "2,896,122")):
            line.locator("summary").click()
            field = line.locator("input[name=value]")
            assert not field.input_value()
            field.fill(value)
            line.locator("input[name=reason]").fill("가상 작성처 회신 확인")
            snap("balance-edit-" + str(num), target=line.locator(".balance-edit"))
            click("저장하고 다시 검산")
            if not num:
                assert "43,877원 차이" in line.inner_text()
        assert "수정 후 검산 일치" in line.inner_text() and not line.locator("form").count()
        assert "원본 2,996,122 → 직전 2,939,999 → 현재 2,896,122원" in line.locator(".balance-log").text_content()
        snap("balance-ok", target=line)
        pdf = page.request.get(base + "/statement/" + rid + ".pdf")
        assert pdf.ok
        with pymupdf.open(stream=pdf.body(), filetype="pdf") as doc:
            statement = "".join(doc[0].get_text().split())
            assert len(doc) == 1 and "하현빈" in statement and "2,896,122" in statement
            assert all(s not in statement for s in ("2,939,999", "2,996,122", "회신"))
        page.set_viewport_size({"width": 1366, "height": 768})
        page.get_by_role("link", name="명세서·발송", exact=True).click()
        page.get_by_label("하현빈 고르기").check()
        page.locator("select[name=channel]").select_option(label="이메일")
        page.get_by_label("하현빈 받는 곳").fill("demo@example.test")
        click("고른 직원 발송")
        assert "모의 발송 1건 완료" in page.locator("body").inner_text()
        page.get_by_role("link", name="발송 이력", exact=True).last.click()
        rows = page.locator("tbody tr")
        assert rows.count() == 1 and "하현빈" in rows.inner_text() and "2,896,122원" in rows.inner_text()
        snap("balance-sent", target=rows)
        data = list(csv.reader(io.StringIO(demo[0].read_text(encoding="utf-8-sig"))))
        data[0][0] = data[0][0].replace("데모카페", "가상표기상점")
        data[2][data[1].index("식대")] = "200,000(추가 5만원)"
        buf = io.StringIO()
        csv.writer(buf).writerows(data[:-1])
        page.goto(base + "/?pick=1")
        with page.expect_navigation(timeout=30000):
            page.locator(".upload-zone input[type=file]").set_input_files({
                "name": "가상표기상점_급여대장_2026-07.csv", "mimeType": "text/csv", "buffer": buf.getvalue().encode("utf-8-sig")})
        page.get_by_role("link", name="홈", exact=True).click()
        page.locator(".status-links").get_by_text("확인 필요").click()
        page.get_by_role("row").filter(has_text="하현빈").get_by_text("확인하기").click()
        gap = page.locator('.balance-line[data-target="지급:식대"]')
        assert "식대 · 숫자로 확인할 칸" in gap.inner_text()
        assert "5/6" in page.locator(".toolbar").inner_text()
        snap("balance-gap", target=gap)
        gap.locator(".cell-link").click()
        assert "200,000(추가 5만원)" in page.locator("#cell-note").inner_text()
        page.locator("#cell-note button").click()
        page.set_viewport_size({"width": 320, "height": 720})
        gap.locator("summary").click()
        gap.locator("input[name=value]").fill("200,000")
        gap.locator("input[name=reason]").fill("가상 작성처 식대 금액 회신 확인")
        snap("balance-fill", target=gap)
        with page.expect_navigation(timeout=30000):
            gap.locator("button").click()
        assert not gap.count() and "보류 → 확정" in page.locator(".flash").inner_text()
        assert "6/6" in page.locator(".toolbar").inner_text()
        assert "원본 숫자 미판독" in page.locator(".vals").inner_text()
        if errors:
            raise AssertionError(errors)
        return
    if alerts:
        page.set_viewport_size({"width": 320, "height": 700})
        page.goto(base + "/m")
        click("데모카페로 바로 체험하기")
        page.locator("#hero").get_by_text("발송 대상 확인").click()
        click("에 보내기 (예약)")
        assert "알림톡 예약" in page.locator("#hero").inner_text()
        click("다음 시연 메일 받기")
        report = page.locator(".mreport")
        assert "발송 예약을 취소" in page.locator("body").inner_text()
        assert "알림톡 예약" not in page.locator("#hero").inner_text()
        snap("alert-stop", target=report)
        other = context.new_page()
        other.goto(base + "/m")
        other.get_by_role("button", name="다음 시연 메일 받기").last.click()
        assert "평소와 다른 점 2가지" in other.locator(".mreport").inner_text()
        other.close()
        report.get_by_role("button", name="✓ 확인").click()
        assert "확인할 내용이 바뀌어" in page.locator("body").inner_text()
        assert "평소와 다른 점 2가지" in report.inner_text()
        assert all(f"미확인 첨부 {i}" in report.inner_text() for i in (1, 2))
        snap("alert-repeat", target=report)
        report.get_by_role("link", name="메일 초안 보기").click()
        assert page.locator("#mbody").input_value().count("수정본.csv") == 2
        snap("alert-ask")
        click("모의 문의 기록 남기기")
        assert page.locator(".mwait").count() == 2
        snap("alert-wait", target=page.locator(".mwait").first)
        click("답 받았어요")
        assert page.locator(".mwait").count() == 1
        click("답 받았어요")
        assert page.locator(".mwait").count() == 0
        assert "발송 대상 확인" in page.locator("#hero").inner_text()
        assert "알림톡 예약" not in page.locator("#hero").inner_text()
        snap("alert-recheck")
        if errors:
            raise AssertionError(errors)
        assert not history.exists() or not history.read_bytes()
        return
    if company:
        team = ROOT / "data" / "test_ledgers_20261214" / "엔진입력_8종"
        page.set_viewport_size({"width": 320, "height": 680})
        page.goto(base + "/m")
        click("직접 설정")
        click("파일을 직접 올릴게요")
        with page.expect_navigation(timeout=30000):
            page.locator('.mupload input[type="file"]').set_input_files(next(team.glob("06_*.xlsx")))
        link = page.get_by_role("link", name="사업장명 확인하고 계속하기")
        snap("company-start", target=link)
        link.click()
        assert not page.locator("[name=company]").input_value()
        snap("company-empty")
        page.locator(".company-preview summary").click()
        assert "이서연" in page.locator(".company-preview").inner_text()
        page.locator("[name=company]").fill("가상 푸른상점")
        page.locator("[name=source]").select_option(label="작성처 회신")
        page.get_by_role("checkbox").check()
        snap("company-checked", target=page.get_by_role("button", name="사업장명 저장하고 계속하기"))
        click("사업장명 저장하고 계속하기")
        assert "가상 푸른상점" in page.locator(".mco").first.inner_text()
        click("시연용 연락처로 채우기")
        click("시연용 번호로 채우기")
        click("좋아요")
        page.locator("#tskip0").click()
        assert "확인할 것 4명" in page.locator("#hero").inner_text()
        assert not page.locator("#hero").get_by_text("발송 대상 확인").count()
        snap("company-hold")
        page.set_viewport_size({"width": 1366, "height": 768})
        page.goto(base + "/admin")
        assert page.locator(".client-row").filter(has_text="가상 푸른상점").count() == 1
        snap("company-admin")
        assert not history.exists() or not history.read_bytes()
        if errors:
            raise AssertionError(errors)
        return
    if formula:
        team = ROOT / "data" / "test_ledgers_20261214" / "엔진입력_8종"
        page.set_viewport_size({"width": 320, "height": 720})
        page.goto(base + "/m")
        click("직접 설정")
        click("파일을 직접 올릴게요")
        with page.expect_navigation(timeout=30000):
            page.locator('.mupload input[type="file"]').set_input_files(next(team.glob("05_*.xlsx")))
        click("시연용 연락처로 채우기")
        click("시연용 번호로 채우기")
        click("좋아요")
        page.locator("#tskip0").click()
        snap("formula-home")
        assert page.locator("#hero .mhero-v").inner_text() == "금액 확인 필요"
        page.locator("#hero .mhero-top").click()
        assert "5명의 실지급액" in page.locator(".mhero").inner_text()
        assert page.locator(".mperson-net").filter(has_text="금액 확인").count() == 5
        snap("formula-person")
        page.go_back()
        card = page.locator(".moffice")
        card.locator("summary").filter(has_text="수식 결과가 없는 칸").click()
        example = card.locator(".source-item").filter(has_text="J6·Q6·R6")
        snap("formula-office", target=example)
        example.click()
        page.locator(".formula-note a").filter(has_text="실지급액 R6").click()
        assert "결과 없음" in page.locator(".orig .formula.current").inner_text()
        assert "R6" in page.locator("#cell-note").inner_text()
        snap("formula-small", target=page.locator("#cell-note"))
        page.set_viewport_size({"width": 1366, "height": 768})
        page.locator(".formula-note a").filter(has_text="지급총액 J6").click()
        snap("formula-desk", target=page.locator(".formula-note"))
        page.goto(base + "/m")
        page.locator(".moffice").get_by_role("link", name="메일 초안 보기").click()
        message = page.locator("#mbody").input_value()
        assert "J6·Q6·R6" in message and "계산 결과가 저장된 파일" in message and "=SUM" not in message
        snap("formula-message")
        assert not history.exists() or not history.read_bytes()
        if errors:
            raise AssertionError(errors)
        return
    if corrections:
        def upload(name, adjustments, moved=False, one=None):
            rows = list(csv.reader(io.StringIO(demo[0].read_text(encoding="utf-8-sig"))))
            for i, delta in adjustments:
                for column in ("식대", "세전 급여", "세후 지급액"):
                    col = rows[1].index(column)
                    for row in (rows[2+i], rows[-1]):
                        row[col] = f"{int(row[col].replace(',', '')) + delta:,}"
            if moved:
                rows[0][0] = rows[0][0].replace("2026-07-25", "2026-07-24")
                rows[2:-1] = reversed(rows[2:-1])
            if one:
                rows = rows[:3]
                if one == "additional":
                    rows[2][:2] = ["이추가", "1994-03-24"]
            buf = io.StringIO()
            csv.writer(buf).writerows(rows)
            page.locator(".mmenu > summary").click()
            with page.expect_navigation():
                page.locator('.mmenu input[name="file"]').set_input_files({
                    "name": name + ".csv", "mimeType": "text/csv", "buffer": buf.getvalue().encode("utf-8-sig")})

        page.set_viewport_size({"width": 320, "height": 720})
        page.goto(base + "/m")
        click("데모카페로 바로 체험하기")
        page.locator("#hero").get_by_text("발송 대상 확인").click()
        click("지금 보내기")
        assert len(history.read_bytes().splitlines()) == 5
        upload("첫 수정", [(0, 10000)])
        old = context.new_page()
        old.goto(base + "/m/confirm/2026-07")
        assert old.locator(".mconf-r").count() == 1
        upload("두 번째 수정", [(0, 10000), (1, 5000)])
        old.get_by_role("button", name="정정본 보내기").click()
        assert "이전 화면" in old.locator('[role="alert"]').inner_text()
        assert len(history.read_bytes().splitlines()) == 5
        old.close()
        page.locator("#hero").get_by_text("정정본 보낼 사람 확인").click()
        assert page.locator(".mconf-r").count() == 2
        assert "직전 파일과 같지만" in page.locator(".mconf").inner_text()
        snap("two-corrections")
        page.locator(".mback").click()
        upload("지급일 수정", [(0, 10000), (1, 5000)], moved=True)
        page.locator('a[href="/m/diff/2026-07"]').first.click()
        assert "2026-07-24" in page.locator("body").inner_text()
        snap("pay-date")
        page.locator(".mback").click()
        page.locator("#hero").get_by_text("정정본 보낼 사람 확인").click()
        assert page.locator(".mconf-r").count() == 5
        snap("reordered-pay-date")
        click("정정본 보내기")
        assert len(history.read_bytes().splitlines()) == 10
        assert "5명 발송 완료" in page.locator("#hero").inner_text()
        assert page.locator(".mtodo.rev").count() == 0
        snap("corrected")
        upload("한 사람만", [], one="partial")
        assert "파일 선택 필요" in page.locator("#hero").inner_text()
        assert "직원 6명의 급여" not in page.locator("body").inner_text()
        snap("scope-home")
        page.locator("#hero").get_by_text("두 파일의 직원 비교").click()
        assert "기존 파일에서만 확인한 직원 4명" in page.locator(".scope-compare").inner_text()
        assert not page.get_by_role("button", name="추가 자료로 반영").count()
        snap("scope-subset")
        page.locator(".scope-replace summary").click()
        assert not page.locator(".scope-replace input[type=checkbox]").is_checked()
        click("기존 파일 유지")
        assert "5명 발송 완료" in page.locator("#hero").inner_text()
        upload("다른 직원", [], one="additional")
        page.locator("#hero").get_by_text("두 파일의 직원 비교").click()
        page.locator(".scope-files summary").last.click()
        assert "이추가" in page.locator(".scope-files").inner_text()
        snap("scope-more", target=page.get_by_role("button", name="추가 자료로 반영"))
        page.set_viewport_size({"width": 1366, "height": 768})
        page.goto(base + "/c/데모카페/2026-07/")
        assert page.get_by_role("link", name="두 파일의 직원 비교").first.is_visible()
        page.goto(base + "/admin")
        client = page.locator(".client-row").filter(has_text="데모카페").filter(has_text="2026-07")
        assert "기존 5명과 새 파일 1명" in client.inner_text()
        snap("scope-admin", target=client)
        client.get_by_role("link", name="명단 비교").click()
        snap("scope-pc")
        click("추가 자료로 반영")
        assert "명세서 대상 6명" in page.locator(".pay-summary").inner_text()
        assert len(history.read_bytes().splitlines()) == 10
        page.set_viewport_size({"width": 320, "height": 680})
        page.goto(base + "/m")
        assert "5명 발송 완료 · 1명의 연락처" in page.locator("#hero").inner_text()
        assert "새로 확인할 내용이 없어요" not in page.locator("#hero").inner_text()
        assert page.locator("#hero").get_by_text("직원 명부 확인").count() == 1
        snap("scope-added")
        page.goto(base + "/m/confirm/2026-07")
        assert not page.get_by_role("button", name="지금 보내기").count()
        assert "번호" in page.locator("body").inner_text()
        page.get_by_role("link", name="직원 번호 고치기").click()
        assert page.locator("#rows [name=name]").first.input_value() == "이추가"
        assert page.locator("#rows .roster-row").count() == 6
        page.locator("#rows [name=phone]").first.fill("010-0000-4912")
        snap("scope-roster")
        click("저장")
        assert "이번에 보낼 명세서 1명" in page.locator(".send-preview").inner_text()
        assert page.locator(".mconf-ch").filter(has_text="지급일 2026-07-25").count() == 1
        assert page.locator(".mconf-ch").filter(has_text="지급일 2026-07-24").count() == 5
        assert "일괄 예약을 중지" in page.locator("body").inner_text()
        assert not page.locator('form input[value="reserve"]').count()
        snap("scope-one", target=page.locator(".send-preview"))
        click("지금 보내기")
        assert len(history.read_bytes().splitlines()) == 11
        assert "6명 발송 완료" in page.locator("#hero").inner_text()
        snap("scope-done")
        if errors:
            raise AssertionError(errors)
        return
    if story:
        # docs/28의 발표 순서. 메뉴·링크로 이동하고 업무 시작 탭을 유지한다.
        snap("start", "사업주는 휴대폰에서 이번 달 급여를 확인합니다.", page.locator(".owner-link"), "모바일 급여 비서")
        start = page
        page = start.context.new_page()
        page.set_viewport_size({"width": 430, "height": 910})
        page.goto(base + start.locator(".owner-link").get_attribute("href"))
        snap("story-try", "가상 명부와 7월 대장이 있는 데모카페로 시작합니다.",
             page.get_by_role("button", name="데모카페로 바로 체험하기").last, "데모카페로 바로 체험하기")
        click("데모카페로 바로 체험하기")
        assert "7,868,032원" in page.locator("#hero").inner_text()
        snap("story-7", "7월 직원 5명의 실지급액은 7,868,032원입니다.",
             page.locator("#hero").get_by_text("발송 대상 확인"), "발송 대상 확인")
        page.locator("#hero").get_by_text("발송 대상 확인").click()
        assert page.locator(".mconf-r").count() == 5
        snap("story-confirm", "직원별 금액과 연락처를 확인한 뒤 사업주가 직접 승인합니다.",
             page.get_by_role("button", name="지금 보내기"), "지금 보내기 (모의)")
        click("지금 보내기")
        snap("story-sent", "발송이 끝나면 직원이 받은 알림을 확인할 수 있습니다.",
             page.locator("#hero").get_by_text("받은 알림톡 보기"), "받은 알림톡 보기")
        page.locator("#hero").get_by_text("받은 알림톡 보기").click()
        snap("story-inbox", "한 사람의 알림에서 명세서를 열어 봅니다.",
             page.get_by_text("명세서 보기", exact=True).first, "명세서 보기")
        page.get_by_text("명세서 보기", exact=True).first.click()
        snap("story-employee", "직원이 자신의 급여 내역을 확인하는 화면입니다.", action="PC로 전환")
        page = start
        page.bring_to_front()
        snap("story-pc", "8월에는 처음 보는 수당 항목이 생겼습니다.",
             page.get_by_role("button", name="8월 · 수당 확인"), "8월 수당 확인")
        click("8월 · 수당 확인")
        snap("story-8", "경영주가 직접 결정할 내용만 먼저 봅니다.",
             page.locator(".status-links").get_by_text("확인 필요"), "확인 필요")
        page.locator(".status-links").get_by_text("확인 필요").click()
        snap("story-check", "하현빈 님의 시간외수당을 어떤 항목에 넣을지 확인합니다.",
             page.get_by_role("row").filter(has_text="하현빈").get_by_text("확인하기"), "하현빈 님 확인하기")
        page.get_by_role("row").filter(has_text="하현빈").get_by_text("확인하기").click()
        snap("story-row", "읽은 금액 옆의 위치를 눌러 급여대장 원본과 대조합니다.",
             page.get_by_text("3행 11열", exact=True), "3행 11열")
        page.get_by_text("3행 11열", exact=True).click()
        assert "167,652" in page.locator("#cell-note").inner_text()
        snap("story-source", "원본의 시간외수당은 167,652원입니다.",
             page.locator('.review-next a[href="#act"]'), "확인할 내용")
        page.locator('.review-next a[href="#act"]').click()
        assert page.locator(".stdpick input[name=rule]").is_checked()
        assert page.locator(".stdpick input[name=std]:checked").input_value() == "연장근로수당"
        snap("story-decision", "13,971원 × 8시간 × 1.5가 일치합니다. 이 열의 의미를 다음 달에도 적용합니다.",
             page.get_by_role("button", name="이 항목으로 정하기"), "이 항목으로 정하기")
        click("이 항목으로 정하기")
        assert "확정" in page.locator(".toolbar").inner_text()
        snap("story-ok", "담당자가 원본과 계산 근거를 보고 8월 내역을 확정했습니다.",
             page.get_by_text("회사 바꾸기", exact=True), "회사 바꾸기")
        page.get_by_text("회사 바꾸기", exact=True).click()
        snap("story-goto-agency", "거래처를 관리하는 대리인 화면으로 이동합니다.",
             page.locator(".agent-link"), "거래처 한눈에 보기")
        page.locator(".agent-link").click()
        snap("story-upload", "같은 회사의 9월 급여대장을 추가합니다.",
             page.get_by_role("button", name="급여대장 올리기"), "9월 대장 올리기")
        with page.expect_navigation():
            page.locator('input[type="file"]').first.set_input_files(str(demo[2]))
        assert page.locator(".client-row").filter(has_text="2026-09").get_attribute("data-status") == "ready"
        snap("story-delegation", "9월에는 같은 질문을 반복하지 않고 새 금액을 다시 검산했습니다.",
             page.get_by_role("button", name="가상 거래처 불러오기"), "가상 거래처 불러오기")
        with page.expect_navigation(timeout=30000):
            click("가상 거래처 불러오기")
        snap("story-companies", "가상 자료 15개를 더 읽고 확인할 거래처를 한곳에 모았습니다.",
             page.locator('[data-state="office"]'), "사무소 확인")
        page.locator('[data-state="office"]').click()
        snap("story-agency", "사무소 판단이 필요한 거래처만 골라 원본을 엽니다.",
             page.locator(".client-row:visible").first.get_by_role("link", name=re.compile(r"^파일 [0-9]+개$")), "자료함 열기")
        page.locator(".client-row:visible").first.get_by_role("link", name=re.compile(r"^파일 [0-9]+개$")).click()
        snap("story-files", "어떤 파일에서 읽었는지, 어떤 검산을 통과했는지 확인합니다.",
             page.get_by_role("link", name="읽은 칸과 금액 보기").first, "읽은 칸과 금액 보기")
        page.get_by_role("link", name="읽은 칸과 금액 보기").first.click()
        snap("story-office", "대리인도 직원별 금액과 원본 칸을 나란히 보며 검토합니다.", action="처음으로")
        if errors:
            raise AssertionError(errors)
        if backup:
            from pt_backup import save_and_test
            save_and_test(browser, steps, backup, shots)
        return
    snap("start")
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
    with page.expect_navigation(timeout=30000):
        click("결과 저장")
    snap("saved")
    page.set_viewport_size({"width": 320, "height": 768})
    page.locator(".bundle-path summary").click()
    snap("saved-small")
    with page.expect_download() as download:
        page.get_by_role("link", name="ZIP 내려받기").click()
    with ZipFile(download.value.path()) as z:
        assert z.testzip() is None and len(z.namelist()) == 7
        assert all(n.startswith("데모카페/2026-07/") for n in z.namelist())
        assert sum(n.endswith(".pdf") for n in z.namelist()) == 5
    page.set_viewport_size({"width": 1366, "height": 768})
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
    source = page.locator(".cell-link").filter(has_text="열").last
    source.click()
    assert page.locator(".orig .current").count() == 1
    assert source.inner_text() in page.locator("#cell-note").inner_text()
    click("읽은 값으로 돌아가기")
    assert source.evaluate("link => document.activeElement === link")
    page.locator('.review-next a[href="#act"]').click()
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
    setup = ["시연 메일함으로 시작"] if pt else ["내 메일 연결", "네이버", "시연 메일함"]
    for label in ["네, 시작", *setup, "맞아요", "나중에", "시연용 번호", "좋아요"]:
        click(label)
    page.locator("#tskip0").click()
    hero = page.locator("#hero")
    assert "7월 급여" in hero.inner_text() and "남은 직원 4명" in hero.inner_text()
    snap("mobile-home")
    if pt:
        page.set_viewport_size({"width": 320, "height": 700})
        page.locator("#saytext").fill("이번 달 얼마야?")
        with page.expect_navigation():
            page.locator("#saytext").press("Enter")
        assert page.url.endswith("/m/month/2026-07")
        assert page.locator(".mperson .ms-sent").count() == 1
        assert page.locator(".mperson .ms-pending").count() == 4
        snap("mobile-month")
        page.get_by_role("link", name="보관함에서 찾기").click()
        page.get_by_role("link", name="미발송", exact=True).click()
        assert not page.locator(".mperson .ms-sent").count()
        page.locator(".asearch input").fill("2026-07 미발송")
        with page.expect_navigation():
            click("찾기")
        assert page.locator(".mperson").count() == 4
        snap("mobile-search")
        page.locator(".asearch input").fill("2026년 7월 보낸 명세서")
        with page.expect_navigation():
            click("찾기")
        assert page.locator(".mperson").count() == 1
        page.locator(".mperson").click()
        assert "임금명세서" in page.title()
        page.set_viewport_size({"width": 360, "height": 800})
        page.goto(base + "/m")
    hero.get_by_text("발송 대상 확인").click()
    snap("mobile-confirm")
    if pt:
        click("보내기 (예약)")
        assert "알림톡 예약" in hero.locator(".mhero-s").inner_text()
        assert "남은 직원 4명" in hero.locator(".mhero-s").inner_text()
        snap("mobile-reserved")
        click("예약 취소")
        assert "예약을 취소했어요" in page.locator(".mupdates").inner_text()
        assert "남은 직원 4명" in hero.inner_text()
        hero.get_by_text("발송 대상 확인").click()
    if history:
        intact = history.read_bytes()
        try:
            history.write_bytes(intact + b'{"at":')
            page.reload()
            assert "2행" in page.get_by_role("alert").inner_text()
            assert page.get_by_role("button", name="지금 보내기").count() == 0
            snap("history-blocked")
            page.get_by_role("link", name="발송 이력 확인하기").click()
            assert "모의 발송 완료" in page.locator("tbody").inner_text()
            snap("history-partial")
            page.locator('[data-state="blocked"]').click()
            assert page.locator("#history-empty").is_visible()
            page.locator('[data-state="ok"]').click()
            page.locator("#history-find").fill("이메일")
            assert page.locator(".history-row:visible").count() == 1
            page.locator("#history-find").fill("없는사람")
            assert page.locator("#history-empty").is_visible()
        finally:
            history.write_bytes(intact)
        page.go_back()
        page.reload()
        assert "이번에 보낼 명세서 4명" in page.locator(".send-preview").inner_text()
        # 휴대폰에서 확인한 4명 중 한 명을 PC 탭에서 먼저 보낸 뒤, 이전 버튼을 누른다.
        desk = context.new_page()
        desk.goto(base + "/c/데모카페/2026-07/send")
        desk.locator(".pick:enabled").first.check()
        desk.get_by_role("button", name="고른 직원 발송").last.click()
        assert "모의 발송 1건 완료" in desk.locator("body").inner_text()
        desk.close()
        after_pc = history.read_bytes()
        click("지금 보내기")
        assert "다시 확인해 주세요" in page.get_by_role("alert").inner_text()
        assert "이번에 보낼 명세서 3명" in page.locator(".send-preview").inner_text()
        assert "남은 직원 3명" in page.locator(".mhero-k").inner_text()
        assert page.locator(".mhero-v").inner_text() in page.locator(".send-preview").inner_text()
        assert page.locator(".mconf-r.sent-receipt").count() == 2
        assert page.locator(".mconf-r").first.inner_text().endswith("보낼 예정")
        assert history.read_bytes() == after_pc
        snap("mobile-reconfirm")
    click("지금 보내기")
    assert "발송 완료" in page.locator("body").inner_text()
    if history:
        assert len(history.read_bytes().splitlines()) == 5
    page.goto(base + "/m?p=2026-07")
    page.locator("#hero").get_by_text("받은 알림톡 보기").click()
    snap("mobile-sent")
    page.get_by_text("명세서 보기", exact=True).first.click()
    snap("employee")
    if pt:
        # 금액이 바뀌지 않은 문의 처리 알림은 명세서 한 건을 더 보낸 것으로 세지 않는다.
        page.get_by_role("link", name="이상해요 · 이의제기").click()
        page.locator("input[value=tax]").check()
        page.locator("textarea[name=text]").fill("소득세가 지난달보다 달라서 확인하고 싶어요.")
        click("이의제기 보내기")
        assert "접수번호 #1" in page.locator(".edone").inner_text()
        page.get_by_role("link", name="담당자 앱에서 이의제기 보기").click()
        assert "소득세가 지난달보다" in page.locator(".mtodo.dispute").inner_text()
        snap("mobile-dispute")
        page.get_by_role("link", name="세무사에게 메일 쓰기").click()
        assert "소득세가 지난달보다" in page.locator("#mbody").input_value()
        assert not page.locator("#mailto").count()
        snap("mobile-query")
        # 클립보드 권한이 없는 발표용 브라우저에서도 제목·본문을 모두 선택할 수 있어야 한다.
        page.evaluate("Object.defineProperty(navigator, 'clipboard', {value: undefined})")
        click("제목과 내용 복사")
        assert page.locator("#copyhint").is_visible()
        assert page.locator("#msub").input_value() in page.locator("#copytext").input_value()
        assert "소득세가 지난달보다" in page.locator("#copytext").input_value()
        page.locator("#msub").fill("시연용 문의")
        assert page.locator("#copytext").is_hidden()
        click("모의 문의 기록 남기기")
        page.locator(".mwait").get_by_role("button", name="정정 완료 · 다시 알림").click()
        page.goto(base + "/m/sent/2026-07")
        page.locator(".ekakao").filter(has_text="이의제기 #1").get_by_role("link", name="명세서 보기").click()
        assert "이의제기 #1 · 정정 완료" in page.locator(".ecard").last.inner_text()
        assert "모의 문의 기록" in page.locator(".ecard").last.inner_text()
        if history:
            assert len(history.read_bytes().splitlines()) == 5
        snap("mobile-resolved")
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
    if pt:
        page.get_by_role("link", name="이의제기", exact=True).click()
        assert "정정 완료" in page.locator(".mperson").inner_text()
        assert "이의 1" not in page.locator(".afold").last.locator("summary").inner_text()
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
        if i == 3:
            hero.locator(".mhero-top").click()
            page.locator(".mperson").filter(has_text="박나우").click()
            person = page.locator(".msource")
            assert "77,777" in person.inner_text()
            assert not any(n in person.inner_text() for n in ("하현빈", "김영우", "03.09.05"))
            snap("mobile-source")
            page.locator(".mback").click()
            assert page.url.endswith("/m/month/2026-11")
            page.locator(".mback").click()
        elif i == 4:
            assert "파일 선택 필요" in hero.inner_text()
            hero.get_by_text("두 파일의 직원 비교").click()
            assert "기존 파일에서만 확인한 직원 1명 · 테스트" in page.locator(".scope-compare").inner_text()
            page.locator(".scope-replace summary").click()
            page.locator(".scope-replace input[type=checkbox]").check()
            snap("mobile-choose-revision", target=page.locator(".scope-replace"))
            click("전체 수정본으로 교체")
            assert "11월 급여 · 5명" in hero.inner_text()
            page.locator('a[href="/m/diff/2026-11"]').first.click()
            current = page.locator(".msource").filter(has_text="윤동우")
            current.locator("summary").click()
            assert "민하석" not in current.inner_text()
            changed = current.locator("tr.chg").filter(has_text="식대")
            assert "150,000" in changed.inner_text()
            changed.scroll_into_view_if_needed()
            snap("mobile-source-change")
            page.locator(".mback").click()
    page.set_viewport_size({"width": 1366, "height": 768})
    snap("mobile-wide")
    if pt:
        assert page.locator("#mic").count() == 0
        page.goto(base + "/m/contacts")
        assert not page.locator('a[href^="tel:"],a[href^="mailto:"]').count()
        page.goto(base + "/m/settings")
        assert not page.locator('a[href^="/m/mail/"]').count()
        page.goto(base + "/admin")
        with page.expect_navigation(timeout=30000):
            click("가상 거래처 불러오기")
        assert page.locator(".client-row").count() == 26
        snap("pt-agency")
        page.set_viewport_size({"width": 360, "height": 800})
        snap("pt-agency-small")
        page.locator('[data-state="office"]').click()
        office = page.locator(".client-row:visible").first
        office.get_by_role("link", name=re.compile(r"^파일 [0-9]+개$")).click()
        snap("pt-office-files")
        page.get_by_role("link", name="읽은 칸과 금액 보기").first.click()
        snap("pt-office-review")
        page.locator(".cell-link").first.click()
        snap("pt-office-cell")
        click("읽은 값으로 돌아가기")
        page.locator(".vals details.edit summary").first.click()
        snap("pt-office-edit")
        page.goto(base + "/admin")
        pair = page.locator(".client-row").filter(has_text="말랑솔분식").first
        assert "중복 내역 대조 · 8건" in pair.inner_text()
        pair.get_by_role("link", name="대조하기").click()
        page.locator("#overlap summary").click()
        assert page.locator("#overlap a").count() == 8
        snap("pt-overlap")
        form = page.locator(".pair-form")
        form.scroll_into_view_if_needed()
        assert "4명의 생년월일이나 사번" in page.locator(".ledger").inner_text()
        snap("pt-pair")
        click("PDF 별도 보관하기")
        assert form.locator("input:invalid").count() == 1
        form.get_by_role("checkbox").check()
        click("PDF 별도 보관하기")
        assert page.locator(".pair-form").count() == 0
        assert "별도로 보관" in page.locator(".file-progress").inner_text()
        assert "새로 발송 가능 4건" in page.locator(".file-progress").inner_text()
        snap("pt-pair-done")
        page.get_by_role("link", name="읽은 칸과 금액 보기").first.click()
        hours = page.locator('.att-list a[href^="#att-"]').first
        hours.click()
        assert "근태집계" in hours.inner_text() and "근태집계" in page.locator("#cell-note").inner_text()
        assert page.locator('.orig td.current[id^="att-"]').count() == 1
        snap("pt-hours-small")
        click("읽은 값으로 돌아가기")
        assert hours.evaluate("link => document.activeElement === link")
        page.set_viewport_size({"width": 1366, "height": 900})
        hours.click()
        snap("pt-hours")
        page.goto(base + "/admin")
        csv_month = page.locator('.client-row[data-files*="payroll_export_"]').filter(has_text="2026-10")
        csv_month.get_by_role("link", name="파일 1개", exact=True).click()
        page.get_by_role("link", name="읽은 칸과 금액 보기").first.click()
        origin = page.locator(".context-proof .cell-link")
        assert origin.count() == 2
        origin.first.click()
        assert page.locator(".orig td.current").inner_text() == "202610"
        assert "귀속월" in page.locator("#cell-note").inner_text()
        snap("pt-month-proof")
        page.set_viewport_size({"width": 360, "height": 800})
        origin.last.click()
        assert "지급일" in page.locator("#cell-note").inner_text()
        assert page.locator(".orig td.current").inner_text()
        snap("pt-date-proof")
        page.set_viewport_size({"width": 1366, "height": 900})
        team = ROOT / "data" / "test_ledgers_20261214" / "엔진입력_8종"
        if team.is_dir():
            page.goto(base + "/admin")
            with page.expect_navigation(timeout=30000):
                page.locator('input[type="file"]').first.set_input_files(next(team.glob("02_*.xlsx")))
            page.goto(base + "/admin")
            page.locator(".client-row").filter(has_text="(주)서초디자인랩").get_by_role(
                "link", name="파일 1개", exact=True).click()
            page.get_by_role("link", name="읽은 칸과 금액 보기").first.click()
            assert not any(text in page.locator(".orig").inner_text() for text in ("880415-1", "110-382-****12"))
            for k, v in [("국민연금", "195,750"), ("건강보험", "154,210")]:
                page.locator(f'.vals a[data-item="{k} · {v}원"]').click()
                assert page.locator(".orig td.current").inner_text() == "195,750 / 154,210"
                assert f"{k} · {v}원" in page.locator("#cell-note").inner_text()
                snap("pt-paired-" + ("pension" if k == "국민연금" else "insurance"))
                page.get_by_role("button", name="읽은 값으로 돌아가기").click()
                assert page.locator(".vals a:focus").get_attribute("data-item") == f"{k} · {v}원"
                page.set_viewport_size({"width": 360, "height": 800})
            page.set_viewport_size({"width": 1366, "height": 900})
            import pymupdf
            pdf = next(team.glob("07_*.pdf"))
            with pymupdf.open(pdf) as original, pymupdf.open() as partial:
                partial.insert_pdf(original, from_page=0, to_page=0)
                short = {"name": "가상_마지막쪽누락.pdf", "mimeType": "application/pdf", "buffer": partial.tobytes()}
            page.goto(base + "/admin")
            with page.expect_navigation(timeout=30000):
                page.locator('input[type="file"]').first.set_input_files(short)
            assert "PDF에 적힌 쪽 번호와 파일의 실제 페이지가 다름" in page.locator("body").inner_text()
            snap("pt-short-pdf")
            with page.expect_navigation(timeout=30000):
                page.locator('input[type="file"]').first.set_input_files(pdf)
            page.goto(base + "/admin")
            page.locator(".client-row").filter(has_text="(주)대한해운물류").get_by_role(
                "link", name="파일 1개", exact=True).click()
            assert "총 2쪽에서 8명의" in page.locator(".reading-grid").inner_text()
            page.get_by_role("link", name="파일 상세", exact=True).click()
            page.locator("tr").filter(has_text="박은빈").get_by_role("link", name="검토·수정").click()
            page.locator('.vals a[data-item^="건강보험"]').click()
            assert "p2 8행" in page.locator("#cell-note").inner_text()
            chosen = page.locator(".orig td.current .cv")
            assert len(chosen.inner_text().splitlines()) == 2
            assert chosen.evaluate("el => el.scrollWidth <= el.clientWidth + 1")
            assert "김병철" not in page.locator(".orig").inner_text()
            snap("pt-second-pdf")
            page.goto(base + "/admin")
            with page.expect_navigation(timeout=30000):
                page.locator('input[type="file"]').first.set_input_files(next(team.glob("08_*.xlsx")))
            page.goto(base + "/admin")
            page.locator(".client-row").filter(has_text="(주)넥스트코어솔루션즈").get_by_role(
                "link", name="파일 1개", exact=True).click()
            assert "2명 · 3개 항목" in page.locator("body").inner_text()
            assert "24행은 숨긴 행" in page.locator("body").inner_text()
            snap("pt-blocks")
            source_files = page.url
            page.get_by_role("link", name="파일 상세", exact=True).click()
            assert page.locator("input.pick:enabled").count() == 0
            page.locator("tr").filter(has_text="오나라").get_by_role("link", name="검토·수정").click()
            assert "100,000원 다름" in page.locator("body").inner_text()
            assert "TEST-999" not in page.locator(".orig").inner_text()
            page.locator(".checks-line").scroll_into_view_if_needed()
            snap("pt-block-error")
            page.goto(source_files)
            page.get_by_role("link", name="정우성 · NC-208 · 2개 항목").click()
            assert page.url.endswith("#notice-diff")
            evidence = page.locator(".notice-diff")
            assert "91,280" in evidence.inner_text() and "71,910" in evidence.inner_text()
            evidence.scroll_into_view_if_needed()
            snap("pt-notice")
            page.set_viewport_size({"width": 360, "height": 800})
            evidence.scroll_into_view_if_needed()
            assert evidence.locator("tbody td:first-child").first.bounding_box()["height"] < 40
            assert evidence.evaluate("el => el.parentElement.scrollWidth <= el.parentElement.clientWidth + 1")
            snap("pt-notice-small")
            page.set_viewport_size({"width": 1366, "height": 900})
        page.goto(base + "/admin")
        name = "봄/가을 #1 & 공방"
        pair = [{"name": f"본점{m}.csv", "mimeType": "text/csv",
                 "buffer": path.read_text(encoding="utf-8-sig").replace("데모카페 급여대장 (귀속", f"회사명: {name} 귀속").encode("utf-8-sig")}
                for m, path in enumerate(demo[:2], 7)]
        with page.expect_navigation(timeout=30000):
            page.locator('input[type="file"]').first.set_input_files(pair)
        page.goto(base + "/admin")
        office_rows = page.locator(".client-row").filter(has_text=name)
        assert office_rows.count() == 2
        office_rows.filter(has_text="2026-08").get_by_role("link", name=name, exact=True).click()
        assert page.locator("#period").input_value() == "2026-08"
        with page.expect_navigation():
            page.locator("#period").select_option("2026-07")
        assert page.locator(".co b").inner_text() == name
        assert page.locator("#period").input_value() == "2026-07"
        with page.expect_navigation(wait_until="load"):
            page.get_by_role("link", name="명세서·발송", exact=True).click()
        assert page.locator("h1").inner_text() == f"명세서·발송 {name} · 2026-07"
        assert page.locator(".pick:enabled").count() == 5, page.locator("main").inner_text()[:600]
        snap("pt-switch-company")
        page.goto(base + "/admin")
        page.locator(".client-row").filter(has_text="책여울").first.locator("a").first.click()
        page.set_viewport_size({"width": 360, "height": 800})
        page.locator(".warnbox").scroll_into_view_if_needed()
        snap("pt-draft")
        click("사무소에 확정본 요청")
        assert "요청했어요" in page.locator(".warnbox").inner_text()
        assert not page.get_by_role("button", name="사무소에 확정본 요청").count()
        page.locator('.warnbox input[name="reason"]').fill("가상 세무사 회신 확인")
        click("세무사 확정본 맞아요")
        assert "발송 잠금을 풀었고" in page.get_by_role("status").inner_text()
        assert not page.locator(".warnbox").count()
        snap("pt-draft-confirmed")
        page.set_viewport_size({"width": 1366, "height": 768})
        page.goto(base + "/?pick=1")
        page.get_by_role("link", name="판독 방식 비교").click()
        assert page.get_by_role("link", name="업무 시작").is_visible()
        assert not page.locator(".company-tabs").count()
        assert page.get_by_text("검산 5/5").count() == 3
        snap("pt-lab")
        page.get_by_role("link", name="실지급액에 10만 원 더하기").click()
        for i, address in enumerate(("F8", "O3", "B17", "I6")):
            page.locator(".lab-cases a").nth(i).click()
            assert page.get_by_text("검산 4/5").count() == 3
            assert address + "에서 100,000원 차이" in page.locator(".lab h2").inner_text()
            assert "2,996,122" in page.locator(".mismatch").inner_text()
            if i == 0:
                snap("pt-lab-error")
            if i == 1:
                page.locator(".lab-methods a").nth(1).click()
                page.locator(".lab-items summary").click()
                assert "P01 → 기본급" in page.locator(".lab-items").inner_text()
                snap("pt-lab-codes", target=page.locator(".lab-items"))
            if i == 2:
                page.set_viewport_size({"width": 320, "height": 640})
                page.locator(".lab-methods a").nth(2).click()
                assert "ReAct" in page.locator(".lab-caption").inner_text()
                snap("pt-lab-small", target=page.locator(".lab-equation"))
        with page.expect_download() as downloaded:
            page.locator(".lab-actions [download]").click()
        assert "오류예시" in downloaded.value.suggested_filename
        page.locator(".lab-staff a").last.click()
        assert "계산과 실지급액이 일치" in page.locator(".lab h2").inner_text()
        page.get_by_role("link", name="원래 금액 복원").click()
        assert page.get_by_text("검산 5/5").count() == 3
        snap("pt-lab-restored")
        page.set_viewport_size({"width": 1366, "height": 768})
        if team.is_dir():
            # 이 세션은 TemporaryDirectory에서만 실행. PC에 올린 08을 휴대폰에서도 그대로 연다.
            page.goto(base + "/m")
            page.locator(".mmenu > summary").click()
            page.locator(".mreset > summary").click()
            click("네, 지우고 처음부터")
            click("직접 설정")
            click("파일을 직접 올릴게요")
            with page.expect_navigation(timeout=30000):
                page.locator('.mupload input[type="file"]').set_input_files(next(team.glob("08_*.xlsx")))
            click("시연용 연락처로 채우기")
            click("시연용 번호로 채우기")
            click("좋아요")
            page.locator("#tskip0").click()
            page.set_viewport_size({"width": 320, "height": 720})
            card = page.locator(".moffice")
            assert "사무소에 확인할 6가지" in card.inner_text()
            assert "12월 급여 · 11명" in page.locator("#hero").inner_text()
            card.scroll_into_view_if_needed()
            snap("office-six")
            page.locator(".mref summary").click()
            assert "68,100원 / 고지 0원" in page.locator(".mref").inner_text()
            page.locator(".mref").scroll_into_view_if_needed()
            snap("office-ref")
            page.locator(".mref summary").click()
            card.locator("summary").first.click()
            assert "100,000원 차이" in card.inner_text()
            card.locator(".source-item").filter(has_text="L46").click()
            assert "100,000원 다름" in page.locator("body").inner_text()
            page.go_back()
            page.locator(".moffice").get_by_role("link", name="메일 초안 보기").click()
            assert "확정본인지" in page.locator("#mbody").input_value()
            assert "190,000×14일" in page.locator("#mbody").input_value()
            assert not page.locator("#mailto").count()
            page.locator("#msub").fill("12월 확인 부탁드립니다")
            snap("office-draft")
            click("모의 문의 기록 남기기")
            waiting = page.locator(".mwait").filter(has_text="급여대장 문의 6가지")
            assert waiting.count() == 1
            waiting.scroll_into_view_if_needed()
            snap("office-wait")
            waiting.get_by_role("link", name="문의 기록 보기").click()
            assert page.locator("#msub").input_value() == "12월 확인 부탁드립니다"
            assert not page.locator("#msub").is_editable()
            page.get_by_role("link", name="답변 대기로 돌아가기").click()
            waiting.get_by_role("link", name="답변 확인·직원별 검토").click()
            assert "오나라" in page.locator("body").inner_text()
            assert page.locator(".check-box").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
            page.locator("#check-find").fill("오나 라")
            assert page.locator(".check-row:visible").count() == 1
            assert "지급 합계 차이 100,000원" in page.locator(".check-row:visible summary").inner_text()
            page.locator(".check-row:visible summary").click()
            assert "100,000원 다름" in page.locator(".check-row:visible").inner_text()
            page.locator(".check-row:visible summary").click()
            page.locator(".check-row:visible").scroll_into_view_if_needed()
            snap("office-follow-up")
            page.locator("#check-find").fill("NC-208")
            assert "정우성" in page.locator(".check-row:visible").inner_text()
            page.locator("#check-find").fill("미등록직원")
            assert page.locator("#check-empty").is_visible()
            page.locator("#check-find").fill("")
            # D55·D59는 일당 × 근무일 수로 적혀 검산 대기 중이다. 오나라만 실제 지급 합계가 다르다.
            page.locator(".check-select select").select_option(label="지급 합계 차이 · 1명")
            page.locator(".check-select button").click()
            rows = page.locator(".check-row:visible")
            assert rows.count() == 1 and "오나라" in rows.inner_text()
            page.locator(".check-select select").select_option(label="숫자가 아닌 금액 칸 · 2명")
            page.locator(".check-select button").click()
            assert rows.count() == 2
            for name, cell, raw in (("김종국", "D55", "190,000×14일"), ("전소민", "D59", "140,000×6일")):
                record = rows.filter(has_text=name)
                record.locator("summary").click()
                assert cell in record.inner_text() and raw in record.inner_text()
            page.locator(".check-select select").select_option(value="")
            page.locator(".check-select button").click()
            page.set_viewport_size({"width": 1366, "height": 768})
            assert page.locator(".check-row:visible").count() == 12
            snap("office-desktop")
    if errors:
        raise AssertionError(errors)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--shots", type=Path)
    parser.add_argument("--channel", default="chrome")
    parser.add_argument("--pt", action="store_true", help="PT 전용 실행기와 가상 거래처까지 확인")
    parser.add_argument("--story", action="store_true", help="발표 문서의 순서대로 PT 모드 검사")
    parser.add_argument("--backup", action="store_true", help="실제 화면으로 오프라인 시연 HTML 만들기")
    parser.add_argument("--corrections", action="store_true", help="연속 세 번의 수정본과 오래 열린 정정 확인 화면 검사")
    parser.add_argument("--formula", action="store_true", help="계산 결과가 없는 한영 혼용 대장과 사무소 문의 확인")
    parser.add_argument("--company", action="store_true", help="사업장명이 없는 06번 가상 급여대장 초기 설정")
    parser.add_argument("--alerts", action="store_true", help="예약 후 같은 이름의 미확인 첨부 두 건과 이전 탭 검사")
    parser.add_argument("--balance", action="store_true", help="잘못 적힌 총액을 두 차례 수정한 뒤 직원 PDF와 모의 발송 이력 검사")
    parser.add_argument("--contacts", action="store_true", help="명부와 직접 입력한 중복 수신처, 이전 PC 발송 이력 확인")
    parser.add_argument("--agency", action="store_true", help="대리인용 사무소 확인 7건과 거래처 전체 보류 31건 순회")
    parser.add_argument("--roster", action="store_true", help="PC 명부 대조와 중복 수신처, 4명 모의 발송 및 남은 1명 확인")
    args = parser.parse_args()
    args.story = args.story or args.backup
    scenarios = (args.story, args.corrections, args.formula, args.company, args.alerts, args.balance, args.contacts,
                 args.agency, args.roster)
    if sum(scenarios) > 1:
        parser.error("각 시연 시험은 따로 실행하세요.")
    args.pt = args.pt or any(scenarios)
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        os.environ.update(JOBER_OUTPUT_DIR=tmp, JOBER_MAIL_POLL_MIN="0", JOBER_LLM="0", JOBER_AI_HEADERS="0")
        sys.path.insert(0, str(ROOT / "app"))
        if args.pt:
            from pt import prepare
            run = prepare(Path(tmp))
            if args.alerts:
                incoming = Path(tmp) / "가상_급여_2026-07_수정본.csv"
                incoming.write_text("가상 자료,내용 확인 필요\n", encoding="utf-8-sig")
                files = [run._mobile.demo_files()[0], str(incoming), str(incoming)]
                run._mobile.demo_files = lambda: files
        else:
            import run
        server = make_server("127.0.0.1", 0, run.app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        browser = pw.chromium.launch(channel=args.channel)
        try:
            history = Path(tmp) / "send_log.jsonl"
            assert history.resolve() == Path(run.SEND_LOG).resolve()
            backup = ROOT / "outputs" / "final" / "PT_오프라인_시연.html" if args.backup else None
            check(browser, f"http://127.0.0.1:{server.server_port}", args.shots, args.pt, args.story, history, backup,
                  corrections=args.corrections, formula=args.formula, company=args.company, alerts=args.alerts,
                  balance=args.balance, contacts=args.contacts, agency=args.agency, roster=args.roster)
        finally:
            browser.close()
            server.shutdown()
            thread.join()
            server.server_close()


if __name__ == "__main__":
    main()
