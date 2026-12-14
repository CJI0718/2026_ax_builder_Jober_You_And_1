"""가상 엑셀의 원본 오류 → 재검산 → PDF → 모의 발송까지 검증한다. 외부 모델·메일은 꺼 둔다."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from decimal import Decimal
import io
from pathlib import Path
import random
import tempfile
import time

import pymupdf

from pt import prepare, require


FIELDS = {"지급총액": "gross", "공제총액": "deduction_total", "실지급액": "net", "기본급": "지급:기본급",
          "식대": "지급:식대", "소득세": "공제:소득세", "지방소득세": "공제:지방소득세"}


def trial(run, c, folder, rng, idx, stats):
    from jober_payroll import workbook_trials as w, delivery
    from jober_payroll.schema import Status

    truth = w.case(rng, idx)
    data = deepcopy(truth)
    pos = rng.randrange(len(data.rows)) if data.style != "동명이인" else rng.choice([0, len(data.rows) - 1])
    field = list(FIELDS)[(idx + idx // len(w.STYLES)) % len(FIELDS)]
    person = truth.rows[pos]
    expected = person[field]
    delta = rng.choice([1, 7, 500, 10_000, 100_000])
    if delta < expected and rng.randrange(2):
        delta = -delta
    data.rows[pos][field] += delta
    path, _ = w.workbook(folder, data, idx, False)
    upload = c.post("/upload", data={"file": (io.BytesIO(path.read_bytes()), path.name)})
    require(upload.status_code == 302, "업로드")
    index = run.STATE["index"]
    rows = {rec.row_source.row: rec for _, rec in index.values()}
    require(len(index) == len(rows) == len(data.rows), "직원 누락 또는 중복")
    for row, rec in rows.items():
        errors = w.mismatch(rec, data)
        require(not errors, f"판독 {row}행 {errors}")
        if row != pos + data.first:
            require(rec.status == Status.CONFIRMED, f"다른 직원 {row}행 {rec.questions}")
    old = rows[pos + data.first]
    rid = old.record_id
    pdf = f"/statement/{rid}.pdf"
    require(old.status == Status.REVIEW and c.get(pdf).status_code == 403, "수정 전 PDF 차단")
    page = c.get(f"/review/{rid}").text
    require('class="balance-line' in page and f"{abs(delta):,}원 차이" in page, "차액 표시")

    def send(version, result):
        request = {"rid": rid, "channel": "이메일", "version_" + rid: version,
                   "contact_" + rid: "dummy@example.test"}
        require(c.post("/send", data=request).status_code == 302, "전송 요청")
        log = run.read_log()
        require(log[-1]["result"].startswith(result), f"{result} 예상, 결과 {log[-1]['result']}")

    def edit(rec, value):
        form = {"revision": run._review_revision(rec), "op": "set_amount", "target": FIELDS[field],
                "value": f"{value:,}", "reason": "연습용 회신 대조"}
        require(c.post(f"/review/{rid}/act", data=form).status_code == 302, "수정 요청")
        return run.STATE["index"][rid][1]

    send(delivery.version(old), "차단")
    first = edit(old, expected + 13)
    require(first.status == Status.REVIEW and c.get(pdf).status_code == 403, "첫 수정 후 PDF 차단")
    final = edit(first, expected)
    require(final.status == Status.CONFIRMED, f"수정 후 보류 {final.questions}")
    for _, rec in run.STATE["index"].values():
        errors = w.mismatch(rec, truth)
        require(not errors, f"재검산 {rec.row_source.row}행 {errors}")
    value = (getattr(final, FIELDS[field]) if ":" not in FIELDS[field] else
             next(i.amount for i in final.items if i.name_raw == field))
    require(Decimal(value.edit["orig"]) == expected + delta and
            Decimal(value.edit["previous"]) == expected + 13, "이력")
    page = c.get(pdf)
    require(page.status_code == 200, "PDF 출력")
    with pymupdf.open(stream=page.data, filetype="pdf") as doc:
        statement = "".join(doc[0].get_text().split())
        require(len(doc) == 1 and person["성명"] in statement and "연습용회신" not in statement, "직원 PDF")
        for label in FIELDS:
            require(f"{person[label]:,}" in statement, f"PDF {label}")
    send(delivery.version(first), "차단")
    send(delivery.version(final), "모의 발송 완료")
    send(delivery.version(final), "차단")
    sent = [x for x in run.read_log() if x["result"].startswith("모의 발송 완료")]
    require(len(sent) == 1 and sent[0]["record_id"] == rid and sent[0]["name"] == person["성명"]
            and sent[0]["birth"] == person["생년월일"].isoformat() and sent[0]["period"] == truth.period
            and Decimal(sent[0]["net"]) == person["실지급액"], "모의 이력")
    stats.update({"파일": 1, "직원": len(rows), "동명이인 파일": int(data.style == "동명이인"),
                  "단위 환산 파일": int(data.style in w.UNITS), "1원 차이": int(abs(delta) == 1),
                  "직원 PDF": 1, "PDF 차단": 2, "모의 발송": 1, "발송 차단": 3})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=105)
    parser.add_argument("--seed", type=int, default=6205)
    args = parser.parse_args()
    rng = random.Random(args.seed)
    stats = Counter()
    start = time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        run = prepare(folder)
        run.app.testing = True
        for path in (run.UPLOADS, run.SEND_LOG, run.REVIEW_DIR):
            require(folder in Path(path).resolve().parents, "임시 폴더에서만 검증")
        for idx in range(args.count):
            c = run.app.test_client()
            try:
                trial(run, c, folder, rng, idx, stats)
            except Exception as e:
                from jober_payroll.workbook_trials import STYLES
                print("실패", args.seed, idx, STYLES[idx % len(STYLES)], type(e).__name__, str(e)[:120], flush=True)
                stats["실패"] += 1
            require(c.post("/reset").status_code == 302 and not run.STATE["index"], "임시자료 초기화")
            if (idx + 1) % 30 == 0 or idx + 1 == args.count:
                print(args.seed, idx + 1, dict(stats), f"{time.monotonic() - start:.1f}초", flush=True)
    if stats["실패"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
