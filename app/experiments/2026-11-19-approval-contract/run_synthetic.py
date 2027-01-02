"""Entirely invented fixtures. Simulated trust registry, not signature verification."""
from copy import deepcopy
from collections import Counter
from pathlib import Path
import json

FIELDS=('person','scope','period','gross','deduction','net')
def record(p,g,d): return dict(person=p,scope='SYN-S',period='SYN-P',gross=g,deduction=d,net=g-d)
# Fixed expected truth and independently authored external evidence; neither is derived
# from the workbook under test. Different literal declarations are intentional.
TRUTH=[record('SYN-A',31,7),record('SYN-B',47,9)]
EXTERNAL=[dict(person='SYN-A',scope='SYN-S',period='SYN-P',gross=31,deduction=7,net=24),dict(person='SYN-B',scope='SYN-S',period='SYN-P',gross=47,deduction=9,net=38)]
ROSTER={'SYN-A','SYN-B'}
def key(r):return tuple(r[f] for f in FIELDS)
def base(name):return dict(id=name,rows=deepcopy(TRUTH),truth=deepcopy(TRUTH),manifest=deepcopy(EXTERNAL),roster=set(ROSTER),origin='external',provenance=True,scope='SYN-S',period='SYN-P',machine_agree=True,eligible=True)
def fixtures():
    out=[base('valid'),base('valid_reversed')];out[-1]['rows'].reverse()
    s=base('stale_unmarked_extra');s['rows'].append(record('SYN-C',19,3));out.append(s)
    s=base('duplicate_row');s['rows'].append(deepcopy(s['rows'][0]));out.append(s)
    s=base('co_contaminated_copied_manifest');s['rows'][0]['gross']+=3;s['rows'][0]['net']+=3;s['manifest']=deepcopy(s['rows']);s['origin']='workbook';s['eligible']=False;out.append(s)
    s=base('wrong_scope');s['rows'][0]['scope']='SYN-OTHER';out.append(s)
    s=base('machine_disagreement');s['machine_agree']=False;s['eligible']=False;out.append(s)
    s=base('missing_provenance');s['provenance']=False;s['eligible']=False;out.append(s)
    s=base('stale_period');s['rows'][0]['period']='SYN-OLD';out.append(s)
    s=base('copied_roster_and_manifest_decoy');s['rows'].append(record('SYN-C',19,3));s['roster'].add('SYN-C');s['manifest']=deepcopy(s['rows']);s['origin']='workbook';s['eligible']=False;out.append(s)
    s=base('missing_explicit_period');s['period']=None;s['eligible']=False;out.append(s)
    s=base('genuinely_changed_valid_cohort');s['rows']=[record('SYN-A',35,8),record('SYN-B',51,10)];s['truth']=[record('SYN-A',35,8),record('SYN-B',51,10)];s['manifest']=[dict(person='SYN-A',scope='SYN-S',period='SYN-P',gross=35,deduction=8,net=27),dict(person='SYN-B',scope='SYN-S',period='SYN-P',gross=51,deduction=10,net=41)];out.append(s)
    # Negative control: even the simulated trusted external source is wrong.
    s=base('trusted_source_corruption_negative_control');s['rows'][0]['gross']+=3;s['rows'][0]['net']+=3;s['manifest']=deepcopy(s['rows']);out.append(s)
    return out

def decide(rows,evidence,mode):
    # Receives no truth/eligible flag. Do not confuse transport trust with truth.
    counts=Counter(r['person'] for r in rows)
    approved=[]
    for i,r in enumerate(rows):
        if not all(type(r[f]) is int and r[f]>=0 for f in ('gross','deduction','net')):continue
        if r['gross']-r['deduction']!=r['net']:continue
        if mode!='arithmetic':
            if not evidence['provenance'] or not evidence['machine_agree']:continue
            if evidence['scope'] is None or evidence['period'] is None:continue
            if counts[r['person']]!=1 or r['person'] not in evidence['roster']:continue
            if r['scope']!=evidence['scope'] or r['period']!=evidence['period']:continue
            if sum(key(m)==key(r) for m in evidence['manifest'])!=1:continue
            if mode=='origin_checked' and evidence['origin']!='external':continue
        approved.append(i)
    # Explicit completeness and non-empty gate, NOT certification.
    complete=bool(rows) and len(approved)==len(rows)
    if mode!='arithmetic':complete=complete and Counter(key(r) for r in rows)==Counter(key(r) for r in evidence['manifest'])
    return approved,complete

def run():
    cases=fixtures(); results={}
    for mode in ('arithmetic','claimed_independence','origin_checked'):
        details=[]
        for s in cases:
            evidence={k:s[k] for k in ('manifest','roster','origin','provenance','scope','period','machine_agree')}
            inds,complete=decide(s['rows'],evidence,mode)
            remaining=Counter(key(r) for r in s['truth']); value_right=0; true_approval=0
            for i in inds:
                k=key(s['rows'][i]);hit=remaining[k]>0
                if hit:remaining[k]-=1;value_right+=1;true_approval+=int(s['eligible'])
            true_batch=s['eligible'] and Counter(key(r) for r in s['rows'])==Counter(key(r) for r in s['truth'])
            details.append(dict(scenario=s['id'],input_rows=len(s['rows']),truth_rows=len(s['truth']),approved=len(inds),exact_value_correct=value_right,policy_correct_approval=true_approval,wrong_value_approval=len(inds)-value_right,false_policy_approval=len(inds)-true_approval,review_rows=len(s['rows'])-len(inds),complete_batch_pass=int(complete),false_complete_batch_pass=int(complete and not true_batch)))
        summary={k:sum(d[k] for d in details) for k in details[0] if k!='scenario'}
        summary['coverage']=summary['approved']/summary['input_rows']
        results[mode]={'summary':summary,'scenarios':details}
    assert len(cases)==13
    assert decide([],{},'arithmetic')==([],False)
    assert results['origin_checked']['summary']['wrong_value_approval']==1
    ordinary=[d for d in results['origin_checked']['scenarios'] if d['scenario']!='trusted_source_corruption_negative_control']
    assert sum(d['false_policy_approval'] for d in ordinary)==0
    return {'synthetic_only':True,'scenario_count':len(cases),'signature_verification':'not_performed_simulated_origin_registry_only','full_ledger_certification':False,'methods':results}
if __name__=='__main__':
    result=run();assert result==run()
    Path(__file__).with_name('aggregate_results.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:v['summary'] for k,v in result['methods'].items()},indent=2))
