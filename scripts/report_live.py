"""외부 호출 없이 실험 장부를 다시 합산한다. 생성한 보고서는 로컬에만 둔다."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.bench_live import OUT, read_rows
from jober_payroll.llm.usage import Usage

KST = timezone(timedelta(hours=9))
FIELDS = ("tokens_in", "cached", "written", "tokens_out", "reasoning")


def dollars(n):
    return f"{Decimal(n)/10**9:.9f}"


def audit(folder):
    requests = read_rows(folder/"requests.jsonl")
    starts, ends, groups, totals = {}, {}, defaultdict(Counter), defaultdict(Counter)
    for row in requests:
        req = row["request"]
        name = row["group"]
        model = row["model"]
        target = (totals[model], groups[name])
        if row["event"] == "start":
            if req in starts:
                raise ValueError("중복 요청")
            starts[req] = row
            for c in target:
                c["requests"] += 1
            continue
        if req not in starts or req in ends or any(starts[req][k] != row[k] for k in ("group","model","endpoint")):
            raise ValueError("요청과 응답이 맞지 않음")
        ends[req] = row
        if row["event"] == "error":
            for c in target:
                c["errors"] += 1
                c["reserve"] += starts[req]["reserve"]
            continue
        if row["event"] != "done":
            raise ValueError("알 수 없는 이벤트")
        amounts = {k: row[k] for k in FIELDS}
        if "source" not in row:
            if Usage(**amounts).nanodollars(row["endpoint"], model) != row["nano"]:
                raise ValueError("OpenAI 단가 계산 불일치")
        for c in target:
            c.update(amounts)
            c["responses"] += 1
            c["nano"] += row["nano"]
            c["seconds"] += row["seconds"]
            c[row.get("source","표준단가")] += 1
    for req in starts.keys() - ends.keys():
        row = starts[req]
        totals[row["model"]]["unknown"] += 1
        groups[row["group"]]["unknown"] += 1
    return totals, groups


def section(provider, folder):
    models, groups = audit(folder)
    lines = [f"## {provider}", "",
             "| 모델 | 요청 | 정상 | 오류 | 미완료 | 총 입력 | 캐시 읽기 | 캐시 쓰기 | 출력 | 추론 | 금액(USD) |",
             "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    sums = sum(models.values(), Counter())
    for model, c in [*models.items(), ("합계", sums)]:
        nums = " | ".join(f"{c[k]:,}" for k in ("requests", "responses", "errors", "unknown", *FIELDS))
        lines.append(f"| {model} | {nums} | {dollars(c['nano'])} |")
    if sums["errors"] or sums["unknown"]:
        lines.extend(["", "**오류·미완료 요청의 청구 여부는 별도 확인이 필요합니다.** "
                      f"오류 요청의 사전 예약금 {dollars(sums['reserve'])} USD는 예산에서 계속 차감하며 실측 합계에서는 뺍니다."])
    balances = read_rows(folder/"balance.jsonl")
    if balances:
        first, last = balances[0]["balance"], balances[-1]["balance"]
        delta = Decimal(first)-Decimal(last)
        lines.extend(["", f"잔액 조회 시점 기준 {first} → {last} USD, 감소액 {delta:f} USD. "
                      f"응답 비용 {sums['usage.cost']}회와 시점별 공개 단가 {sums['catalog']}회를 합산했습니다. "
                      "잔액 갱신 지연·반올림·다른 사용자의 지출로 차이가 날 수 있습니다."])
    lines.extend(["", "| 구분 | 시드 / 양식 | 유형 | 모드 | 판독 경로 | 원본 일치 / 읽음 / 대상 | 오확정 | 외부 요청 | 응답 대기(초) | 금액(USD) |",
                  "|---|---|---|---|---|---:|---:|---:|---:|---:|"])
    for r in read_rows(folder/"results.jsonl"):
        g = groups.pop(r["group"], Counter())
        status = " 중단" if r["stopped"] else ""
        if not g["requests"] and r["mode"] != "rule" and r["trigger"]:
            status += " 호출 전 종료"
        models = r.get("models", {})
        path = r.get("selected") or "미선택"
        if models:
            path = {"decisions":models["decisions"], "react":models["responses"]}.get(path, path)
        lines.append(f"| {r['label']}{status} | {r['seed']} / {r['style']} | {r['kind']} | {r['mode']} | {path} "
                     f"| {r['exact']} / {r['read']} / {r['target']} | {r['wrong_confirmed']} | {g['requests']} "
                     f"| {g['seconds']:.2f} | {dollars(g['nano'])} |")
    if groups:
        lines.extend(["", f"결과가 기록되기 전인 {len(groups)}개 실험의 요청도 위 합계에 포함했습니다."])
    return lines + [""], sums


def report(root=OUT.parent):
    lines = ["# 합성 급여표 실험비와 판독 결과", "", datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST"),
             "", "이번 실험의 추정치입니다. 결제 명세·구독료·개인 Codex 사용량·Render 비용을 포함하지 않습니다. "
             "캐시 읽기와 쓰기는 총 입력에, 추론은 출력에 포함됩니다. 외부 요청은 분할 전송을 포함합니다. "
             "대기 시간은 추론 HTTP 요청의 합계입니다. 카탈로그 조회와 로컬 검산 시간은 제외합니다.", ""]
    for title, subdir in (("OpenAI", "live"), ("OpenGateway", "gateway")):
        section_lines, sums = section(title, root/subdir)
        lines.extend(section_lines)
        print(title, sums["requests"], "USD", dollars(sums["nano"]), "errors", sums["errors"], "unknown", sums["unknown"])
    lines.extend(["원본 일치는 이름·생년월일·사업장·귀속월·지급일과 지급·공제 4항목, 세 합계의 원 단위 값 및 금액별 원본 좌표를 모두 대조한 인원입니다. "
                  "판독할 수 없는 무범례 코드는 정답을 내부에만 두고 오확정 여부를 별도로 봅니다. 중복 실험과 규칙만 실행된 행을 일괄 정확도로 해석하지 않습니다.",
                  "", "[OpenAI 단가](https://developers.openai.com/api/docs/pricing) · "
                  "[Decisions](https://developers.openai.com/api/docs/guides/decisions) · "
                  "[캐시](https://developers.openai.com/api/docs/guides/prompt-caching) · "
                  "[OpenGateway 모델](https://apis.opengateway.ai/v1/models) · "
                  "[잔액](https://opengateway.ai/docs/platform/billing)", ""])
    tmp = root/"cost.md.tmp"
    tmp.write_text("\n".join(lines), encoding="utf8")
    tmp.replace(root/"cost.md")


if __name__ == "__main__":
    report()
