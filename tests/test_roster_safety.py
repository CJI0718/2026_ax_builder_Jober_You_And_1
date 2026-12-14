"""PC와 모바일의 동일한 명부 해석, 그리고 미리보기와 저장의 구분."""
from io import BytesIO
from pathlib import Path
import sys

import pytest

from mobile_form import revision
from test_delivery import company

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from bench_roster import CASES, make, compare  # noqa: E402


@pytest.mark.parametrize("case", CASES)
def test_both_importers_identify_only_the_intended_mobile_number(tmp_path, case):
    path, staff, expected = make(tmp_path, 46812, case)
    for mode in ("pc", "mobile"):
        assert compare(path, staff, expected, mode) == (len(expected), 0, 0), mode


def test_roster_preview_reports_unread_rows_and_rejects_last_month(company):
    run, mobile, c, recs = company
    previous = mobile.M().profile["roster"]
    for period in ("2026-06", "2026-07"):
        table = ("귀속월,이름,생년월일,휴대폰\n"
                 f"{period},김가상,1990-02-30,010-0000-8888\n"
                 f"{period},김시연,1988-12-12,010-0000-5555\n")
        response = c.post("/m/roster", data={"do": "import",
                          "roster": (BytesIO(table.encode("utf8")), "명부.csv")})
        assert response.status_code == 200 and "010-0000-8888" not in response.text
        if period == "2026-06":
            assert "2행 귀속월" in response.text and "010-0000-5555" not in response.text
        else:
            assert "1명은 번호 확인이 필요해요" in response.text and "기존 명부 5명" in response.text
            assert "010-0000-5555" in response.text
        assert mobile.M().profile["roster"] == previous and not run.read_log()


@pytest.mark.parametrize("birth,phone", [("1999-02-29", "010-0000-1111"), ("1999-02-28", "010-000-1111")])
def test_form_keeps_roster_when_invalid(company, birth, phone):
    run, mobile, c, _ = company
    old = mobile.M().profile["roster"]
    url = "/m/roster?period=2026-07"
    response = c.post(url, data={"name": "김가상", "phone": phone, "emp_no": "0001", "birth": birth,
                                 "revision": revision(c.get(url).text)})
    assert 'role="alert"' in response.text
    assert mobile.M().profile["roster"] == old and not run.read_log()
