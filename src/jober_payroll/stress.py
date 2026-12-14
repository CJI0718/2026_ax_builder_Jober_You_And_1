"""처음 보는 양식 넓히기 시험 (스트레스 세트): 만들고 → 읽고 → 센다.

사용: python -m jober_payroll.stress            → outputs/stress/ 에 파일과 report.md
      python -m jober_payroll.stress --keep     → 만든 파일을 지우지 않고 남김 (화면에 올려 보기용)

무엇을 만드나
1. **배포 파일 변형**: 배포 시험 파일 중 배치가 다른 6개(가로표 csv·xlsx, 2단헤더 두 종, 2행1인, 카드형)에
   같은 변형을 적용한다 — 성명 헤더 3종, 합계 이름, 보험료 표기, 영문 헤더, 금액에 '원'.
   헤더는 '그 칸이 사전에서 무엇인지(표준명)'로 찾아 바꾸므로 파일마다 원래 글자가 달라도 같은 변형이 된다.
2. **새 양식**: 카페소라결 5명의 같은 금액으로 처음 보는 배치 4종 — 더존형 2단(사원코드·사원명),
   영문 ERP csv, 전치형(직원이 열), 카드형(시트 = 직원).

무엇을 세나 (파일마다)
- 읽은 직원 수 / 확정 / 보류 / **틀린 확정** (가장 나쁨) / 0건(표를 못 찾음)
- 틀린 확정 = 확정됐는데 지급총액·공제총액·실지급액·항목 금액 묶음이 원본(정답)과 다른 것
- 정답: 배포 파일 변형은 '원본 파일을 그대로 읽은 결과', 새 양식은 카페소라결 원본의 결과

이름·금액은 과제 배포 가상 데이터 (AI 도구 사용 가능).
"""
from __future__ import annotations

import argparse
import csv
import glob
import io
import os
import shutil
import sys
from collections import Counter

import openpyxl

from . import headers as H
from .grid import read_text
from .pipeline import finish, process_file
from .schema import Status

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
RAW = os.path.join(REPO, "data", "raw")
OUT = os.path.join(REPO, "outputs", "stress")
FIXTURES = os.path.join(REPO, "tests", "data", "formats")
FORMAT_LABEL = {"워드": "워드 .docx", "한글": "한글", "옛엑셀": "옛 엑셀 .xls", "표그림": "표 그림 .png",
                "스캔사진": "스캔 사진 .png (기울임·잡티)", "스캔본": "스캔본 PDF (글자 없음)"}

BASES = [
    ("카페소라결_급여대장_2026-11.csv", "가로표 csv"),
    ("바로늘편의점_급여대장_2026년_9-11월.xlsx", "가로표 xlsx (3개월)"),
    ("말랑솔분식_급여대장_2026-11.xlsx", "2단헤더"),
    ("여울담세무회계_거래처급여대장_2026년11월.xlsx", "2단헤더 (거래처 묶음)"),
    ("급여대장출력_20261124153012.xlsx", "2행1인 (나하고 출력)"),
    ("2026년11월(급여) 들꽃여울 급여지급명세서.xlsx", "카드형"),
]
AS_IS = [("말랑솔분식_급여대장_2026-11.pdf", "PDF"), ("해솔빛약국_2026년11월_임금대장.pdf", "PDF")]

# 표준명 → 바꿀 이름 (변형마다)
RENAMES = {
    "성명→근로자명": {"성명": "근로자명"},
    "성명→직원": {"성명": "직원"},
    "성명→사원 성명": {"성명": "사원 성명"},
    "합계 이름": {"지급총액": "세전 급여", "실지급액": "세후 지급액", "공제총액": "공제 합계액"},
    "보험료 표기": {"국민연금": "국민연금보험료", "건강보험": "건강보험료", "고용보험": "고용보험료", "소득세": "근로소득세"},
    "영문 헤더": {"성명": "Employee name", "생년월일": "Date of birth", "기본급": "Base pay", "연장근로수당": "Overtime pay",
                "야간근로수당": "Night work pay", "휴일근로수당": "Holiday work pay", "주휴수당": "Weekly holiday pay",
                "식대": "Meal allowance", "직책수당": "Position allowance", "상여금": "Bonus",
                "지급총액": "Gross pay", "국민연금": "National pension", "건강보험": "Health insurance",
                "장기요양보험": "Long-term care insurance", "고용보험": "Employment insurance",
                "소득세": "Income tax", "지방소득세": "Local income tax", "공제총액": "Total deductions",
                "실지급액": "Net pay", "시급": "Hourly wage", "근무일수": "Days worked", "근로시간": "Monthly hours",
                "연장시간": "Overtime hours", "주휴시간": "Weekly holiday hours", "주근무시간": "Weekly hours"},
}


def _std(v):
    """헤더 칸으로 보이는 글자만 (사전에 그대로 있는 이름, 괄호 없음). '시급(주18h)' 같은 데이터 값은 건드리지 않는다."""
    if not isinstance(v, str) or "(" in v:
        return None
    hit = H._SYN.get(H.norm(v))
    return hit[1] if hit else None


def _is_header_row(values, card=False):
    return card or sum(1 for v in values if _std(v)) >= 3


def _sig(r):
    v = lambda a: a.value if a else None
    return (v(r.gross), v(r.deduction_total), v(r.net),
            tuple(sorted((i.kind.value, i.amount.value) for i in r.items if i.amount.value)))


def _key(r):
    return (r.employee.name, r.period)


def _read(path):
    res = process_file(path)
    finish([res])
    return res


# ───────────────────────── 변형 만들기

def _rename_cells(values, mapping):
    """값 목록(한 행 또는 셀들) → 표준명 기준으로 이름 바꾸기. 바뀐 개수도 돌려준다."""
    n = 0
    out = []
    for v in values:
        s = _std(v)
        if s in mapping:
            out.append(mapping[s]); n += 1
        else:
            out.append(v)
    return out, n


def _won(v):
    if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 1000:
        return f"{int(v):,}원" if float(v).is_integer() else v
    if isinstance(v, str) and v.replace(",", "").isdigit() and len(v.replace(",", "")) >= 4:
        return v + "원"
    return v


def variant_csv(src, dst, mapping=None, won=False):
    text, _ = read_text(src)
    rows = list(csv.reader(io.StringIO(text)))
    n = 0
    out = []
    for row in rows:
        if mapping and _is_header_row(row):
            row, k = _rename_cells(row, mapping); n += k
        if won:
            row = [_won(c) for c in row]
        out.append(row)
    with open(dst, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(out)
    return n


def variant_xlsx(src, dst, mapping=None, won=False):
    wb = openpyxl.load_workbook(src)          # 수식 그대로 (저장값은 data_only로 읽힘 → 아래에서 값으로 고정)
    vals = openpyxl.load_workbook(src, data_only=True)
    n = 0
    for ws in wb.worksheets:
        wv = vals[ws.title]
        norms = {H.norm(x) for row in wv.iter_rows(max_row=30, values_only=True) for x in row if isinstance(x, str)}
        card = "지급항목" in norms and "공제항목" in norms
        for row in ws.iter_rows():
            header_row = _is_header_row([wv[c.coordinate].value for c in row], card)
            for c in row:
                v = wv[c.coordinate].value
                if c.data_type == "f":             # 수식 칸은 캐시값으로 바꿔 둔다 (openpyxl 저장 시 캐시가 사라지므로)
                    c.value = v
                if mapping and header_row and isinstance(v, str):
                    s = _std(v)
                    if s in mapping:
                        c.value = mapping[s]; n += 1
                        continue
                if won:
                    nv = _won(v)
                    if nv is not v:
                        c.value = nv
    wb.save(dst)
    return n


# ───────────────────────── 새 양식 (카페소라결 5명 금액으로)

def _cafe_rows():
    text, _ = read_text(os.path.join(RAW, "카페소라결_급여대장_2026-11.csv"))
    rows = list(csv.reader(io.StringIO(text)))
    title, header, body = rows[0], rows[1], rows[2:]
    people = [dict(zip(header, r)) for r in body if r and r[0] not in ("합계", "")]
    return title, header, people


ITEMS = [("기본급", "기본급"), ("주휴 수당", "주휴수당"), ("연장 수당", "연장근로수당"), ("식대", "식대")]
DEDS = [("국민 연금", "국민연금"), ("건강 보험", "건강보험"), ("장기 요양", "장기요양보험"), ("고용 보험", "고용보험"),
        ("소득세", "소득세"), ("지방 소득세", "지방소득세")]
ATTS = [("시급", "시급"), ("주 근무시간", "주근무시간"), ("월 근로시간", "월근로시간"), ("주휴 시간", "주휴시간"), ("연장 시간", "연장시간")]


def _num(s):
    s = (s or "").replace(",", "").strip()
    try:
        return int(s) if s and float(s).is_integer() else (float(s) if s else None)
    except ValueError:
        return s


def new_formats(outdir):
    title, header, people = _cafe_rows()
    t = title[0] if title else ""
    made = []

    # S1 더존형: 2단 헤더(인적사항/근태/지급내역/공제내역) + 사원코드·사원명, 지급합계·공제합계·차인지급액
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "급여대장"
    ws.append([t]); ws.append([])
    grp = ["인적사항", "", "", "근태", "", "", "", "", "지급내역", "", "", "", "", "공제내역", "", "", "", "", "", "", ""]
    sub = ["사원코드", "사원명", "생년월일", "시급", "주근무시간", "월근로시간", "주휴시간", "연장시간",
           "기본급", "주휴수당", "연장근로수당", "식대", "지급합계", "국민연금", "건강보험", "장기요양보험", "고용보험",
           "소득세", "지방소득세", "공제합계", "차인지급액"]
    ws.append(grp); ws.append(sub)
    for i, p in enumerate(people, 1):
        ws.append([f"E{i:03d}", p["성명"], p["생년월일"]] + [_num(p[a]) for a, _ in ATTS]
                  + [_num(p[a]) for a, _ in ITEMS] + [_num(p["지급액 계"])] + [_num(p[a]) for a, _ in DEDS]
                  + [_num(p["공제액 계"]), _num(p["실수령액"])])
    p1 = os.path.join(outdir, "카페소라결_급여대장_2026-11_S1_더존형.xlsx"); wb.save(p1)
    made.append((p1, "새 양식: 더존형 2단 (사원코드·사원명)"))

    # S2 영문 ERP csv
    eh = ["Employee name", "Date of birth", "Hourly wage", "Weekly hours", "Monthly hours", "Weekly holiday hours",
          "Overtime hours", "Base pay", "Weekly holiday pay", "Overtime pay", "Meal allowance", "Gross pay",
          "National pension", "Health insurance", "Long-term care insurance", "Employment insurance",
          "Income tax", "Local income tax", "Total deductions", "Net pay"]
    rows = [[t], eh]
    for p in people:
        rows.append([p["성명"], p["생년월일"]] + [p[a] for a, _ in ATTS] + [p[a] for a, _ in ITEMS] + [p["지급액 계"]]
                    + [p[a] for a, _ in DEDS] + [p["공제액 계"], p["실수령액"]])
    p2 = os.path.join(outdir, "카페소라결_급여대장_2026-11_S2_영문ERP.csv")
    with open(p2, "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows(rows)
    made.append((p2, "새 양식: 영문 ERP csv"))

    # S3 전치형: 1열 = 항목, 이후 열 = 직원
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "11월"
    ws.append([t]); ws.append([])
    ws.append(["항목"] + [p["성명"] for p in people])
    ws.append(["생년월일"] + [p["생년월일"] for p in people])
    for a, std in ATTS + ITEMS:
        ws.append([std] + [_num(p[a]) for p in people])
    ws.append(["지급총액"] + [_num(p["지급액 계"]) for p in people])
    for a, std in DEDS:
        ws.append([std] + [_num(p[a]) for p in people])
    ws.append(["공제총액"] + [_num(p["공제액 계"]) for p in people])
    ws.append(["실지급액"] + [_num(p["실수령액"]) for p in people])
    p3 = os.path.join(outdir, "카페소라결_급여대장_2026-11_S3_전치형.xlsx"); wb.save(p3)
    made.append((p3, "새 양식: 전치형 (직원이 열)"))

    # S4 카드형: 시트 하나 = 직원 한 명, 지급항목·공제항목 라벨-값
    wb = openpyxl.Workbook(); wb.remove(wb.active)
    for p in people:
        ws = wb.create_sheet(p["성명"])
        ws.append([t]); ws.append([])
        ws.append(["성명", p["성명"], "생년월일", p["생년월일"]])
        ws.append([])
        ws.append(["지급항목", "금액", "공제항목", "금액"])
        L = [(std, _num(p[a])) for a, std in ITEMS] + [("지급총액", _num(p["지급액 계"]))]
        R = [(std, _num(p[a])) for a, std in DEDS] + [("공제총액", _num(p["공제액 계"]))]
        for k in range(max(len(L), len(R))):
            l = L[k] if k < len(L) else ("", None)
            rr = R[k] if k < len(R) else ("", None)
            ws.append([l[0], l[1], rr[0], rr[1]])
        ws.append([])
        ws.append(["실지급액", _num(p["실수령액"])])
    p4 = os.path.join(outdir, "카페소라결_급여대장_2026-11_S4_카드형.xlsx"); wb.save(p4)
    made.append((p4, "새 양식: 카드형 (시트 = 직원)"))
    return made


# ───────────────────────── 실행·집계

def measure(path, truth):
    res = _read(path)
    recs = res.records
    c = Counter(r.status for r in recs)
    wrong = [r.employee.name for r in recs
             if r.status == Status.CONFIRMED and (_key(r) not in truth or truth[_key(r)] != _sig(r))]
    same = sum(1 for r in recs if _key(r) in truth and truth[_key(r)] == _sig(r))
    return {"n": len(recs), "ok": c[Status.CONFIRMED], "hold": c[Status.REVIEW], "ex": c[Status.EXCLUDED],
            "wrong": wrong, "same": same, "records": recs, "skipped": res.skipped}


def run(keep=False, out=OUT, quiet=False):
    shutil.rmtree(out, ignore_errors=True)
    files = os.path.join(out, "files"); os.makedirs(files)
    rows = []

    def add(group, label, path, truth, base_ok):
        m = measure(path, truth)
        m.update(group=group, label=label, file=os.path.basename(path), base_ok=base_ok)
        rows.append(m)

    for fname, layout in BASES:
        src = os.path.join(RAW, fname)
        base = _read(src)
        truth = {_key(r): _sig(r) for r in base.records}
        base_ok = sum(r.status == Status.CONFIRMED for r in base.records)
        add(layout, "원본 그대로", src, truth, base_ok)
        stem, ext = os.path.splitext(fname)
        for vname, mapping in list(RENAMES.items()) + [("금액에 '원'", None)]:
            dst = os.path.join(files, f"{stem}_{vname.replace(' ', '').replace('→', '-').replace(chr(39), '')}{ext}")
            fn = variant_csv if ext == ".csv" else variant_xlsx
            n = fn(src, dst, mapping=mapping, won=mapping is None)
            if mapping is not None and n == 0:
                continue                              # 이 파일엔 바꿀 헤더가 없음 (예: 카드형의 성명 라벨 없는 경우)
            add(layout, vname, dst, truth, base_ok)
    for fname, layout in AS_IS:
        src = os.path.join(RAW, fname)
        base = _read(src)
        add(layout, "원본 그대로 (PDF는 변형 안 함)", src, {_key(r): _sig(r) for r in base.records},
            sum(r.status == Status.CONFIRMED for r in base.records))
    cafe = _read(os.path.join(RAW, "카페소라결_급여대장_2026-11.csv"))
    ctruth = {_key(r): _sig(r) for r in cafe.records}
    for path, label in new_formats(files):
        add("새 양식", label, path, ctruth, 5)
    # 다른 파일 형식 (tests/data/formats, make_fixtures로 만든 것): 워드·한글·옛 엑셀·그림·스캔본
    for path in sorted(glob.glob(os.path.join(FIXTURES, "*"))):
        ext = os.path.splitext(path)[1].lower()
        ocr = ext in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp") or "스캔" in os.path.basename(path)
        label = FORMAT_LABEL.get(os.path.basename(path).split("_")[-1].split(".")[0], ext)
        if label == "한글":
            label = f"한글 {ext}"
        add("다른 형식", label + (" (OCR)" if ocr else ""), path, ctruth, 0 if ocr else 5)

    report = _report(rows)
    with open(os.path.join(out, "report.md"), "w", encoding="utf-8") as f:
        f.write(report)
    if not keep:
        shutil.rmtree(files, ignore_errors=True)
    if not quiet:
        print(report)
    return rows


def _report(rows):
    tot = Counter()
    lines = ["| 배치 | 변형 | 읽은 직원 | 확정 | 보류 | 틀린 확정 | 정답과 같은 값 | 원본 확정 |", "|---|---|---:|---:|---:|---:|---:|---:|"]
    for m in rows:
        zero = m["n"] == 0
        lines.append(f"| {m['group']} | {m['label']} | {'**0 (표 못 찾음)**' if zero else m['n']} | {m['ok']} | {m['hold']} | "
                     f"{'**' + str(len(m['wrong'])) + '**' if m['wrong'] else 0} | {m['same']} | {m['base_ok']} |")
        tot["files"] += 1; tot["zero"] += zero; tot["wrong"] += len(m["wrong"])
        tot["full"] += (m["ok"] >= m["base_ok"] and not zero)
    head = (f"파일 {tot['files']}개 · 틀린 확정 **{tot['wrong']}건** · 표를 못 찾음(0건) **{tot['zero']}개** · "
            f"원본만큼 확정 {tot['full']}개\n\n")
    return head + "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--keep", action="store_true", help="만든 변형 파일을 outputs/stress/files 에 남김")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    run(keep=a.keep)


if __name__ == "__main__":
    main()
