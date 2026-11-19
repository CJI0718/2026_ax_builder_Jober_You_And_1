"""Oracle is consumed only by evaluator, never passed into detectors."""
import hashlib
import json
from pathlib import Path
from detector import baseline, structural
HERE=Path(__file__).resolve().parent
FROZEN='eab5f45c66d36910549ebac1ba95a278841b1cfc252db7c3b0ca42887b38cccc'
def key(r): return tuple(r[k] for k in ('row','person','scope','gross','deduction','net'))
def evaluate(cases, detect):
    rows=[]
    for s in cases:
        candidates,approved=detect(s['grid'])
        truth={r['row']:r for r in s['truth_records']}
        correct=sum(r['row'] in truth and key(r)==key(truth[r['row']]) and s['approvable'] for r in approved)
        locs={r['row'] for r in candidates}
        exact=sum(r['row'] in truth and key(r)==key(truth[r['row']]) for r in candidates)
        rows.append(dict(scenario=s['id'],truth_records=len(truth),approvable_records=len(truth) if s['approvable'] else 0,
                         candidates=len(candidates),candidate_location_tp=len(locs & truth.keys()),candidate_location_fp=len(locs-truth.keys()),candidate_exact_records=exact,
                         approved=len(approved),correct_approvals=correct,false_approvals=len(approved)-correct,
                         truth_rows_not_correctly_approved=len(truth)-correct,
                         complete_scenario_approved=bool(approved) and len(approved)==len(truth) and correct==len(truth)))
    total={k:sum(r[k] for r in rows) for k in rows[0] if k!='scenario'}
    total['candidate_location_recall']=total['candidate_location_tp']/total['truth_records']
    total['approval_coverage_all_truth']=total['correct_approvals']/total['truth_records']
    total['approval_coverage_approvable_truth']=total['correct_approvals']/total['approvable_records']
    total['precision_among_approvals']=total['correct_approvals']/total['approved'] if total['approved'] else None
    return {'summary':total,'scenarios':rows}
def main():
    assert hashlib.sha256((HERE/'detector.py').read_bytes()).hexdigest()==FROZEN
    cases=json.loads((HERE/'fixtures.json').read_text())
    assert len({s['id'] for s in cases})==len(cases)
    for s in cases:
        assert len({r['row'] for r in s['truth_records']})==len(s['truth_records'])
        assert all(r['gross']-r['deduction']==r['net'] for r in s['truth_records'])
    assert baseline([])==([],[]) and structural([])==([],[])
    def run(): return {name:evaluate(cases,det) for name,det in [('fixed_alias',baseline),('structural_conservative',structural)]}
    result=run(); assert result==run(), 'nondeterministic results'
    payload={'experiment':'v14_synthetic_structure_holdout','scope':'synthetic_only_not_real_layout_validation','scenario_count':len(cases),'detector_sha256':FROZEN,'fixture_sha256':hashlib.sha256((HERE/'fixtures.json').read_bytes()).hexdigest(),'methods':result,'checks':{'empty_input_review':True,'repeated_evaluation_identical':True,'detector_frozen_before_fixture_read':True,'oracle_not_passed_to_detector':True}}
    (HERE/'aggregate_results.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({n:v['summary'] for n,v in result.items()},ensure_ascii=False,indent=2))
if __name__=='__main__': main()
