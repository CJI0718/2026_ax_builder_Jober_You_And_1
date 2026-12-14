"""시연용 변형 급여대장 만들기 — 처음 보는 양식·잘못 들어간 값을 일부러 넣는다.

바탕: data/raw/카페소라결_급여대장_2026-11.csv (과제 배포 가상 데이터, AI 도구 사용 가능)
사업장: 가상 '데모카페'. 달을 다르게 해서 같은 사업장에서 위임 규칙이 다음 달에 붙는 장면을 보여 준다.
금액은 원본 금액을 그대로 쓰거나, 더한 만큼 지급계·실지급액도 같이 올린다 (검산이 맞게).

사용: python data/demo/make_demo.py   → data/demo/*.csv 7개를 다시 만든다
설명: data/demo/README.md
"""
import csv
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, "..", "..")
sys.path.insert(0, os.path.join(REPO, "src"))
from jober_payroll.grid import read_text  # noqa: E402

SRC = os.path.join(REPO, "data", "raw", "카페소라결_급여대장_2026-11.csv")
text, _ = read_text(SRC)
_rows = list(csv.reader(io.StringIO(text)))
HEADER, BODY = _rows[1], _rows[2:]


def title(month):
    return [f"데모카페 급여대장 (귀속 2026-{month:02d}, 지급일 2026-{month:02d}-25)"]


def renamed(*pairs):
    m = dict(pairs)
    return [m.get(h, h) for h in HEADER]


def add_to(row, header, cols, value):
    """row(원본 순서)의 지급계·실지급액에 value를 더한다."""
    out = list(row)
    for name in ("지급액 계", "실수령액"):
        k = header.index(name)
        out[k] = f"{int(out[k].replace(',', '')) + value:,}"
    return out


def write(name, rows):
    p = os.path.join(HERE, name)
    with open(p, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(rows)
    return p


def blank(header, **cells):
    row = [""] * len(header)
    for k, v in cells.items():
        row[header.index(k)] = v
    return row


def main():
    made = []
    # ① 합계·공제 열 이름이 처음 보는 것 → 산술로 역할 추론, 그대로 확정
    made.append(write("데모카페_급여대장_2026-07_처음보는헤더.csv",
                      [title(7), renamed(("지급액 계", "세전 급여"), ("실수령액", "세후 지급액"),
                                         ("국민 연금", "국민연금보험료"), ("공제액 계", "공제 합계액"))] + BODY))
    # ② 처음 보는 지급 항목 '시간외수당' → 후보 화면 (숫자 근거로 연장근로수당)
    h = renamed(("연장 수당", "시간외수당"))
    made.append(write("데모카페_급여대장_2026-08_시간외수당.csv", [title(8), h] + BODY))
    # ③ 다음 달 같은 헤더 → ②에서 위임 규칙을 저장했다면 묻지 않고 확정
    made.append(write("데모카페_급여대장_2026-09_시간외수당_다음달.csv", [title(9), h] + BODY))
    # ④ '연차수당' 열 (하현빈 100,000) → 고정인지 미사용분인지 물음
    gi = HEADER.index("지급액 계")
    h4 = HEADER[:gi] + ["연차수당"] + HEADER[gi:]
    b4 = []
    for r in BODY:
        if r[0] in ("하현빈", "합계"):          # 합계 행도 같이 올린다 (합계 행 대조가 맞게)
            r = add_to(r, HEADER, None, 100000)
            b4.append(r[:gi] + ["100,000"] + r[gi:])
        else:
            b4.append(r[:gi] + [""] + r[gi:])
    made.append(write("데모카페_급여대장_2026-10_연차수당.csv", [title(10), h4] + b4))
    # ⑤ 잘못 들어간 값: 헤더 없는 칸의 숫자 · 생년월일 없는 '테스트' 줄 · 메모 줄
    b5 = [r + ["", "", "77,777"] if r[0] == "박나우" else list(r) for r in BODY]
    fake = blank(HEADER, **{"성명": "테스트", "기본급": "1,000", "지급액 계": "1,000", "공제액 계": "0", "실수령액": "1,000"})
    memo = blank(HEADER, **{"성명": "메모: 12월 인상 예정", "기본급": "3,000,000"})
    made.append(write("데모카페_급여대장_2026-11_잘못들어간값.csv", [title(11), HEADER] + b5[:-1] + [fake, memo] + b5[-1:]))
    # ⑤-b 11월 수정본: 작성처가 '테스트' 줄을 지우면서, 문의와 별개로 윤동우 식대를 100,000 → 150,000으로 고침
    #      (식대는 월 20만 원 비과세 범위 안이라 공제는 그대로 둠 — 시연용 가상 수정)
    fi = HEADER.index("식대")
    b5b = []
    for r in b5:
        if r[0] in ("윤동우", "합계"):
            r = add_to(r, HEADER, None, 50000)
            r[fi] = f"{int(r[fi].replace(',', '')) + 50000:,}"
        b5b.append(r)
    made.append(write("데모카페_급여대장_2026-11b_수정본.csv", [title(11), HEADER] + b5b[:-1] + [memo] + b5b[-1:]))
    # ⑥ '월정급'(숫자 근거로 기본급) · '중식대'(글자 근거만 → 미리 선택 안 함)
    made.append(write("데모카페_급여대장_2026-12_월정급_중식대.csv",
                      [title(12), renamed(("기본급", "월정급"), ("식대", "중식대"))] + BODY))
    for p in made:
        print(os.path.basename(p))


if __name__ == "__main__":
    main()
