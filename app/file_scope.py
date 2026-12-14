"""모바일에서 같은 회사·월로 들어온 파일의 범위를 비교한다. 금액과 입력 순서로 사람을 맞추지 않는다."""
from __future__ import annotations

from collections import Counter, defaultdict
import hashlib
import json

from jober_payroll import comparison, delivery
from jober_payroll.normalize import valid_birth
from jober_payroll.schema import Status


def compare(old, new, queried=()):
    """이전 직원이 새 대장에 한 번씩 남는지 확인. 이름뿐인 일치는 같은 수의 대조 후보에만 쓴다."""
    names = Counter(r.employee.name for r in old)
    groups = defaultdict(list)
    for r in new:
        groups[r.employee.name].append(r)
    matched, gone, loose = set(), [], []
    for r in old:
        e = r.employee
        candidates = groups.get(e.name, [])
        hits = [n for n in candidates if comparison.identity(r, n) == "same"]
        if len(hits) == 1 and hits[0].record_id not in matched:
            matched.add(hits[0].record_id)
        elif (len(candidates) == names[e.name] == 1 and comparison.identity(r, candidates[0]) == "unknown"):
            loose.append(r)
        else:
            gone.append(r)
    extra = [r for r in new if r.record_id not in matched]
    # 작성처에 발급 대상 여부를 물었던 미식별 행만 빠졌다면 문의 결과로 비교한다.
    queried_only = bool(matched) and not extra and all(
        r.record_id in queried and not r.employee.birth and not r.employee.emp_no
        and r.status == Status.REVIEW for r in gone)
    same_names = bool(loose) and not gone and len(old) == len(new) and len(extra) == len(loose)
    complete = (not loose and (not gone or queried_only)) or same_names
    incomplete = (any(r.net and r.net.value is not None for r in old)
                  and any(not r.net or r.net.value is None for r in new))
    combined = [*old, *new]
    ids = [str(r.employee.emp_no).strip().casefold() for r in combined if r.employee.emp_no]
    separate = (len(set(names) | set(groups)) == len(combined) and len(set(ids)) == len(ids)
                and all(r.employee.name and (r.employee.emp_no or
                        (r.employee.birth and valid_birth(r.employee.birth, r.period)))
                        and r.net and r.net.value is not None for r in combined))
    return {"full": bool(old and new and complete and not incomplete),
            "missing": [r.employee.name for r in gone], "loose": [r.employee.name for r in loose],
            "extra": [r.employee.name for r in extra], "same": len(matched), "incomplete": incomplete,
            "separate": separate}


def _pick(results, files):
    return {name: results["upload:" + name] for name in files if "upload:" + name in results}


def remember(store, results, wp, period, old, name):
    """두 파일이 모두 현재 버전으로 존재할 때만 유효한 검토 요청."""
    active = _pick(results, [*old, name])
    entry = dict(wp=wp, period=period, new=name, hashes={n: v.sha for n, v in active.items()})
    entries = store.data.setdefault("file_scope", [])
    if entry not in entries:
        entries.append(entry)
        store._save()


def pending(store, results):
    """새로고침과 서버 재시작 뒤에도 PC와 모바일에 같은 보류를 적용한다."""
    out = {}
    for entry in reversed(store.data.get("file_scope", [])):
        wp, p, name = entry["wp"], entry["period"], entry["new"]
        files = {n: v for n, v in _pick(results, entry["hashes"]).items() if v.sha == entry["hashes"][n]}
        if (len(files) < 2 or name not in files or (wp, p) in out
                or any(not result.records or any((r.workplace, r.period) != (wp, p) for r in result.records)
                       for result in files.values())):
            continue
        current = files[name]
        prev = [v for n, v in files.items() if n != name]
        old = [r for v in prev for r in v.records]
        analysis = compare(old, current.records)
        signature = [(v.file, v.sha, [delivery.version(r) for r in v.records]) for v in files.values()]
        digest = hashlib.sha256(json.dumps([entry, signature], sort_keys=True).encode()).hexdigest()
        out[wp, p] = dict(entry=entry, wp=wp, period=p, new=current, old=prev, prior_count=len(old),
                          revision=digest, **analysis)
    for res in results.values():
        for r in res.records:
            if (r.workplace, r.period) in out and r.status != Status.EXCLUDED:
                r.questions.append("같은 달에 온 파일의 범위 확인 필요 — 일부 직원 추가인지 전체 수정본인지 확인하세요")
                r.status = Status.REVIEW
                r.confirmed_by = None
    return out
