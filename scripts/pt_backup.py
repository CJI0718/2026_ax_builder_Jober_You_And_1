"""임시 PT 서버의 가상 자료만 사용해 한 파일짜리 시연 기록을 만든다. check_demo.py --backup."""
from __future__ import annotations

import base64
from html import escape
import json
from pathlib import Path
import tempfile

from pt import require


def step(page, png, label, caption, target, action):
    size = page.viewport_size
    w, h = size["width"], size["height"]
    hit = None
    if target is not None:
        b = target.bounding_box()
        require(b and b["width"] and b["height"], f"{label} 누를 위치")
        hit = [b["x"] / w, b["y"] / h, b["width"] / w, b["height"] / h]
        require(all(0 <= hit[i] + hit[i + 2] * .5 <= 1 for i in (0, 1)), f"{label} 단추가 화면 밖에 있어요")
        require(target.evaluate("""el => {
          const b=el.getBoundingClientRect();
          return el.contains(document.elementFromPoint(b.left+b.width/2,b.top+b.height/2));
        }"""), f"{label} 단추가 다른 내용에 가려졌어요")
    require(caption and action, f"{label} 설명")
    return {"name": label, "text": caption, "action": action, "w": w, "h": h, "hit": hit,
            "image": "data:image/png;base64," + base64.b64encode(png).decode("ascii")}


def save_and_test(browser, steps, dest: Path, shots=None, chapters=None):
    """연결을 끊은 새 브라우저 컨텍스트에서 동작을 확인한 뒤 마지막 정상본을 교체한다."""
    src = Path(__file__).with_name("pt_backup.html").read_text(encoding="utf-8")
    if chapters is None:
        chapters = [("start", "소상공인"), ("story-pc", "급여 담당자"), ("story-goto-agency", "세무대리인")]
    names = [s["name"] for s in steps]
    marks = [names.index(key) for key, _ in chapters]
    require(marks[0] == 0 and marks == sorted(set(marks)), "시연 구간")
    src = src.replace("<!--CHAPTERS-->", "\n".join(
        f'<button data-start="{escape(key)}">{escape(title)}</button>' for key, title in chapters))
    data = json.dumps(steps, ensure_ascii=False, separators=(",", ":")).replace("<", r"\u003c")
    dest.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(prefix="rehearsal-", dir=dest.parent) as tmp:
        path = Path(tmp) / "시연 백업.html"
        path.write_text(src.replace("/*STEPS*/[]", data), encoding="utf-8")
        ctx = browser.new_context(offline=True, locale="ko-KR")
        try:
            p = ctx.new_page()
            p.set_default_timeout(4000)
            errors = []
            p.on("pageerror", lambda e: errors.append(str(e)))
            p.on("request", lambda r: errors.append(r.url[:60]) if r.url.startswith(("http:", "https:")) else None)
            p.goto(path.resolve().as_uri())
            sizes = [(1366, 768), (390, 844), (320, 640), (1024, 600)]
            for width, height in sizes:
                p.set_viewport_size({"width": width, "height": height})
                p.keyboard.press("Home")
                for i, item in enumerate(steps):
                    p.wait_for_function("""i => document.body.dataset.index === String(i) &&
                        document.querySelector('img').complete && document.querySelector('img').naturalWidth > 0""", arg=i)
                    require(p.locator("#caption").inner_text() == item["text"], f"{width} {i} 설명")
                    require(p.evaluate("""() => {
                      const f = document.querySelector('footer').getBoundingClientRect();
                      const img = document.querySelector('img').getBoundingClientRect();
                      return document.documentElement.scrollWidth <= innerWidth + 1 && f.bottom <= innerHeight + 1
                        && img.bottom <= f.top + 1 && img.left >= -1 && img.width > 100;
                    }"""), f"{width} {i} 화면 크기")
                    if shots and width in (1366, 390) and (i in marks or item["name"] in ("story-confirm", "story-decision")):
                        p.screenshot(path=shots / f"offline-{width}-{i}.png")
                    if i in (0, 3, 12) and item["hit"]:
                        p.locator("#zoom").click()
                        require(p.locator("#zoom").get_attribute("aria-pressed") == "true", "확대")
                        require(p.locator("#hit").evaluate("""target=>{
                          const b=target.getBoundingClientRect();
                          return document.elementFromPoint(b.left+b.width/2,b.top+b.height/2)===target;
                        }"""), "확대한 화면의 단추")
                        p.keyboard.press("Escape")
                    if width == 1366 and item["hit"]:
                        p.locator("#hit").click()
                    elif width == 390:
                        p.locator("#next").click()
                    else:
                        p.keyboard.press("ArrowRight")
                require(p.locator("body").get_attribute("data-index") == "0", "처음으로 돌아가기")
            for i, mark in enumerate(marks[1:], 1):
                p.locator("nav button").nth(i).click()
                p.keyboard.press("ArrowLeft")
                require(p.locator("#caption").inner_text() == steps[mark - 1]["text"], "구간 이동 후 이전 단계")
            p.keyboard.press("End")
            require(p.locator("#caption").inner_text() == steps[-1]["text"], "마지막 단계")
            require(not errors, f"오프라인 오류 {errors[:2]}")
        finally:
            ctx.close()
        path.replace(dest)
    print(f"PASS  오프라인 시연 {len(steps)}단계 · {len(sizes)}개 화면 크기 · 외부 요청 없음 · {dest}")
