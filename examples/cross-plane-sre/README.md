# Cross-plane SRE example

Install the package and run both projections using native Cedar.

```sh
python examples/cross-plane-sre/demo.py --out build/cross-plane-sre
kedgespec explain build/cross-plane-sre/reasoning.json
```

The demo writes a compiled Cedar policy, schema, and request bindings, plus harness guidance and a structured bundle. `reasoning.json` contains observed evidence validity, preference, preflight, native Cedar authorization and denial, an agent-reported rationale, and a fail-closed rejection. Its report links both planes to the same revision and content identities. `case.yaml` has the supplied observation values. Its observations are fixtures.

The stateless disruption ceiling is a constraint over supplied snapshot data. The mandate and explicit customer-data prohibition deliberately overlap in this example to exercise native prohibition precedence. The harness favors a local restart, while the Cedar adapter authorizes the admissible broader remediation. A tenet-only revision leaves the Cedar projection unchanged. Tightening the hard limit changes both projections and yields an authority-contraction witness.

The original SRE example remains available. The demo compiles it separately and reports `ANALYSIS_ONLY` because neither configured provider offers shared reservations or durable obligation tracking. Its v0.1 requirements also lack typed operational payloads. Its reference semantics and executable scenarios remain available for local evaluation. [Original example](../autonomous-sre/README.md)
