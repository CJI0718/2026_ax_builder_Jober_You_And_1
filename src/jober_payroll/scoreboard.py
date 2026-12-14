"""루프 점수표: 한 번 돌리면 지금 정규화 실력을 숫자 몇 개로 보여 주고, 문지기 검사(gate)를 한다.

사용: python -m jober_payroll.scoreboard            → 점수 한 줄 + outputs/loop/score.json
      python -m jober_payroll.scoreboard --tests    → pytest 전체까지 (약 2분)
      python -m jober_payroll.scoreboard --baseline → 지금 점수를 loop/baseline.json 으로 저장 (사람이 정할 때만)

문지기 검사 (하나라도 깨지면 그 회차 변경은 되돌린다 — LOOP.md):
  G1 틀린 확정 0 (스트레스 세트 + 탐침)          G2 표를 못 찾아 0건인 파일이 기준보다 늘지 않음
  G3 배포 15개 직원별 판정이 기준과 똑같음        G4 pytest 실패 0 (--tests 일 때)
  G5 원본만큼 확정 파일 수가 기준보다 줄지 않음
  (G1에는 함정 겹치기 탐침 — combos.py, 버릇 2~4개를 섞은 수백 개 — 의 틀린 확정도 들어간다)
  (22회차~ 다른 배포 파일 11개 바탕 겹치기 — combos_x.py, 568개 — 의 틀린 확정도 G1)
"""
from __future__ import annotations

import glob
import json
import os
import subprocess
import sys
import tempfile

from . import probes as P
from .schema import Status
from .stress import RAW, REPO, _key, _read, _sig

LOOP_DIR = os.path.join(REPO, "loop")
BASELINE = os.path.join(LOOP_DIR, "baseline.json")
OUT = os.path.join(REPO, "outputs", "loop")


def _import_probes():
    from . import probe_set  # noqa: F401  (탐침 등록)


def score_probes():
    _import_probes()
    truth = {_key(r): (_sig(r), r.status) for r in _read(os.path.join(RAW, P.BASE + ".csv")).records}
    out = []
    base_truth = truth
    for pr in P.PROBES:
        truth = {((pr.rename.get(n, n)), per): v for (n, per), v in base_truth.items()}
        d = tempfile.mkdtemp(prefix="probe_")
        if pr.pair:
            try:
                ok, why, nwrong, reask = pr.pair(d)
            except Exception as e:
                ok, why, nwrong, reask = False, f"오류 {type(e).__name__}: {e}"[:160], 0, 0
            out.append({"probe": pr.name, "ok": ok, "why": why, "wrong": nwrong, "n": 0, "reask": reask,
                        "gap": pr.known_gap, "since": pr.since, "pair": True})
            continue
        try:
            recs = _read(pr.build(d)).records
        except Exception as e:  # 읽다가 죽는 것도 실패
            out.append({"probe": pr.name, "ok": False, "why": f"오류 {type(e).__name__}: {e}"[:160],
                        "wrong": 0, "n": 0, "gap": pr.known_gap, "since": pr.since})
            continue
        if pr.validate:
            ok, why, nwrong = pr.validate(recs)
            out.append({"probe": pr.name, "ok": ok, "why": why, "wrong": nwrong, "n": len(recs),
                        "gap": pr.known_gap, "since": pr.since})
            continue
        wrong = [r.employee.name for r in recs if r.status == Status.CONFIRMED
                 and (pr.expect == "hold" or truth.get(_key(r), (None,))[0] != _sig(r)
                      or (pr.expect == "hold_only" and r.employee.name in pr.who))]
        held = sorted(r.employee.name for r in recs if r.status != Status.CONFIRMED)
        if pr.expect == "confirm":
            want_held = sorted(n for (n, _), (_, st) in truth.items() if st != Status.CONFIRMED)
            ok = len(recs) == len(base_truth) and not wrong and held == want_held
            why = "" if ok else f"읽음 {len(recs)}/{len(base_truth)}, 보류 {held}"
        elif pr.expect == "hold":
            ok = not wrong
            why = "" if ok else f"확정되면 안 되는데 확정: {wrong}"
        else:
            ok = not wrong and held == sorted(pr.who) and len(recs) == len(base_truth)   # 이름을 겹치게 바꾼 탐침도 사람 수는 원본대로
            why = "" if ok else f"보류 {held} (기대 {sorted(pr.who)}), 읽음 {len(recs)}"
        out.append({"probe": pr.name, "ok": ok, "why": why, "wrong": len(wrong), "n": len(recs),
                    "gap": pr.known_gap, "since": pr.since})
    return out


def score_samples():
    res = {}
    for p in sorted(glob.glob(os.path.join(RAW, "*"))):
        res[os.path.basename(p)] = sorted([r.employee.name, r.period or "", r.status.value] for r in _read(p).records)
    return res


def score_stress():
    from .stress import run
    rows = run(out=tempfile.mkdtemp(prefix="stress_"), quiet=True)
    return {"files": len(rows), "wrong": sum(1 for m in rows if m["wrong"]),
            "zero": sum(1 for m in rows if m["n"] == 0),
            "full": sum(1 for m in rows if m["ok"] >= m["base_ok"] and m["n"])}


def run_tests():
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=REPO,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    last = [l for l in r.stdout.splitlines() if "passed" in l or "failed" in l or "error" in l][-1:]
    line = last[0] if last else r.stdout[-200:]
    failed = 0
    for tok in ("failed", "error"):
        import re
        m = re.search(rf"(\d+) {tok}", line)
        failed += int(m.group(1)) if m else 0
    return {"line": line.strip("= "), "failed": failed, "code": r.returncode}


def score_combos():
    from .combos import score_combos as run, summary
    res = run()
    return {**summary(res), "bad": [r for r in res if not r["ok"]]}


def score_combos_x():
    """다른 배포 파일 11개 바탕 겹치기 (22회차~): 원본 그대로 읽은 결과와 같아야 함."""
    from .combos_x import score
    res = score()
    return {"n": len(res), "wrong": sum(1 for r in res if r["wrong"]), "off": sum(1 for r in res if not r["ok"]),
            "bad": [r for r in res if not r["ok"]]}


def collect(tests=False):
    s = {"stress": score_stress(), "probes": score_probes(), "samples": score_samples(), "combos": score_combos(),
         "combos_x": score_combos_x()}
    if tests:
        s["tests"] = run_tests()
    return s


def gate(s, base):
    bad = []
    pw = sum(p["wrong"] for p in s["probes"])
    cw = s.get("combos", {}).get("wrong", 0)
    xw = s.get("combos_x", {}).get("wrong", 0)
    if s["stress"]["wrong"] or pw or cw or xw:
        bad.append(f"G1 틀린 확정: 스트레스 {s['stress']['wrong']} · 탐침 {pw} · 겹치기 {cw} · 다른 파일 겹치기 {xw}")
    if base:
        if s["stress"]["zero"] > base["stress"]["zero"]:
            bad.append(f"G2 0건 파일 {base['stress']['zero']} → {s['stress']['zero']}")
        diff = [f for f in base["samples"] if base["samples"][f] != s["samples"].get(f)]
        if diff:
            bad.append(f"G3 배포 파일 판정 바뀜: {diff}")
        if s["stress"]["full"] < base["stress"]["full"]:
            bad.append(f"G5 원본만큼 확정 {base['stress']['full']} → {s['stress']['full']}")
    if "tests" in s and s["tests"]["failed"]:
        bad.append(f"G4 테스트 실패 {s['tests']['failed']}")
    return bad


def line(s):
    st, pr = s["stress"], s["probes"]
    ok = sum(1 for p in pr if p["ok"])
    gaps = sum(1 for p in pr if not p["ok"] and p["gap"])
    t = f" · 테스트 {s['tests']['line']}" if "tests" in s else ""
    pairs = [p for p in pr if p.get("pair")]
    if pairs:
        t = (f" | 두 달 탐침 {sum(1 for p in pairs if p['ok'])}/{len(pairs)} · 재질문 {sum(p['reask'] for p in pairs)}") + t
    if "combos" in s:
        c = s["combos"]
        x = s.get("combos_x")
        xs = f" | 다른 파일 겹치기 {x['n']}개: 틀린 확정 {x['wrong']} · 원본과 다름 {x['off']}" if x else ""
        t = f" | 겹치기 {c['n']}개: 틀린 확정 {c['wrong']} · 기대와 다름 {c['off']}" + xs + t
    return (f"스트레스 {st['files']}개: 틀린 확정 {st['wrong']} · 0건 {st['zero']} · 원본만큼 확정 {st['full']} | "
            f"탐침 {ok}/{len(pr)} 통과 (알려진 구멍 {gaps}){t}")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    tests = "--tests" in sys.argv
    s = collect(tests)
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "score.json"), "w", encoding="utf-8") as f:
        json.dump(s, f, ensure_ascii=False, indent=1)
    if "--baseline" in sys.argv:
        os.makedirs(LOOP_DIR, exist_ok=True)
        with open(BASELINE, "w", encoding="utf-8") as f:
            json.dump({k: s[k] for k in ("stress", "samples")}, f, ensure_ascii=False, indent=1)
        print("기준 저장:", BASELINE)
    base = json.load(open(BASELINE, encoding="utf-8")) if os.path.exists(BASELINE) else None
    print(line(s))
    for p in s["probes"]:
        if not p["ok"]:
            print(f"  ✗ {p['probe']}: {p['why']}" + (f"  [알려진 구멍: {p['gap']}]" if p["gap"] else ""))
    for r in s["combos"]["bad"][:10]:
        print(f"  ✗ 겹치기 {' + '.join(r['combo'])}: {r['why']}")
    for r in s.get("combos_x", {}).get("bad", [])[:10]:
        print(f"  ✗ 다른 파일 겹치기 {r['file'][:20]} | {' + '.join(r['combo'])}: {r['why']}")
    bad = gate(s, base)
    print("문지기:", "통과" if not bad else "실패 — " + " / ".join(bad))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
