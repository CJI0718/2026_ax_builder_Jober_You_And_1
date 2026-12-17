"""합성 대장 한 파일의 PC 업로드·휴대폰 대조·개별 확인을 격리한 브라우저에서 검사한다."""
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
from scripts.bench_complex import generate
from jober_payroll.review import source_span


def rehearse(browser, base, run, mobile, sample, shots):
    page = browser.new_page(viewport={"width": 1366, "height": 840})
    long_pdf = sample.kind == "pdf-lastpage"
    page.set_default_timeout(20000 if long_pdf else 7000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("response", lambda r: errors.append((r.status, r.url)) if r.status >= 400 else None)
    page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base+"/") else route.abort())

    def capture(label):
        page.wait_for_load_state("load")
        assert page.evaluate("""[...document.querySelectorAll('link[rel="stylesheet"]')].every(link => link.sheet)"""), label
        page.evaluate("document.fonts.ready")
        width = page.viewport_size["width"]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), (label, width)
        if shots:
            page.screenshot(path=shots / f"{sample.kind}-{label}-{width}.png")

    page.goto(base+"/admin")
    with page.expect_file_chooser() as fc:
        page.locator("form[data-upload] button").first.click()
    fc.value.set_files(sample.path)
    page.get_by_text("가상카페", exact=True).first.wait_for()
    key, result = next(iter(run.STATE["results"].items()))
    people = result.records
    assert len(people) == len(sample.data.rows)
    wp, period = "가상카페", sample.data.period
    outside = []
    if sample.kind.endswith("-employer"):
        wp = "가상제과"
        outside = [r for r in people if r.workplace != wp]
        people = [r for r in people if r.workplace == wp]
        assert people and outside and all(r.status.value == "보류" for r in outside)
    strike = sample.kind.endswith("-strike")
    pending = [r for r in people if r.status.value == "보류"]
    reasons = 2 if sample.kind.endswith(("-twoline-employer", "-afterpipe-employer", "-stacked-employer")) else 1
    assert len(pending) == (1 if strike else len(people))
    check = base+f"/c/{wp}/{period}/check"
    m = mobile.M()
    m.profile.update(company=wp, office="시연사무소", office_addr="office@example.test")
    m.set_stage("ready")
    with run.app.test_request_context("/m"):
        mobile.review_period(m, wp, period)
    m.save()
    rows = page.locator("tr.check-row")
    capture("agency")
    page.goto(check)
    assert rows.count() == len(people)
    if outside:
        listing = " ".join(rows.all_inner_texts())
        assert not any(r.employee.name in listing for r in outside)
    capture("list")
    page.get_by_text("이름순 보기").click()
    expected = sorted(people, key=lambda r: (r.status.value != "보류", r.employee.name))
    assert [r.inner_text() for r in rows.locator("td:nth-child(2) b").all()] == [r.employee.name for r in expected]
    page.get_by_text("원본순 보기").click()
    for i, r in enumerate(pending):
        assert source_span(r) and source_span(r) in rows.nth(i).inner_text()
    selected = len(pending)-1 if long_pdf or sample.kind.endswith(("-nested", "-pipe", "-strike", "-rotate")) else 1
    who = pending[selected]
    others = [r for r in people if r is not who and (not long_pdf or r.employee.name != who.employee.name)]
    if sample.kind == "pdf-pagebreak":
        assert source_span(who) == "1쪽 6행~2쪽 1행"
    page.locator("#check-find").fill(who.employee.name)
    if long_pdf:
        assert "5쪽 1행" in source_span(who)
        assert page.locator(".check-row:visible").count() == 7
        page.locator("#check-find").fill(who.employee.name+" 5쪽")
        capture("search")
    assert page.locator(".check-row:visible").count() == 1
    page.locator(".span-ref:visible").click()
    assert source_span(who) in page.locator("h4").all_inner_texts()[0] or page.get_by_text(
        "원본 "+source_span(who), exact=False).count()
    original = page.locator("table.orig").first.inner_text()
    if outside:
        assert page.locator(".context-proof").get_attribute("open") is not None
        proof = page.locator(".context-proof").inner_text()
        assert wp in proof
        if sample.kind == "pdf-moved-employer":
            assert "1쪽 6행" in proof and "1쪽 9행" in source_span(who)
        if sample.kind == "docx-employer":
            assert "문단 2행" in proof
        if sample.kind.endswith("-dateline-employer"):
            assert all(f"문단 {i}행" in proof for i in (4, 5, 6))
        assert not any(r.employee.name in original for r in outside)
    assert who.employee.name in original
    if strike:
        assert "취소선" in original and page.locator("table.orig s.cv").inner_text() == f"{who.net.value:,}"
    assert all(r.employee.name not in original for r in others)
    if long_pdf:
        assert "5쪽 1행" in original and who.employee.birth in original
    amounts = page.locator("table.vals a.cell-link").all()
    assert amounts
    for link in reversed(amounts):
        link.click()
        # 짧은 숫자가 눌렀을 때 여러 줄로 접히거나 원본 창 밖으로 밀리면 안 된다.
        assert page.locator("table.orig td.current .cv").evaluate("""node => {
            const box = node.getBoundingClientRect();
            const frame = node.closest('.origwrap').getBoundingClientRect();
            const range = document.createRange();
            range.selectNodeContents(node);
            const single = !/^[+−()0-9,.-]+$/.test(node.textContent.trim()) || range.getClientRects().length === 1;
            return single && box.left >= frame.left - 1 && box.right <= frame.right + 1;
        }"""), link.inner_text()
    assert page.locator("#cell-note").is_visible()
    capture("review")
    page2 = browser.new_page()
    page2.on("pageerror", lambda e: errors.append(str(e)))
    page2.on("response", lambda r: errors.append((r.status, r.url)) if r.status >= 400 else None)
    page2.set_default_timeout(20000 if long_pdf else 7000)
    page2.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base+"/") else route.abort())
    desk, page = page, page2
    for width in (320, 390, 768):
        page.set_viewport_size(dict(width=width, height=844))
        page.goto(base+"/m")
        if outside:
            assert not any(r.employee.name in page.locator("body").inner_text() for r in outside)
        capture("owner")
        card = page.locator(".moffice")
        groups = card.locator("details")
        assert groups.count() == reasons
        for group in groups.all():
            assert group.locator("a.source-item").count() == len(pending)
        groups.first.locator("summary").click()
        if strike:
            assert "취소선" in card.inner_text()
        capture("expanded")
        if long_pdf:
            box = card.locator(".source-search")
            field = box.locator("input")
            visible = card.locator("a.source-item:visible")
            field.fill("없는이름")
            assert visible.count() == 0 and "없어요" in box.inner_text()
            box.locator("button").click()
            assert visible.count() == 62
            field.fill(who.employee.name)
            assert visible.count() == 7
            field.fill(who.employee.name+" 5쪽")
            assert visible.count() == 1 and "전체 62건 중 1건" in box.inner_text()
            assert source_span(who) in visible.inner_text()
            box.scroll_into_view_if_needed()
            capture("search")
            visible.click()
        else:
            card.locator("a.source-item").nth(selected).click()
        source = page.locator(".msource").inner_text()
        if outside:
            assert "표마다 제목" in source and wp in source
            assert not any(r.employee.name in source for r in outside)
        assert who.employee.name in source and source_span(who) in source
        assert all(r.employee.name not in source for r in others)
        if long_pdf:
            assert f"{who.net.value:,}" in source and "5쪽 1행" in source
        assert "기본급" in source and "소득세" in source
        if strike:
            assert "취소선" in source
        capture("employee")
        page.goto(base+"/m")
        page.get_by_text("메일 초안 보기", exact=True).first.click()
        assert "/m/office/" in page.url
        capture("draft")
    forms = desk.locator("form:has(input[name=op][value=ack])")
    form = forms.first
    if reasons == 2:
        assert forms.count() == 2 and not forms.locator("input[name=scope]").count()
        assert len(set(forms.locator("input[name=code]").evaluate_all("nodes => nodes.map(n => n.value)"))) == 2
        form.locator("input[name=reason]").fill("해당 직원의 첫 번째 확인 사유 대조")
        form.locator("button").click()
        desk.wait_for_load_state("load")
        assert run.STATE["index"][who.record_id][1].status.value == "보류"
        assert forms.count() == 1
        page.goto(base+"/m")
        assert sorted(group.locator("a.source-item").count() for group in groups.all()) == [len(pending)-1, len(pending)]
        capture("partial")
    if outside or long_pdf or sample.kind in ("pdf-cards", "pdf-pagebreak", "slips") or sample.kind.endswith(("-paragraph", "-pipe", "-nested", "-rotate", "-strike")):
        assert not form.locator("input[name=scope]").count()
    form.locator("input[name=reason]").fill("원본의 직원별 지급·공제 범위 확인")
    if shots:
        form.scroll_into_view_if_needed()
        desk.screenshot(path=shots / f"{sample.kind}-confirm-1366.png")
    form.locator("button").click()
    desk.wait_for_load_state("load")
    assert run.STATE["index"][who.record_id][1].status.value == "확정"
    assert sum(r.status.value == "보류" for _, r in run.STATE["index"].values()) == len(pending)-1 + len(outside)
    if outside:
        assert all(run.STATE["index"][r.record_id][1].status.value == "보류" for r in outside)
        with run.app.test_client() as client:
            assert client.get("/m/row/" + outside[0].record_id).status_code == 404
    page.set_viewport_size(dict(width=390, height=844))
    page.goto(base+"/m")
    if len(pending) > 1:
        page.locator(".moffice summary").first.click()
        assert groups.count() == reasons
    else:
        # 마지막 직원까지 확인했으면 문의 그룹 전체가 사라진다.
        assert not card.count() and not groups.count()
    for group in groups.all():
        assert group.locator("a.source-item").count() == len(pending)-1
    if long_pdf:
        assert page.locator(".moffice a.source-item").filter(has_text=who.employee.name).count() == 6
        assert not page.locator(".moffice a.source-item").filter(has_text=source_span(who)).count()
        page.locator(".moffice .source-search input").fill(who.employee.name)
        assert page.locator(".moffice a.source-item:visible").count() == 6
        assert "전체 61건 중 6건" in page.locator(".moffice .source-search").inner_text()
    else:
        assert not page.locator(".moffice a.source-item").filter(has_text=who.employee.name).count()
    capture("remaining")
    assert not run.read_log()
    assert not errors, errors
    print(sample.kind, "원본 전체 대조", len(people), "직원 한 명 확인 후 남음", len(pending)-1,
          "화면 1366/768/390/320 · 발송 0건 · 브라우저 오류 0건")


def main():
    from scripts import bench_documents as D
    cli = ArgumentParser()
    cli.add_argument("--channel", choices=["chrome", "msedge"], default="chrome")
    cli.add_argument("--kind", choices=["slips", "pages", "paragraph", "nested", "pipe", "strike", "rotate", "employer", "pagebreak", "lastpage"], default="slips")
    cli.add_argument("--word-folder", type=Path, help="시드 905267, 62명 자료를 Word로 내보낸 폴더")
    cli.add_argument("--subtitle", choices=D.SUBTITLES, help="두 사업장 시험에서 제목 아래 문단·표 배치")
    cli.add_argument("--same-page", choices=("repeat", "moved", "stacked"), help="두 사업장 대장을 PDF 한 쪽에 배치")
    cli.add_argument("--format", choices=["xlsx", "pdf", "docx", "hwp", "hwpx"], default="xlsx")
    cli.add_argument("--shots", type=Path)
    args = cli.parse_args()
    if args.kind in ("paragraph", "nested", "pipe", "strike") and args.format not in ("docx", "hwp", "hwpx"):
        cli.error("문단형, 혼합 문서와 취소선은 docx, hwp, hwpx를 지정해 주세요.")
    if args.kind in ("rotate", "pagebreak", "lastpage") and args.format != "pdf":
        cli.error("회전·쪽 나눔 시험은 pdf를 지정해 주세요.")
    if args.kind == "lastpage" and not args.word_folder:
        cli.error("62명짜리 PDF를 담은 --word-folder를 지정해 주세요.")
    if args.kind == "employer" and args.format == "xlsx":
        cli.error("사업장 구역 시험은 문서나 PDF를 지정해 주세요.")
    if args.subtitle and (args.kind != "employer" or args.format not in ("docx", "hwpx", "hwp")):
        cli.error("제목 아래 문단은 한글·Word의 employer 시험을 고르세요.")
    if args.same_page and (args.kind != "employer" or args.format != "pdf"):
        cli.error("한 쪽에 두 대장은 PDF의 employer 시험을 고르세요.")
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
        if args.format == "xlsx":
            sample = generate(tmp, 171101, 13, args.kind)
        else:
            from types import SimpleNamespace
            kind = "cards" if args.kind == "slips" else "stacked"
            example = D.compose(17011, 0, kind)
            path = Path(tmp) / f"paper-17011-0000-{kind}-normal.{args.format}"
            if args.kind == "lastpage":
                from scripts.bench_word import exported
                path = args.word_folder / "paper-905267-0002-stacked-normal.pdf"
                kind = "lastpage"
                example = exported(path, D.compose(905267, 2, "stacked", people=62))
            elif args.kind == "pagebreak":
                from scripts.bench_word import page_break, exported
                kind = "pagebreak"
                path = Path(tmp) / "paper-17011-0000-pagebreak-normal.pdf"
                page_break(path, example, split=6)
                exported(path, example)
            elif args.same_page:
                from scripts import bench_page_sections as sections
                kind = f"{args.same_page}-employer"
                example = sections.sample(901207, 0, args.same_page, "employer")
                path = Path(tmp) / f"paper-901207-0000-{args.same_page}-employer.pdf"
                sections.create(path, example)
            elif args.kind == "employer":
                layout = args.subtitle or "moved"
                kind = f"{layout}-employer" if args.subtitle else args.kind
                example = D.compose(901207, 0, layout, "employer")
                path = Path(tmp) / f"paper-901207-0000-{layout}-employer.{args.format}"
                if args.format == "hwp":
                    D.html(path.with_suffix(".html"), example)
                else:
                    {"docx": D.word, "pdf": D.pdf, "hwpx": D.hwpx}[args.format](path, example)
            elif args.kind in ("strike", "rotate"):
                kind = args.kind
                example = D.compose(17011, 0, "repeat")
                path = Path(tmp) / f"paper-17011-0000-{kind}-normal.{args.format}"
                if kind == "rotate":
                    from scripts.bench_rotation import rotate
                    source = Path(tmp) / "source.pdf"
                    D.pdf(source, example)
                    rotate(source, path, 90, "last")
                else:
                    from scripts.bench_edit_marks import make
                    make(path.with_suffix(".html") if args.format == "hwp" else path, example, "amount")
            elif args.kind in ("nested", "pipe"):
                from scripts import bench_mixed_documents as M
                kind = args.kind
                example = M.sample(17011, 0, kind)
                path = Path(tmp) / f"paper-17011-0000-{kind}-normal.{args.format}"
                M.create(path.with_suffix(".html") if args.format == "hwp" else path, example, kind)
            elif args.kind == "paragraph":
                from scripts import bench_paragraphs as P
                kind = "paragraph"
                example, lines = P.sample(17011, 0, "tabs", "normal")
                path = Path(tmp) / f"paper-17011-0000-tabs-normal.{args.format}"
                P.create(path.with_suffix(".txt") if args.format == "hwp" else path, lines)
            elif args.format == "hwp":
                D.html(path.with_suffix(".html"), example)
            else:
                {"docx": D.word, "pdf": D.pdf, "hwpx": D.hwpx}[args.format](path, example)
            if args.format == "hwp":
                import subprocess
                flags = ["-Text"] if args.kind == "paragraph" else []
                subprocess.run(["powershell", "-NoProfile", "-File", str(ROOT / "scripts" / "bench_hwp.ps1"),
                                "-Folder", tmp, *flags], check=True, timeout=90)
            sample = SimpleNamespace(kind=f"{args.format}-{kind}", data=example.data, path=path)
            assert D.grade(path, example, args.format)["all_sources"]
        with make_server("127.0.0.1", 0, run.app) as http:
            thread = threading.Thread(target=http.serve_forever, daemon=True)
            thread.start()
            try:
                browser = pw.chromium.launch(channel=args.channel)
                rehearse(browser, "http://127.0.0.1:"+str(http.server_port), run, mobile, sample, args.shots)
                browser.close()
            finally:
                http.shutdown()
                thread.join()


if __name__ == "__main__":
    main()
