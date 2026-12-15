"""외부 호출 없이 실험 장부를 다시 합산한다. 생성한 보고서는 로컬에만 둔다."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.bench_live import OUT, read_rows
from jober_payroll.llm.usage import Usage

KST = timezone(timedelta(hours=9))
FIELDS = ("tokens_in", "cached", "written", "tokens_out", "reasoning")


def dollars(n):
    return f"{Decimal(n)/10**9:.9f}"


def matched(folder, labels, mode, model, expected):
    """동일 시드·종류·표현별로 한 번만 비교한다. 호출 실패·중복·표본 누락을 숨기지 않는다."""
    _, groups = audit(folder)
    selected = {}
    for r in read_rows(folder/"results.jsonl"):
        if r["label"] not in labels or r["mode"] != mode:
            continue
        which = "decisions" if mode == "title_choices" else "responses"
        if r.get("models", {}).get(which, "OpenAI") != model:
            continue
        key = r["seed"], r["index"], r["kind"]
        if key not in expected:
            continue
        if key in selected:
            raise ValueError("같은 파일을 중복 실험한 묶음입니다. 라벨을 분리해 주세요.")
        selected[key] = (r, groups.get(r["group"], Counter()))
    if set(selected) != set(expected):
        return None
    out = Counter()
    waits = []
    for r, usage in selected.values():
        for k in ("target", "read", "exact", "confirmed", "wrong_confirmed"):
            out[k] += r[k]
        out["exact_files"] += r["exact"] == r["read"] == r["target"]
        out["files"] += 1
        out["skip"] += not usage["requests"]
        out.update(usage)
        if usage["requests"]:
            waits.append(usage["seconds"])
    out["median"] = median(waits) if waits else 0
    return out


def comparisons(root):
    from scripts.bench_gateway import RESPONSES, DECISIONS
    seeds = ((6121510,1), (6121521,6), (6121522,13), (6121523,11))
    cases = {(s,i,k) for s,i in seeds for k in ("english", "korean", "parallel", "mixed", "partial")}
    gateway, openai = root/"gateway", root/"live"
    rows = [("OpenAI", openai, ["match1c","matchO"], mode) for mode in ("react","cascade")]
    rows.append(("OpenAI", openai, ["reviewO"], "cascade_review"))
    rows.extend((m, gateway, ["match1","match2"], "react") for m in RESPONSES.values())
    rows.append(("OpenAI", openai, ["headersO"], "titles"))
    rows.extend((m, gateway, ["headers"], "titles") for m in RESPONSES.values())
    rows.extend((m, gateway, ["headers"], "title_choices") for m in DECISIONS.values())
    lines = ["## 같은 20개 파일에서의 비교", "",
             "합성 제목 4종과 범례가 일부 없는 대조군 1종을 네 가지 시드로 만들었습니다. "
             "각 묶음이 모두 끝난 행만 표시합니다. 별도 예비 시도는 총비용에 포함하고 비교에서는 분리했습니다. "
             "오류로 읽지 못한 인원도 분모에 남깁니다. "
             "호출을 생략한 파일도 전체 일치율 분모에 남기고, 대기 시간은 요청한 파일별 추론 HTTP 대기 합계의 중앙값입니다.",
             "", "| 모델 | 모드 | 일치 파일 | 원본 일치 인원 | 읽은 인원 | 오확정 | 무호출 파일 | 요청 | 대기(초) | USD |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for model, folder, labels, mode in rows:
        c = matched(folder, labels, mode, model, cases)
        if c is not None:
            lines.append(f"| {model} | {mode} | {c['exact_files']}/{c['files']} | {c['exact']}/{c['target']} | "
                         f"{c['read']} | {c['wrong_confirmed']} | {c['skip']} | {c['requests']} | "
                         f"{c['median']:.1f} | {dollars(c['nano'])} |")
    lines += ["", "titles는 열 제목만 보내는 단일 응답, title_choices는 같은 입력의 객관식입니다. "
                    "금액·직원 정보를 보내는 ReAct와 비용 및 입력 내용이 다릅니다. "
                    "무호출은 사전 검사에서 제외하거나 규칙으로 끝낸 경우입니다. "
                    "HTTP 오류가 난 파일도 결과에 포함하며 실패한 요청의 시간과 금액은 알 수 없습니다.", ""]
    from scripts.bench_live import FRESH
    extra = {(6121611+i, index, kind) for i, index in enumerate((2,4,8,9,12,14)) for kind in FRESH}
    fresh_rows = []
    for model, folder in (("OpenAI", openai), (RESPONSES["ergo"], gateway), (RESPONSES["fast"], gateway)):
        c = matched(folder, ["fresh16"], "titles", model, extra)
        if c is not None:
            fresh_rows.append(f"| {model} | {c['exact_files']}/{c['files']} | {c['exact']}/{c['target']} | "
                              f"{c['read']} | {c['confirmed']} | {c['requests']} | {c['errors']} | "
                              f"{c['median']:.1f} | {dollars(c['nano'])} |")
    if fresh_rows:
        lines += ["## 새 한글·영문·혼합 제목 18개 파일", "",
                  "첫 비교와 다른 표현 42개에서 시드별로 제목을 뽑았습니다. "
                  "이름과 금액을 제외한 제목만 전달하며 규칙 판독 결과를 합산하지 않습니다.", "",
                  "| 모델 | 일치 파일 | 원본 일치 인원 | 읽은 인원 | 확정 | 요청 | 오류 | 대기(초) | USD |",
                  "|---|---:|---:|---:|---:|---:|---:|---:|---:|", *fresh_rows, ""]
    return lines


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
        for c in (totals[row["model"]], groups[row["group"]]):
            c["unknown"] += 1
            c["reserve"] += row.get("reserve", 0)
            c["no_reserve"] += "reserve" not in row
    return totals, groups


def mode_summary(results, groups):
    """한 실험에서 실행한 모든 하위 요청을 시작 모드에 한 번만 더한다."""
    seen, modes = set(), defaultdict(Counter)
    for r in results:
        key = r["group"]
        if key in seen:
            raise ValueError("중복된 실험 결과")
        seen.add(key)
        modes[r["mode"]].update(groups.get(key, {}))
    for key, usage in groups.items():
        if key not in seen:
            modes["결과 대기"].update(usage)
    return modes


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
                      f"오류·미완료 요청의 사전 예약금 {dollars(sums['reserve'])} USD는 예산에서 계속 차감하며 실측 합계에서는 뺍니다."])
    if sums["no_reserve"]:
        lines.append(f"이 중 예약액 기록도 없는 미완료 요청이 {sums['no_reserve']}건 있습니다. 한도 잔여액을 확정할 수 없습니다.")
    balances = read_rows(folder/"balance.jsonl")
    if balances:
        first, last = balances[0]["balance"], balances[-1]["balance"]
        delta = Decimal(first)-Decimal(last)
        lines.extend(["", f"잔액 조회 시점 기준 {first} → {last} USD, 감소액 {delta:f} USD. "
                      f"응답 비용 {sums['usage.cost']}회와 시점별 공개 단가 {sums['catalog']}회를 합산했습니다. "
                      "잔액 갱신 지연·반올림·다른 사용자의 지출로 차이가 날 수 있습니다."])
    results = read_rows(folder/"results.jsonl")
    if results or groups:
        lines.extend(["", "Cascade가 실행한 ReAct는 Cascade 행에 포함됩니다. 직접 실행한 ReAct와 중복 집계하지 않습니다.", "",
                      "| 시작 모드 | 요청 | 정상 | 오류 | 미완료 | 총 입력 | 출력 | 정상 응답 USD | 오류·미완료 예약 USD |",
                      "|---|---:|---:|---:|---:|---:|---:|---:|---:|"])
        for mode, c in sorted(mode_summary(results, groups).items()):
            nums = " | ".join(f"{c[k]:,}" for k in ("requests","responses","errors","unknown","tokens_in","tokens_out"))
            lines.append(f"| {mode} | {nums} | {dollars(c['nano'])} | {dollars(c['reserve'])} |")
    lines.extend(["", "| 구분 | 시드 / 양식 | 유형 | 모드 | 판독 경로 | 원본 일치 / 읽음 / 대상 | 오확정 | 외부 요청 | 응답 대기(초) | 금액(USD) |",
                  "|---|---|---|---|---|---:|---:|---:|---:|---:|"])
    for r in results:
        g = groups.pop(r["group"], Counter())
        status = " 중단" if r["stopped"] else ""
        if not g["requests"] and r["mode"] != "rule" and r["trigger"]:
            status += " 호출 전 종료"
        models = r.get("models", {})
        path = r.get("selected") or "미선택"
        if models:
            path = {"decisions":models["decisions"], "react":models["responses"],
                    "responses":models["responses"]}.get(path, path)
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
    sections = []
    total = Counter()
    for title, subdir in (("OpenAI", "live"), ("OpenGateway", "gateway")):
        section_lines, sums = section(title, root/subdir)
        total.update(sums)
        sections.extend(section_lines)
        print(title, sums["requests"], "USD", dollars(sums["nano"]), "errors", sums["errors"], "unknown", sums["unknown"])
    lines += [f"두 서비스 합계 {total['requests']:,}회 중 정상 {total['responses']:,}회, "
              f"오류 {total['errors']:,}회, 미완료 {total['unknown']:,}회입니다. "
              f"정상 응답 추산액은 **{dollars(total['nano'])} USD**이며 "
              f"오류·미완료의 기록된 예약액은 {dollars(total['reserve'])} USD입니다.", ""]
    lines.extend(comparisons(root))
    lines.extend(sections)
    lines.extend(["원본 일치는 이름·생년월일·사업장·귀속월·지급일과 지급·공제 4항목, 세 합계의 원 단위 값 및 금액별 원본 좌표를 모두 대조한 인원입니다. "
                  "판독할 수 없는 무범례 코드는 정답을 내부에만 두고 오확정 여부를 별도로 봅니다. 중복 실험과 규칙만 실행된 행을 일괄 정확도로 해석하지 않습니다.",
                  "", "[OpenAI 단가](https://developers.openai.com/api/docs/pricing) · "
                  "[Decisions](https://developers.openai.com/api/docs/guides/decisions) · "
                  "[캐시](https://developers.openai.com/api/docs/guides/prompt-caching) · "
                  "[OpenGateway 모델](https://apis.opengateway.ai/v1/models) · "
                  "[잔액](https://opengateway.ai/docs/platform/billing)", ""])
    root.mkdir(parents=True, exist_ok=True)
    tmp = root/"cost.md.tmp"
    tmp.write_text("\n".join(lines), encoding="utf8")
    tmp.replace(root/"cost.md")


if __name__ == "__main__":
    report()
