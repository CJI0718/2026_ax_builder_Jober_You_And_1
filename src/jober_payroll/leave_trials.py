"""같은 시트의 급여 표와 옆 연차표가 서로 다른 순서와 인원일 때 이름과 금액의 연결을 검사한다."""
from __future__ import annotations

from collections import Counter
from dataclasses import replace
import random

from openpyxl import Workbook

from . import pipeline
from .llm import assist, config
from .random_ledgers import _script
from .extract import FileResult
from .schema import Status
from .sheet_trials import _sheet
from .workbook_trials import case, mismatch

SCENARIOS = ("왼쪽", "오른쪽", "짧은 명단", "긴 명단")


def sample(folder, seed, i):
    rng = random.Random(f"{seed}-{i}")
    scenario = SCENARIOS[i % len(SCENARIOS)]
    data = case(rng, 1 if i % 3 == 0 else 0)
    left = scenario == "왼쪽" or (scenario != "오른쪽" and rng.choice([True, False]))
    gap = rng.randint(1, 3)
    if left:
        data = replace(data, cols={k: c + gap + 4 for k, c in data.cols.items()})
    c = 1 if left else max(data.cols.values()) + gap + 1
    book = Workbook()
    sheet = book.active
    spec = _sheet(sheet, data, {k: k for k in data.cols})
    if left and i % 8 >= 4:
        sheet.cell(1, min(data.cols.values()), sheet["A1"].value)
        sheet["A1"].value = None
    top = data.first - 1
    title = rng.choice(["[참고] 잔여연차 현황", "연차 사용 현황", "연차 관리표", "참고용 연차 일수"])
    sheet.cell(top - 1, c, title)
    labels = [rng.choice(names) for names in [("성명", "이름"), ("총연차", "발생연차"), ("사용", "사용일수"), ("잔여", "잔여일수")]]
    for j, text in enumerate(labels):
        sheet.cell(top, c + j, text)
    names = [r["성명"] for r in data.rows]
    names = names[1:] + names[:1]
    if scenario == "짧은 명단":
        names = names[:-2]
    elif scenario == "긴 명단":
        names += ["황다정", "탁솔비"]
    for j, name in enumerate(names):
        total = rng.randint(12, 26)
        used = rng.randint(0, total * 2) / 2
        for k, v in enumerate([name, total, used, total - used]):
            sheet.cell(data.first + j, c + k, v)
    path = folder / f"side_{i}.xlsx"
    book.save(path)
    book.close()
    return scenario, path, data, spec, c


def trial(folder, mode, scenario, path, data, spec):
    if mode == "rule":
        res = pipeline.process_file(str(path))
        summary = {}
    else:
        # 명확한 표는 실제 앱에서 보조 경로를 건너뛴다. 두 배치 경로 자체도 검사하도록 빈 결과에서 출발한다.
        res = FileResult(path.name, "xlsx")
        summary = assist.assist(str(path), res, transport=_script(spec, "정상"), log_dir=str(folder / mode),
                                cfg=config.Config(mode=mode, cache=False)) or {}
        pipeline.verify_all(res.records)
    pipeline.finish([res])
    counts = Counter(r.row_source.row for r in res.records if r.row_source)
    exact = wrong = 0
    errors = Counter()
    for r in res.records:
        issues = mismatch(r, data)
        if r.row_source and counts[r.row_source.row] > 1:
            issues.append("중복")
        if any(any(label in q for label in ("총연차", "발생연차", "'사용", "'잔여")) for q in r.questions):
            issues.append("연차표 혼입")
        errors.update(issues)
        exact += not issues
        wrong += bool(issues) and r.status == Status.CONFIRMED
    return dict(scenario=scenario, mode=mode, target=len(data.rows), read=len(res.records), exact=exact,
                confirmed=sum(r.status == Status.CONFIRMED for r in res.records), wrong_confirmed=wrong,
                exceptions=res.errors, errors=errors, file=path.name, source=summary.get("source", "규칙"))


def run(folder, seed, count):
    for i in range(count):
        scenario, path, data, spec, _ = sample(folder, seed, i)
        for mode in ("rule", "cascade", "react"):
            yield trial(folder, mode, scenario, path, data, spec)
