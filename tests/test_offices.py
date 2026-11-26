"""급여대장 작성처 감지 · 회사별 사무소 역할 · 확인 요청 받는 곳."""
import os

import pytest

from jober_payroll.offices import (_org_in, add_office, match, offices, recipient, remove_office,
                                   update_office)
from jober_payroll.pipeline import process_folder
from jober_payroll.review import Store

RAW = os.path.join(os.path.dirname(__file__), "..", "data", "raw")
pytestmark = pytest.mark.skipif(not os.path.isdir(RAW), reason="data/raw 없음")


@pytest.fixture(scope="module")
def origins():
    return {r.file: r.origin for r in process_folder(RAW)}


def test_detected_origins_on_raw15(origins):
    o = origins["말랑솔분식_급여대장_2026-11.pdf"]
    assert (o["name"], o["kind"], o["sure"]) == ("세무법인 새온결", "세무사", "표기")
    o = origins["해솔빛약국_2026년11월_임금대장.pdf"]
    assert (o["name"], o["kind"], o["sure"]) == ("고른결노무법인", "노무사", "표기")
    o = origins["여울담세무회계_거래처급여대장_2026년11월.xlsx"]
    assert (o["name"], o["kind"]) == ("여울담세무회계", "세무사")
    # 사무소가 아니라 회사가 만든 자료라는 단서 (추정)
    for f in ("책여울스터디카페_급여대장_11월_최종_수정2.xlsx", "핏담짐 11월급여.xlsx"):
        assert origins[f]["name"] is None and origins[f]["direction"].startswith("회사 작성") and origins[f]["sure"] == "추정"
    assert origins["급여대장출력_20261124153012.xlsx"]["direction"] == "급여 프로그램 출력본"
    named = [f for f, o in origins.items() if o["name"]]
    assert sorted(named) == sorted(["말랑솔분식_급여대장_2026-11.pdf", "해솔빛약국_2026년11월_임금대장.pdf",
                                    "여울담세무회계_거래처급여대장_2026년11월.xlsx"])     # 나머지는 이름을 지어내지 않음


def test_org_patterns_do_not_invent_names():
    assert _org_in("※ 갑근세는 세무사님 확인 전 임시 금액") is None
    assert _org_in("세무법인 2026 정리") is None
    assert _org_in("본 급여대장은 세무대리인이 출력한 PDF") is None
    assert _org_in("작성: 김세무 세무사")[0] == "김세무 세무사"


def test_roles_and_recipient(tmp_path, origins):
    st = Store(str(tmp_path))
    wp = "해솔빛약국"
    assert recipient(st, wp, origins["해솔빛약국_2026년11월_임금대장.pdf"]) == (None, "등록된 사무소 없음")
    tax = add_office(st, wp, "다른세무회계", "세무사", ["원천세 신고", "기장·세무"], "", "유정")
    labor = add_office(st, wp, "고른결노무법인", "노무사", ["급여 계산", "4대보험 신고"], "", "유정", "급여대장에서 자동으로 찾음")
    # 그 대장을 만든 곳이 등록돼 있으면 그곳으로
    o, why = recipient(st, wp, origins["해솔빛약국_2026년11월_임금대장.pdf"])
    assert o["id"] == labor["id"] and why == "이 급여대장을 만든 곳"
    # 작성처를 모르면 '급여 계산' 역할을 맡은 곳으로
    o, why = recipient(st, wp, {"name": None})
    assert o["id"] == labor["id"] and "급여 계산" in why
    update_office(st, wp, labor["id"], ["노무 자문"], None, "유정")
    update_office(st, wp, tax["id"], ["급여 계산", "원천세 신고"], None, "유정")
    o, _ = recipient(st, wp, {"name": None})
    assert o["id"] == tax["id"]
    assert match(st, wp, {"name": "고른결 노무법인"})["id"] == labor["id"]   # 띄어쓰기 달라도 같은 곳
    remove_office(st, wp, tax["id"], "유정")
    assert [x["name"] for x in offices(st, wp)] == ["고른결노무법인"]
    assert offices(st, "다른회사") == []                                       # 회사별로 따로
    ev = [x["event"] for x in st.read_log()]
    assert ev.count("사무소 등록") == 2 and "사무소 역할 변경" in ev and "사무소 삭제" in ev
