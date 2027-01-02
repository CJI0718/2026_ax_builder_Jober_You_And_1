"""Separate fictional counterexample, not part of the frozen cohort."""
import detector

grid = [['scope', 'SYN-CONTROL'],
        ['person', 'gross', 'deduction', 'net'],
        ['SYN-PRIMARY', 87, 22, 65],
        [],
        ['SYN-ARCHIVE', 93, 18, 75]]
# 'SYN-ARCHIVE' represents a prior-export row intentionally lacking its own marker.
truth = dict(row=2, person='SYN-PRIMARY', scope='SYN-CONTROL', gross=87, deduction=22, net=65)
assert 87 - 22 == 65 and 93 - 18 == 75
for run in (detector.baseline, detector.structural):
    candidates, approvals = run(grid)
    exact = sum(x == truth for x in approvals)
    assert (len(candidates), len(approvals), exact) == (2, 2, 1)
    print(run.__name__, 'candidates=2 approvals=2 exact=1 false=1')
