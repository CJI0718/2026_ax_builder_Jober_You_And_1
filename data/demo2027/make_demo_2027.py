"""최종 시연용 급여대장 2027년 1~6월 (가상 '데모카페') — 중간 달에 일부러 틀린 곳을 넣는다.

바탕: data/raw/카페소라결_급여대장_2026-11.csv (과제 배포 가상 데이터). 직원 5명·금액은 원본과 같고,
더하거나 바꾼 금액이 있으면 그 행과 합계 행의 해당 열·지급액 계·공제액 계·실수령액을 같이 맞춘다
(틀린 곳을 넣은 달은 예외 — 아래 표에 적은 그 한 곳만 틀린다).

| 파일 | 세무사가 보낸 것 | 앱에서 보이는 것 |
|---|---|---|
| 2027-01 | 평소대로 | 5명 확정 → 알림톡 |
| 2027-02 | '연장 수당' 열 이름이 '시간외수당' | 하현빈 1명 보류 → 한 번 고르면 다음 달부터 안 물음 |
| 2027-03 | ✗ 박나우 실수령액이 5,000원 더 큼 (오타) | 박나우 보류 · 세무사에게 묻기 |
| 2027-03b | 3월 수정본 — 박나우 실수령액 바로잡음 | 수정본 비교 → 5명 확정 |
| 2027-04 | 신입 정다온 · 동명이인 김영우(생년월일 다름) | 동명이인을 한 사람으로 묶지 않음 · 새 직원 번호 필요 |
| 2027-05 | ✗ 윤동우 식대 100,000원 빠짐 (합계까지 맞게 — 검산으로는 못 잡음) | 알림톡 받은 윤동우가 이의제기 |
| 2027-05b | 5월 수정본 — 윤동우 식대 되살림 | 이의제기 건이 바뀜 → 정정본 알림톡 |
| 2027-06 | ✗ '테스트' 줄(생년월일 없음) · '메모' 줄 | 테스트 보류 · 메모 줄은 직원 아님 |
| 2027-06b | 6월 수정본 — '테스트' 줄 지움 (메모 줄은 그대로) | 7명 확정 → 알림톡 |

사용: python data/demo2027/make_demo_2027.py
"""
import csv
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, "..", "..")
sys.path.insert(0, os.path.join(REPO, "src"))
from jober_payroll.grid import read_text  # noqa: E402

text, _ = read_text(os.path.join(REPO, "data", "raw", "카페소라결_급여대장_2026-11.csv"))
_rows = list(csv.reader(io.StringIO(text)))
HEADER, BODY = _rows[1], _rows[2:]
H = {h: i for i, h in enumerate(HEADER)}
PAY = ["기본급", "주휴 수당", "연장 수당", "식대"]
DED = ["국민 연금", "건강 보험", "장기 요양", "고용 보험", "소득세", "지방 소득세"]


def num(s):
    s = (s or "").replace(",", "").strip()
    return int(s) if s.lstrip("-").isdigit() else 0


def fmt(v):
    return f"{v:,}"


def title(m):
    return [f"데모카페 급여대장 (귀속 2027-{m:02d}, 지급일 2027-{m:02d}-25)"]


def body():
    return [list(r) for r in BODY]


def total_row(rows):
    """합계 행을 직원 행에서 다시 계산 (원본 합계 행이 채운 열만)."""
    tot = next(r for r in rows if r[0] == "합계")
    for c in ("기본급", "주휴 수당", "연장 수당", "식대", "지급액 계", "공제액 계", "실수령액"):
        tot[H[c]] = fmt(sum(num(r[H[c]]) for r in rows if r[0] not in ("합계",) and r[1]))
    return rows


def change_pay(row, col, new):
    """지급 항목 하나를 바꾸고 그 행의 지급액 계·실수령액을 맞춘다."""
    d = new - num(row[H[col]])
    row[H[col]] = fmt(new) if new else "0"
    row[H["지급액 계"]] = fmt(num(row[H["지급액 계"]]) + d)
    row[H["실수령액"]] = fmt(num(row[H["실수령액"]]) + d)
    return row


def person(base_name, name, birth):
    r = list(next(r for r in BODY if r[0] == base_name))
    r[0], r[1] = name, birth
    return r


def write(name, rows, header=HEADER):
    p = os.path.join(HERE, name)
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(rows)
    print(name)


def with_rows(extra):
    b = body()
    return total_row(b[:-1] + extra + b[-1:])


def main():
    write("데모카페_급여대장_2027-01_평소.csv", [title(1), HEADER] + body())
    h2 = [("시간외수당" if h == "연장 수당" else h) for h in HEADER]
    write("데모카페_급여대장_2027-02_시간외수당.csv", [title(2), h2] + body())
    # 3월: 박나우 실수령액 오타 (+5,000) — 지급액 계 − 공제액 계와 안 맞음. 합계 행은 SUM 수식이라 오타까지 더해짐 (작성처가 셀 하나만 잘못 친 모양)
    b3 = body()
    for r in b3:
        if r[0] == "박나우":
            r[H["실수령액"]] = fmt(num(r[H["실수령액"]]) + 5000)
    write("데모카페_급여대장_2027-03_시간외수당.csv", [title(3), h2] + total_row(b3))
    write("데모카페_급여대장_2027-03b_수정본.csv", [title(3), h2] + body())
    # 4월: 신입 정다온 (민하석과 같은 조건) · 동명이인 김영우 (생년월일 다름, 금액은 박나우와 같은 조건)
    write("데모카페_급여대장_2027-04_신입_동명이인.csv",
          [title(4), h2] + with_rows([person("민하석", "정다온", "06.01.17"), person("박나우", "김영우", "97.11.30")]))
    # 5월: 윤동우 식대 100,000 → 0 (지급액 계·실수령액·합계까지 맞게 — 숫자만 보면 이상 없음)
    def may(fix):
        b = with_rows([person("민하석", "정다온", "06.01.17"), person("박나우", "김영우", "97.11.30")])
        if not fix:
            for r in b:
                if r[0] == "윤동우":
                    change_pay(r, "식대", 0)
            total_row(b)
        return b
    write("데모카페_급여대장_2027-05_시간외수당.csv", [title(5), h2] + may(False))
    write("데모카페_급여대장_2027-05b_수정본.csv", [title(5), h2] + may(True))
    # 6월: '테스트' 줄(생년월일 없음, 합계에도 포함) · 메모 줄
    b6 = with_rows([person("민하석", "정다온", "06.01.17"), person("박나우", "김영우", "97.11.30")])
    fake = [""] * len(HEADER)
    fake[0] = "테스트"
    for c, v in (("기본급", 1000), ("지급액 계", 1000), ("공제액 계", 0), ("실수령액", 1000)):
        fake[H[c]] = fmt(v)
    memo = [""] * len(HEADER)
    memo[0], memo[H["기본급"]] = "메모: 7월 시급 인상 예정", "3,000,000"
    tot = b6[-1]
    for c in ("기본급", "지급액 계", "실수령액"):
        tot[H[c]] = fmt(num(tot[H[c]]) + 1000)
    write("데모카페_급여대장_2027-06_시간외수당.csv", [title(6), h2] + b6[:-1] + [fake, memo] + b6[-1:])
    b6b = with_rows([person("민하석", "정다온", "06.01.17"), person("박나우", "김영우", "97.11.30")])
    write("데모카페_급여대장_2027-06b_수정본.csv", [title(6), h2] + b6b[:-1] + [memo] + b6b[-1:])


if __name__ == "__main__":
    main()
