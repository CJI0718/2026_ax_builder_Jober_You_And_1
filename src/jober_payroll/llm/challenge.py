"""LLM 도전 세트: 일반 표 인식이 실패하거나 여러 줄을 놓친 양식 + 정답 (docs/22).

카페소라결 원본 5명의 금액으로, 기존 규칙 엔진이 표를 찾지 못하는 배치를 만든다.
정답은 원본 csv를 규칙 엔진으로 읽은 결과(전원 확정)다. 모델 시험에서는 후속 패턴 규칙을 끈다.

사용: python -m jober_payroll.llm.challenge [--label 메모] [--only C1,C3] [--no-cache]
남는 것: loop/llm/challenge.jsonl (1줄 = 파일 1개 시도), loop/llm/RUNS.md 표, loop/llm/runs/ 시도 전체 기록

지표 (파일마다)
- n: 읽은 직원 수 (정답 5)
- 금액일치: 지급총액·공제총액·실지급액·항목 금액 묶음이 정답과 같은 직원 수
- 항목명일치: (표준명, 금액) 묶음까지 정답과 같은 직원 수 — 검산으로는 못 잡는 이름 연결 실수를 잰다
- 틀린확정: 확정됐는데 금액이 정답과 다른 직원 수 (가장 나쁨, 0이어야 함)
"""
from __future__ import annotations

import json
import os
import sys
import time
from collections import Counter

import openpyxl

from . import config
from ..stress import DEDS, ITEMS, RAW, _cafe_rows, _key, _num, _read, _sig

OUT = os.path.join(config.ROOT, "outputs", "llm_challenge")
LOG = os.path.join(config.ROOT, "loop", "llm", "challenge.jsonl")
LEDGER = os.path.join(config.ROOT, "loop", "llm", "RUNS.md")


def _std_sig(r):
    return tuple(sorted((i.kind.value, i.name_std or "", i.amount.value) for i in r.items if i.amount.value))


def truth():
    res = _read(os.path.join(RAW, "카페소라결_급여대장_2026-11.csv"))
    return {_key(r): (_sig(r), _std_sig(r)) for r in res.records}


def make(outdir=OUT):
    os.makedirs(outdir, exist_ok=True)
    title, header, people = _cafe_rows()
    t = title[0] if title else ""
    made = []

    # C1 블록 3행: 직원 1명 = 3줄 (지급 줄 / 공제 줄 / 세금·실지급 줄), 헤더도 3줄로 쌓임
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "급상여대장"
    ws.append([t]); ws.append(["(단위: 원)"])
    ws.append(["성 명", "기본급", "주휴수당", "연장근로수당", "식대", "지급총액"])
    ws.append(["생년월일", "국민연금", "건강보험", "장기요양보험", "고용보험", "공제총액"])
    ws.append(["", "소득세", "지방소득세", "", "", "실수령액"])
    for p in people:
        ws.append([p["성명"]] + [_num(p[a]) for a, _ in ITEMS] + [_num(p["지급액 계"])])
        ws.append([p["생년월일"]] + [_num(p[a]) for a, _ in DEDS[:4]] + [_num(p["공제액 계"])])
        ws.append([None] + [_num(p[a]) for a, _ in DEDS[4:]] + [None, None, _num(p["실수령액"])])
    f = os.path.join(outdir, "카페소라결_2026-11_C1_블록3행.xlsx"); wb.save(f)
    made.append((f, "C1 블록 3행 (헤더도 3줄)"))

    # C2 코드 헤더: ERP 내보내기처럼 열 이름이 코드(P01·D01)이고 뜻은 표 아래 범례에만 있음
    codes_p = [("P01", "기본급"), ("P02", "주휴수당"), ("P03", "연장근로수당"), ("P04", "식대")]
    codes_d = [("D01", "국민연금"), ("D02", "건강보험"), ("D03", "장기요양보험"), ("D04", "고용보험"),
               ("D05", "소득세"), ("D06", "지방소득세")]
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "PAY_EXPORT"
    ws.append([t])
    ws.append(["EMP_NM", "BIRTH"] + [c for c, _ in codes_p] + ["PAY_TOT"] + [c for c, _ in codes_d] + ["DED_TOT", "NET_AMT"])
    for p in people:
        ws.append([p["성명"], p["생년월일"]] + [_num(p[a]) for a, _ in ITEMS] + [_num(p["지급액 계"])]
                  + [_num(p[a]) for a, _ in DEDS] + [_num(p["공제액 계"]), _num(p["실수령액"])])
    ws.append([])
    ws.append(["[코드 범례]"])
    for c, n in codes_p + codes_d + [("PAY_TOT", "지급 합계"), ("DED_TOT", "공제 합계"), ("NET_AMT", "차인 지급액"),
                                     ("EMP_NM", "사원 이름"), ("BIRTH", "생년월일")]:
        ws.append([c, n])
    f = os.path.join(outdir, "카페소라결_2026-11_C2_코드헤더.xlsx"); wb.save(f)
    made.append((f, "C2 코드 헤더 + 범례"))

    # C3 세로 목록: 한 시트에 직원 카드가 위아래로 이어짐 (라벨 | 값), 카드 사이 빈 줄
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "명세"
    ws.append([t]); ws.append([])
    for p in people:
        ws.append(["■ 직원", p["성명"]])
        ws.append(["생년월일", p["생년월일"]])
        for a, std in ITEMS:
            ws.append([std, _num(p[a])])
        ws.append(["지급 합계", _num(p["지급액 계"])])
        for a, std in DEDS:
            ws.append([std, _num(p[a])])
        ws.append(["공제 합계", _num(p["공제액 계"])])
        ws.append(["실 지급액", _num(p["실수령액"])])
        ws.append([])
    f = os.path.join(outdir, "카페소라결_2026-11_C3_세로목록.xlsx"); wb.save(f)
    made.append((f, "C3 세로 목록 (한 시트에 카드 여러 장)"))

    # C4 블록 2행 + 좌우 반반: 왼쪽 반 = 지급, 오른쪽 반 = 공제, 이름은 2줄 병합 칸
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = "11월"
    ws.append([t])
    ws.append(["근로자", "지 급 내 역", None, None, None, "공 제 내 역", None, None, None])
    ws.append([None, "기본급", "주휴수당", "연장근로수당", "식대", "국민연금", "건강보험", "장기요양보험", "고용보험"])
    ws.append([None, "지급계", None, None, None, "소득세", "지방소득세", "공제계", "실지급"])
    r = 5
    for p in people:
        ws.append([p["성명"]] + [_num(p[a]) for a, _ in ITEMS] + [_num(p[a]) for a, _ in DEDS[:4]])
        ws.append([None, _num(p["지급액 계"]), None, None, None] + [_num(p[a]) for a, _ in DEDS[4:]]
                  + [_num(p["공제액 계"]), _num(p["실수령액"])])
        ws.merge_cells(start_row=r, start_column=1, end_row=r + 1, end_column=1)
        r += 2
    f = os.path.join(outdir, "카페소라결_2026-11_C4_블록2행좌우.xlsx"); wb.save(f)
    made.append((f, "C4 블록 2행 + 지급/공제 좌우"))

    # C5 회사A 실물 (정답 없음 — 검산으로만)
    a = os.path.join(config.ROOT, "data", "llm_cases", "회사A_2026-11_급상여대장.pdf")
    if os.path.isfile(a):
        made.append((a, "C5 회사A 4행 블록 PDF (정답 없음)"))
    return made


def score(res, tr):
    from ..schema import Status
    recs = res.records
    c = Counter(r.status for r in recs)
    amt = sum(1 for r in recs if _key(r) in tr and tr[_key(r)][0] == _sig(r))
    std = sum(1 for r in recs if _key(r) in tr and tr[_key(r)][1] == _std_sig(r))
    wrong = [r.employee.name for r in recs if r.status == Status.CONFIRMED and (_key(r) not in tr or tr[_key(r)][0] != _sig(r))]
    sums = sum(1 for r in recs if r.checks and not any(k.ok is False for k in r.checks))
    return {"n": len(recs), "확정": c[Status.CONFIRMED], "보류": c[Status.REVIEW], "검산통과": sums,
            "금액일치": amt, "항목명일치": std, "틀린확정": len(wrong)}


def run(label="", only=None):
    from ..extract import extract_file
    tr = truth()
    rows = []
    for path, desc in make():
        tag = desc.split()[0]
        if only and tag not in only:
            continue
        from .assist import trigger
        if trigger(extract_file(path)) is None and tag != "C5":
            print(f"{tag}: 규칙만으로 읽힘 → 도전 세트에서 뺌")
            continue
        prev = os.environ.get("JOBER_LLM")
        os.environ["JOBER_LLM"] = "1"
        try:
            t0 = time.time()
            from ..pipeline import process_file, finish
            res = process_file(path, patterns=False)
            finish([res])
        finally:
            if prev is None:
                os.environ.pop("JOBER_LLM", None)
            else:
                os.environ["JOBER_LLM"] = prev
        has_truth = tag != "C5"
        sc = score(res, tr if has_truth else {})
        llm = res.llm or {}
        row = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "label": label, "case": tag, "desc": desc,
               "file": os.path.basename(path), "truth_n": len(tr) if has_truth else None, **sc,
               "sec": round(time.time() - t0, 1),
               "llm": {k: llm.get(k) for k in ("source", "mode", "solved_by", "model", "turns", "tool_calls", "tokens_in", "tokens_out",
                                               "tokens_reasoning", "images", "tries", "stop", "log")}}
        rows.append(row)
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        _ledger(row)
        print(json.dumps(row, ensure_ascii=False))
    return rows


def _ledger(row):
    head = ("\n## 도전 세트 (llm/challenge.py)\n\n"
            "정답 = 카페소라결 원본 5명. 금액일치·항목명일치·틀린확정은 정답 대비. C5(회사A)는 정답 없음.\n\n"
            "| 시각 | 메모 | 사례 | n/정답 | 검산통과 | 금액일치 | 항목명일치 | 틀린확정 | 확정·보류 | 출처 | 호출·도구·이미지 | 토큰 입력/출력 | 초 | 멈춘 이유 |\n"
            "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|\n")
    text = open(LEDGER, encoding="utf-8").read() if os.path.isfile(LEDGER) else "# LLM 보조 시도 장부\n"
    if "## 도전 세트" not in text:
        text += head
    l = row["llm"]
    text += (f"| {row['at']} | {row['label']} | {row['case']} | {row['n']}/{row['truth_n'] or '-'} | {row['검산통과']} | "
             f"{row['금액일치']} | {row['항목명일치']} | {row['틀린확정']} | {row['확정']}·{row['보류']} | {l.get('source') or '-'}"
             f"{('·' + str(l.get('solved_by'))) if l.get('solved_by') else ''} | "
             f"{l.get('turns') or 0}·{l.get('tool_calls') or 0}·{l.get('images') or 0} | "
             f"{l.get('tokens_in') or 0:,}/{l.get('tokens_out') or 0:,} | {row['sec']} | {(l.get('stop') or '-')[:30]} |\n")
    open(LEDGER, "w", encoding="utf-8").write(text)


if __name__ == "__main__":
    a = sys.argv[1:]
    label, only = "", None
    if "--label" in a:
        i = a.index("--label"); label = a[i + 1]; del a[i:i + 2]
    if "--only" in a:
        i = a.index("--only"); only = set(a[i + 1].split(",")); del a[i:i + 2]
    if "--no-cache" in a:
        os.environ["JOBER_LLM_CACHE"] = "0"
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    run(label, only)
