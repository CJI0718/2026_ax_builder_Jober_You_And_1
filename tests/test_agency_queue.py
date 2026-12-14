"""세무대리인의 전체·사무소 선택이 수정, 취소와 거래처 변경 뒤에도 이어진다."""
from html import unescape
import re

import pytest

from jober_payroll.schema import Status
from test_desktop import desk
from test_mobile_dispute_revision import env
from test_review_balance import initial


def targets(page):
    return [unescape(url) for url in re.findall(r'href="(/next-review[^"]+)"', page.text)]


@pytest.mark.parametrize("mode", ["all", "office"])
def test_queue_visits_every_matching_record_once_across_companies(desk, monkeypatch, mode):
    run, c = desk
    monkeypatch.setattr(run, "PRELOAD_SAMPLES", True)
    run.load_all()
    held = [r for _, r in run.STATE["index"].values() if r.status == Status.REVIEW]
    if mode == "office":
        held = [r for r in held if any(run.RV.classify(q).owner == run.RV.OWNER_OFFICE for q in r.questions)]
    assert len(held) == (7 if mode == "office" else 31)
    link = f"/next-review?scope={mode}"
    seen = []
    for pos in range(1, len(held) + 1):
        page = c.get(link, follow_redirects=True)
        rid = page.request.path.split("/")[-1]
        seen.append(rid)
        assert f"{pos} / {len(held)}" in page.text
        prev, link = targets(page)
        assert "direction=prev" in prev and f"queue={mode}" in link
        if pos == 1:
            first_page = page.request.full_path
            back = c.get(prev, follow_redirects=True)
            last_id = back.request.path.split("/")[-1]
            # 다른 탭에서 한 회사를 열어 쿠키를 바꿔도 현재 선택은 그대로다.
            r = run.STATE["index"][rid][1]
            regular = c.get(f"/review/{rid}")
            assert "agency-review" not in regular.text and "queue=" not in regular.text
            if targets(regular):
                local = c.get(targets(regular)[0], follow_redirects=True)
                other = run.STATE["index"][local.request.path.split("/")[-1]][1]
                assert (r.workplace, r.period) == (other.workplace, other.period)
            c.get(f"/c/{r.workplace}/{r.period}/")
    assert len(seen) == len(set(seen)) and set(seen) == {r.record_id for r in held}
    assert seen[-1] == last_id and c.get(link, follow_redirects=True).request.full_path == first_page


def test_queue_scope_survives_stale_action_save_preview_and_undo(initial):
    run, c, rid = initial
    view = f"/review/{rid}"
    act = view + "/act?queue=all"
    page = c.get("/next-review?queue=all", follow_redirects=True)
    assert "마지막 1건" in page.text and act in page.text
    rec = run.STATE["index"][rid][1]
    form = dict(revision=run._review_revision(rec), op="set_amount", target="net", value="2896122", reason="가상 확인")
    result = c.post(act, data=form, follow_redirects=True)
    assert result.request.args["queue"] == "all" and "남은 보류 0건" in result.text
    stale = c.post(act, data=form, follow_redirects=True)
    assert stale.request.args["queue"] == "all" and "다른 화면" in stale.text
    preview = c.get(f"/statement/{rid}?view=review&queue=all")
    assert view + "?queue=all" in preview.text
    changed = run.STATE["index"][rid][1]
    undo = view + "/undo/" + changed.net.edit["action_id"] + "?queue=all"
    assert undo in result.text
    page = c.post(undo, data={"revision": run._review_revision(changed)}, follow_redirects=True)
    assert page.request.args["queue"] == "all" and "마지막 1건" in page.text
    assert "agency-review" not in c.get(view + "?queue=unknown").text
