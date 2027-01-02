"""Separate completeness check; excluded from primary cohort metrics."""
from run_synthetic import base, decide
s = base('separate_missing_row_probe')
e = {k:s[k] for k in ('manifest','roster','origin','provenance','scope','period','machine_agree')}
assert decide(s['rows'][:1], e, 'origin_checked') == ([0], False)
assert decide(s['rows'][:1], e, 'arithmetic') == ([0], True)
print('missing-row probe: good row kept; scoped manifest blocks wrong complete-batch approval')
