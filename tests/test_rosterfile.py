"""직원 명단 파일 → 알림톡 번호 (app/rosterfile.py + 초기 설정 '직원 번호' 단계)."""
import json
import os
import sys

import openpyxl
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "app"))
import rosterfile as RF  # noqa: E402

PEOPLE = [("하현빈", "1980-10-03", ""), ("박나우", "2003-09-05", ""), ("김영우", "1999-02-22", ""),
          ("민하석", "2005-05-06", ""), ("윤동우", "2002-03-18", ""), ("정다온", "2006-01-17", ""), ("김영우", "1997-11-30", "")]


def _xlsx(path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["데모카페 직원 명부"])
    ws.append([])
    ws.append(["No", "사번", "성명", "주민등록번호", "휴대폰", "비상연락처"])
    for i, (n, b, p) in enumerate([("하현빈", "801003-1******", "010-1111-0001"), ("박나우", "030905-4******", "01011110002"),
                                   ("김영우", "990222-1******", 1011110003), ("김영우", "971130-1******", "010.1111.0007"),
                                   ("민하석", "050506-3******", "010-1111-000"), ("윤동우", "020318-3******", "010 1111 0004"),
                                   ("이퇴사", "900101-1******", "010-9999-9999")], 1):
        ws.append([i, f"E{i:03d}", n, b, p, "02-123-4567"])
    ws.append(["계"])
    wb.save(path)
    return path


@pytest.mark.parametrize("v,want", [("010-1111-000", None), (1011110003, "010-1111-0003"), ("010.1111.0007", "010-1111-0007"),
                                    ("02-123-4567", None), ("011-234-5678", "011-234-5678")])
def test_norm_phone(v, want):
    assert RF.norm_phone(v) == want


@pytest.mark.parametrize("v,want", [("801003-1******", "1980-10-03"), ("050506-3******", "2005-05-06"),
                                    ("97.11.30", "1997-11-30"), ("19971130", "1997-11-30"), ("", "")])
def test_norm_birth(v, want):
    assert RF.norm_birth(v) == want


def test_read_and_match_header_xlsx(tmp_path):
    rows, how = RF.read(_xlsx(str(tmp_path / "명부.xlsx")))
    assert len(rows) == 7 and "머리글로" in how and rows[0]["src"].endswith("4행")
    hit, w = RF.match(PEOPLE, rows)
    assert hit[("김영우", "1999-02-22")]["phone"] == "010-1111-0003"       # 동명이인: 생년월일로 각각
    assert hit[("김영우", "1997-11-30")]["phone"] == "010-1111-0007"
    assert ("민하석", "2005-05-06") not in hit and w["bad_phone"] == ["민하석(010-1111-000)"]
    assert w["no_phone"] == ["정다온"] and w["extra"] == ["이퇴사"]


def test_no_header_csv_same_name_needs_birth(tmp_path):
    p = tmp_path / "번호만.csv"
    p.write_text("김영우,010-2222-0001\n하현빈,01022220005\n박나우,010-2222-0003,2003-09-06\n", encoding="utf-8-sig")
    rows, how = RF.read(str(p))
    assert len(rows) == 3 and "칸 모양" in how
    hit, w = RF.match(PEOPLE, rows)
    assert w["ambiguous"] == ["김영우"]                                      # 이름만 같다고 묶지 않음
    assert ("하현빈", "1980-10-03") in hit                                   # 명단에 생년월일이 없고 급여대장에 한 명뿐
    assert ("박나우", "2003-09-05") not in hit and w["diff_birth"]           # 생년월일이 다르면 다른 사람


def test_no_table(tmp_path):
    p = tmp_path / "메모.csv"
    p.write_text("안녕하세요\n급여 관련 메모\n", encoding="utf-8-sig")
    rows, how = RF.read(str(p))
    assert rows == [] and "찾지 못했어요" in how


@pytest.fixture()
def real_app(tmp_path):
    os.environ["JOBER_REAL_DIR"] = str(tmp_path / "state")
    old_argv = sys.argv
    import run  # noqa: E402
    from jober_payroll import review as RV
    import mobile  # noqa: E402
    saved = (run.OUT, run.UPLOADS, run.SEND_LOG, run.REVIEW_DIR, run.STORE)
    st = str(tmp_path / "state")
    run.OUT, run.UPLOADS = st, os.path.join(st, "uploads")
    run.SEND_LOG, run.REVIEW_DIR = os.path.join(st, "send_log.jsonl"), os.path.join(st, "review")
    run.STORE = RV.Store(run.REVIEW_DIR)
    run.STATE["processed_at"] = None
    os.environ["JOBER_REAL"] = "1"
    yield run, mobile, run.app.test_client()
    os.environ["JOBER_REAL"] = ""
    run.OUT, run.UPLOADS, run.SEND_LOG, run.REVIEW_DIR, run.STORE = saved
    run.STATE["processed_at"] = None
    sys.argv = old_argv


def test_setup_roster_step_reads_list_file(real_app, tmp_path):
    run, mobile, c = real_app

    def act(a, **g):
        c.post("/m/act", data={"action": a, "args": json.dumps(g)})

    c.get("/m")
    act("start")
    assert [x["action"] for x in mobile.M().data["messages"][-1]["chips"]] == ["way_mail", "way_upload"]   # 실사용: 시연 버튼 없음
    act("way_upload")
    with open(os.path.join(ROOT, "data", "demo2027", "데모카페_급여대장_2027-04_신입_동명이인.csv"), "rb") as fh:
        c.post("/m/upload", data={"file": (fh, "4월.csv")}, content_type="multipart/form-data")
    act("contacts_later")
    st = mobile.M()
    assert st.stage == "roster" and "직원 7명" in st.data["messages"][-1]["text"]
    assert "직원 명단 파일 고르기" in c.get("/m").get_data(as_text=True)
    with open(_xlsx(str(tmp_path / "명부.xlsx")), "rb") as fh:            # 끌어다 놓기 = /m/upload — 이 단계에선 명단으로 읽음
        c.post("/m/upload", data={"file": (fh, "명부.xlsx")}, content_type="multipart/form-data")
    st = mobile.M()
    assert "7명 중 5명 번호를 넣었어요" in st.data["messages"][-1]["text"]
    ph = {(x["name"], x["birth"]): x["phone"] for x in st.profile["roster"]}
    assert ph[("김영우", "1997-11-30")] == "010-1111-0007" and ph[("정다온", "2006-01-17")] == ph[("민하석", "2005-05-06")] == ""
    assert os.listdir(run.UPLOADS) == ["4월.csv"]                           # 명단 파일은 급여대장으로 읽지 않음
    act("roster_fill", keep=True)
    st = mobile.M()
    assert st.stage == "rules" and "7명 중 5명 번호를 저장" in st.data["messages"][-1]["text"]


def test_same_name_without_birth_is_split_by_emp_no():
    """급여대장에 생년월일 없이 사번만 있는 동명이인 (온기제과점 시험): 사번으로 각자 번호, 같은 키로 겹치지 않음."""
    rows = [{"name": "김서윤", "birth": "1995-03-18", "emp_no": "OB-03", "phone": "010-0000-5134", "raw_phone": "", "src": "3행"},
            {"name": "김서윤", "birth": "2001-11-23", "emp_no": "OB-06", "phone": "010-0000-8943", "raw_phone": "", "src": "6행"}]
    hit, w = RF.match([("김서윤", "", "OB-03"), ("김서윤", "", "OB-06")], rows)
    assert hit[("김서윤", "OB-03")]["phone"] == "010-0000-5134"
    assert hit[("김서윤", "OB-06")]["phone"] == "010-0000-8943"
    assert not w["ambiguous"]
