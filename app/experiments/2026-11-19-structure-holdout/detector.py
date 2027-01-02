"""Frozen grid-only detectors. No oracle access; fictional-unit integer amounts."""
from collections import Counter
FIELDS = ('person', 'gross', 'deduction', 'net')
ALIASES = {'person': {'person','직원'}, 'gross': {'gross','총지급'},
           'deduction': {'deduction','공제'}, 'net': {'net','실지급'}}
def norm(v): return str(v).strip().lower().replace(' ', '')
def mapping(rows):
    found = {f:set() for f in FIELDS}
    for row in rows:
        for c, v in enumerate(row):
            for f, aliases in ALIASES.items():
                if norm(v) in aliases: found[f].add(c)
    if not all(len(found[f]) == 1 for f in FIELDS): return None
    m = {f: next(iter(found[f])) for f in FIELDS}
    return m if len(set(m.values())) == 4 else None
def scopes(grid):
    return [str(row[i+1]).strip() for row in grid for i,v in enumerate(row[:-1]) if norm(v)=='scope']
def extract(row, i, m, scope):
    try:
        r = {f:row[c] for f,c in m.items()}
        if not isinstance(r['person'], str) or not r['person'].strip(): return None
        if any(type(r[f]) is not int for f in FIELDS[1:]): return None
        return {'row':i,'person':r['person'],'scope':scope, **{f:r[f] for f in FIELDS[1:]}}
    except IndexError: return None
def baseline(grid):
    ss=scopes(grid); scope=ss[0] if ss else None
    first=next(((i,mapping([row])) for i,row in enumerate(grid) if mapping([row])),None)
    if first is None: return [],[]
    i,m=first
    out=[r for j in range(i+1,len(grid)) if (r:=extract(grid[j],j,m,scope))]
    return out,out  # alias-only auto-pass comparator, not production advice

def structural(grid):
    ss=scopes(grid); unique=set(ss)
    scope=ss[0] if len(unique)==1 else None
    scope_ok=scope is not None and scope.startswith('SYN-')
    headers=[]
    for i,row in enumerate(grid):
        m=mapping([row])
        if m: headers.append((i,m)); continue
        if i and not mapping([grid[i-1]]):
            m=mapping([grid[i-1],row])
            if m: headers.append((i,m))
    out=[]
    for h,(start,m) in enumerate(headers):
        stop=headers[h+1][0] if h+1<len(headers) else len(grid)
        for i in range(start+1,stop):
            r=extract(grid[i],i,m,scope)
            if r: out.append(r)
    freq=Counter(r['person'] for r in out)
    approved=[]
    for r in out:
        name=norm(r['person'])
        excluded=any(s in name for s in ('subtotal','total','note','합계','비고'))
        if scope_ok and not excluded and freq[r['person']]==1 and min(r[f] for f in FIELDS[1:])>=0 and r['gross']-r['deduction']==r['net']:
            approved.append(r)
    return out,approved
