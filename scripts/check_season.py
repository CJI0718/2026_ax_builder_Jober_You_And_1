"""2027년 1~6월 대본을 빈 임시 폴더에서 실행해 화면과 실제 모의 발송 이력을 함께 점검한다."""
from __future__ import annotations

import argparse
import logging
from pathlib import Path
import tempfile
import threading

from playwright.sync_api import sync_playwright
from werkzeug.serving import make_server

from pt import ROOT, prepare, require
from pt_backup import step, save_and_test

CHAPTERS = [("season-start", "1~2월 준비"), ("mar", "3~4월 검토"), ("may-review", "5~6월 정정")]
BACKUP = "PT_2027_오프라인_시연.html"


def rehearse(browser, base, run, width, shots, backup):
    errors, steps = [], []
    ctx = browser.new_context(viewport={"width": width, "height": 768 if width > 800 else 844},
                              locale="ko-KR", reduced_motion="reduce")
    ctx.set_default_timeout(5000)
    ctx.on("pageerror", lambda e: errors.append(str(e)))
    ctx.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
    ctx.on("response", lambda r: errors.append((r.status, r.url)) if r.status >= 400 else None)
    ctx.on("dialog", lambda d: d.accept())

    def keep_local(route):
        if route.request.url.startswith(base + "/"):
            return route.continue_()
        errors.append(("외부 요청", route.request.url))
        route.abort()

    ctx.route("**/*", keep_local)
    p = ctx.new_page()
    hero = p.locator("#hero")
    more = p.locator(".mdemo-next button")
    month = 1

    def btn(label):
        return p.get_by_role("button", name=label).last

    def link(label):
        return p.get_by_role("link", name=label).last

    def show(key, text, target, action, *, tap=True):
        p.evaluate("document.fonts.ready")
        target.scroll_into_view_if_needed()
        require(p.evaluate("""() => document.documentElement.scrollWidth <= innerWidth + 1 &&
            [...document.querySelectorAll('main.mhome, main.mchat, .mcols, .mcol-main, .mtodo, .ekakao')]
              .every(e=>e.scrollWidth <= e.clientWidth + 1)"""), key + " 가로 넘침")
        if p.locator(".mcols").count():
            cols = p.locator(".mcols").evaluate("e=>getComputedStyle(e).display")
            require((cols == "grid") == (width >= 1100), key + " 화면 분할")
        require(not errors, f"{key} 브라우저 오류 {errors[:2]}")
        png = p.screenshot(path=shots / f"{len(steps)+1:02d}-{key}.png" if shots else None,
                           animations="disabled") if shots or backup else b""
        item = step(p, png, key, text, target if tap else None, action)
        item["heading"] = f"2027년 {month}월\n" + {
            1: "첫 명세서 발송", 2: "처음 보는 수당", 3: "5천 원의 차이", 4: "김영우가 두 명",
            5: "사라진 식대", 6: "직원이 아닌 행"}[month]
        steps.append(item)
        print(key, flush=True)
        if tap:
            target.click()

    def confirm(key, n, correction=False, ready=False):
        if not ready:
            label = "정정본 보낼 사람 확인" if correction else "발송 대상 확인"
            show(key + "-review", f"{month}월 명세서를 받을 {n}명의 연락처를 확인합니다.",
                 hero.get_by_text(label), label)
        pending = p.locator(".mconf-r:not(.sent-receipt)")
        require(pending.count() == n, f"{key} 대상 {n}명")
        if correction:
            require("윤동우" in pending.inner_text(), "윤동우만 정정")
        before = len(run.read_log())
        label = "정정본 보내기" if correction else "지금 보내기"
        show(key + "-send", "윤동우 한 명에게만 정정 안내를 보냅니다." if correction
             else f"담당자가 승인하면 {n}명에게 모의 알림톡이 발급됩니다.", btn(label), label)
        require(len(run.read_log()) == before + n, key + " 발송 이력")

    try:
        p.goto(base + "/m")
        show("season-start", "가상 급여대장과 직원 명부로 데모카페를 시작합니다.",
             btn("데모카페로 바로 체험하기"), "데모카페 체험")
        require("7,868,032" in hero.inner_text(), "1월 합계")
        confirm("jan", 5)
        old = ctx.new_page()
        old.goto(base + "/m")
        show("jan", "1월 직원 5명에게 발송을 마쳤습니다.", more, "2월 메일 받기")
        old.locator(".mdemo-next button").click()
        require("이미 처리" in old.locator("body").inner_text() and run._mobile.M().data["demo_next"] == 2,
                "다른 탭의 같은 버튼으로 3월까지 넘어가면 안 됨")
        old.close()
        month = 2
        show("feb", "처음 본 시간외수당을 연장근로수당으로 분류합니다.",
             btn("다음 달부터 자동"), "다음 달부터 자동")
        confirm("feb", 5)
        show("feb-done", "수당 분류를 기억해도 매달 금액은 다시 검산합니다.", more, "3월 메일 받기")
        month = 3
        card = p.locator(".mtodo").filter(has_text="박나우").first
        require(all(v in card.inner_text() for v in ("1,497,350", "1,502,350", "5,000원 더 많아요")), "3월 검산 근거")
        show("mar", "박나우의 실지급액이 계산값보다 5,000원 많아 발송을 보류합니다.",
             card.get_by_role("link", name="사무소에 물어보기"), "사무소에 물어보기")
        require("박나우" in p.locator("#mbody").input_value(), "3월 대상")
        show("mar-draft", "작성처에 보낼 문의 내용과 원본 위치를 확인합니다.",
             btn("모의 문의 기록 남기기"), "문의 기록 남기기")
        show("mar-wait", "문의 기록만으로는 보류가 풀리지 않습니다.", more, "3월 수정본 받기")
        require("박나우 님 건은 수정본에서 해결" in p.locator("body").inner_text(), "3월 수정본 대조")
        confirm("mar", 5)
        show("mar-done", "수정본을 검산하고 직원 5명에게 보냈습니다.", more, "4월 메일 받기")
        month = 4
        require("동명이인" in p.locator(".mreport").inner_text(), "동명이인 경고")
        show("apr", "신입 정다온과 기존 직원과 이름이 같은 김영우를 확인합니다.", btn("✓ 확인"), "변동 확인")
        show("apr-roster", "아직 번호가 없는 두 사람을 명부에서 확인합니다.",
             hero.get_by_text("직원 명부 확인"), "직원 명부 확인")
        show("apr-fill", "생년월일로 두 김영우를 구분하고 신입에게 가상 번호를 붙입니다.",
             p.locator("#fill-new"), "시연용 번호 채우기")
        phones = p.locator('#rf input[name="phone"]').evaluate_all("els=>els.map(e=>e.value).filter(Boolean)")
        require(len(set(phones)) == len(phones) == 7, "4월 서로 다른 번호 7개")
        show("apr-save", "기존 5명은 그대로 두고 신입 2명의 번호를 저장합니다.",
             p.locator("#rf button.dark"), "명부 저장")
        confirm("apr", 7, ready=True)
        show("apr-done", "같은 이름으로 두 사람에게 보낸 결과를 비교합니다.",
             hero.get_by_text("받은 알림톡 보기"), "알림톡 보기")
        p.locator("#recipient").fill("없는이름")
        require(p.locator("#no-results").is_visible(), "검색 결과 없음")
        p.locator("#recipient").fill("0007")
        require(p.locator(".ekakao-to:visible").count() == 1, "끝번호 검색")
        p.locator("#recipient").fill("김영우")
        kim = p.locator(".ekakao-to:visible").all_inner_texts()
        require(len(kim) == len(set(kim)) == 2 and all("****" in s for s in kim), "동명이인 수신자 구분")
        show("apr-inbox", "동명이인의 알림톡에 서로 다른 번호 끝자리가 표시됩니다.",
             link("비서로 돌아가기"), "비서로 돌아가기")
        show("apr-back", "가게 직원은 이제 7명입니다.", more, "5월 메일 받기")
        month = 5
        require("9,879,422" in hero.inner_text(), "5월 수정 전")
        # 담당자가 선택하면 원본을 대조할 수 있다. 이 절차는 대본의 이의제기나 승인 상태를 바꾸지 않는다.
        for address in ("/m/month/2027-05", "/c/데모카페/2027-05/"):
            extra = ctx.new_page()
            extra.goto(base + address)
            box = extra.locator("#month-compare")
            box.locator("summary").click()
            require("윤동우 · 식대" in box.inner_text() and "100,000원" in box.inner_text(), "반복 지급 항목 비교")
            require(box.evaluate("""e => [e, ...e.querySelectorAll('*')].every(
                n=>!n.clientWidth || n.scrollWidth <= n.clientWidth + 2)"""), "월 비교 가로 넘침")
            if shots:
                box.screenshot(path=shots / ("compare-mobile.png" if "/m/" in address else "compare-pc.png"))
            box.get_by_text("4월 원본").click()
            require("윤동우" in extra.locator("body").inner_text(), "전월 원본")
            extra.close()
        confirm("may", 7)
        show("may-inbox", "5월 합계는 맞지만 윤동우의 식대가 빠져 있습니다.",
             hero.get_by_text("받은 알림톡 보기"), "알림톡 보기")
        p.locator("#recipient").fill("윤동우")
        show("may-notice", "윤동우가 알림톡에서 회사에 직접 문의합니다.",
             p.locator(".ekakao").filter(has_text="윤동우").get_by_role("link", name="이상해요 · 이의제기"),
             "이상해요 · 이의제기")
        p.locator("input[value=pay]").check()
        p.locator("textarea[name=text]").fill("5월 식대 10만원이 빠졌어요.")
        show("may-dispute", "빠진 항목과 금액을 회사 담당자에게만 알립니다.", btn("이의제기 보내기"), "이의제기 보내기")
        require("접수번호 #1" in p.locator(".edone").inner_text(), "직원 접수")
        show("may-owner", "담당자가 접수한 이의제기를 확인합니다.", link("담당자 앱에서 이의제기 보기"), "담당자 화면")
        show("may-request", "담당자가 세무사에게 물어볼지 결정합니다.", link("세무사에게 메일 쓰기"), "메일 초안 보기")
        require("식대 이번 달 없음 (지난달 100,000원)" in p.locator("#mbody").input_value(), "전월과 대조")
        show("may-mail", "지난달 식대 100,000원과 이번 달 내역을 비교합니다.",
             btn("모의 문의 기록 남기기"), "문의 기록 남기기")
        show("may-wait", "가상 세무사로부터 식대를 반영한 수정본을 받습니다.", more, "5월 수정본 받기")
        require("9,979,422" in hero.inner_text() and "식대 0원 → 100,000원" in p.locator("body").inner_text(),
                "5월 수정본")
        confirm("may-fix", 1, correction=True)
        require(run._mobile.M().data["disputes"][-1]["status"] == "정정 완료", "정정 완료")
        show("may-done", "변경 없는 6명에게는 중복 발송하지 않았습니다.", more, "6월 메일 받기")
        month = 6
        show("jun", "‘테스트’ 행에 직원 식별 정보가 없어 작성처에 확인합니다.",
             p.locator('.mtodo a[href*="/m/ask/2027-06/"]').first, "메일 초안 보기")
        require("테스트" in p.locator("#mbody").input_value(), "6월 문의")
        show("jun-mail", "임의로 행을 지우지 않고 확인 요청을 기록합니다.", btn("모의 문의 기록 남기기"), "문의 기록 남기기")
        show("jun-wait", "‘테스트’ 행을 뺀 수정본을 받아 다시 검산합니다.", more, "6월 수정본 받기")
        confirm("jun", 7)
        show("end", "6개월 동안 명세서 36건과 정정본 1건을 모의 발송했습니다.",
             hero.get_by_text("받은 알림톡 보기"), "처음부터 다시", tap=False)
        mst = run._mobile.M()
        require({k: v["n"] for k, v in mst.data["sent"].items()} ==
                {f"2027-{m:02d}": 5 if m <= 3 else 7 for m in range(1, 7)}, "6개월 발송 인원")
        require(not run._mobile.todos(mst) and not run._mobile.waiting(mst), "미완료 업무")
        require(len(run.read_log()) == 37 and not errors, "발송 건수 또는 브라우저 오류")
    except Exception:
        print(p.url, p.locator("body").inner_text()[:1100], errors[:3], flush=True)
        if shots:
            p.screenshot(path=shots / "error.png")
        raise
    finally:
        ctx.close()
    print(f"PASS  {width}px · {len(steps)}단계 · 명세서 36건, 정정 1건, 외부 요청 없음")
    if backup:
        save_and_test(browser, steps, ROOT / "outputs" / "final" / BACKUP, shots, CHAPTERS)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--width", type=int, default=390)
    ap.add_argument("--channel", choices=["chrome", "msedge"], default="chrome")
    ap.add_argument("--shots", type=Path)
    ap.add_argument("--backup", action="store_true")
    args = ap.parse_args()
    if args.shots:
        args.shots.mkdir(exist_ok=True, parents=True)
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        run = prepare(Path(tmp), final=True)
        with make_server("127.0.0.1", 0, run.app) as host:
            thread = threading.Thread(target=host.serve_forever, daemon=True)
            thread.start()
            try:
                browser = pw.chromium.launch(channel=args.channel)
                rehearse(browser, f"http://127.0.0.1:{host.server_port}", run, args.width, args.shots, args.backup)
                browser.close()
            finally:
                host.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
