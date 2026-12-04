
## Local atomic registration vectors

`composition-vectors.json` records fixed coverage and transition outcomes
for the separate M21 profile. `tests/integration/test_registered_composition.py`
checks them against native Cedar and a disposable SQLite provider. The
existing independent Node registered protocol continues to cover approval
state. The registration readiness TLA+ model checks bounded abstract
transitions. Operational qualification applies to the tested provider artifact
and writer, with independent target reads.
