# Manuscript claim-to-evidence matrix

The [machine-readable matrix](claims.json) records each claim's formal definition, requirement IDs, assumptions, argument, implementation, vector and results. Use the [versioned evidence](../eval/README.md) for the manuscript tables. The reference specification's [logical planes and operator tables](../SPEC.md) define the architecture and terminology.

| Claim | Assurance | Evidence and limit |
|---|---|---|
| Discretion stays within mandatory authority | Definition and mathematical consequence | The admissibility formula excludes tenets. E2 compares it with an independent procedure and a hardened-tenet fault. Candidate omission is a separate outcome. [CORE](../SPEC.md#core), [E2](../eval/runs/revision5-m9a.1/results/e2_raw.json) |
| Bounded Cedar refinement | Native differential | 6,144 states checked against the independent interpretation and native Cedar. Five intentionally corrupt lowerings produce counterexamples. Unbounded refinement remains open. [Refinement](../eval/runs/revision5-m9a.1/results/refinement_raw.json) |
| Compiled and independently synchronized authority | Controlled systems experiment | Correctly synchronized independent policies can preserve the same semantics. Delayed adoption can create divergence in both architectures. Actual tampering was observed separately. [E1](../eval/runs/revision5-m9a.1/results/e1_raw.json) |
| Exact effect replay | Controlled systems experiment | Process restart and repeated reconciliation retain one authoritative effect in the local transaction boundary. [Restart evidence](../eval/runs/revision5-m9a.1/results/protected_restart_raw.json) |
| Additive occupancy | Bounded model and controlled systems experiment | The finite model checked transitions to depth 9. Both transactional configurations preserved the invariant at sampled observations and the snapshot control exceeded it. [Model](occupancy_model.py), [E3](../eval/runs/revision5-m9a.1/results/e3_raw.json) |
| Durable event duties | Controlled systems experiment | A committed restart triggered a durable duty. Late recovery retained the historical violation. [Restart evidence](../eval/runs/revision5-m9a.1/results/protected_restart_raw.json) |
| Typed support | Controlled systems experiment | Scoped validity depends on trustworthy, sufficiently complete dependencies. E4 separately records synthetic support graphs and actual operation lineage. [E4](../eval/runs/revision5-m9a.1/results/e4_raw.json) |
| Model replanning | Study unexecuted | Deterministic adapter outputs test the protocol only. [LLM study](../eval/llm_study_protocol.md) |
| Disposable external SQL effect | Historical operational qualification | The pinned external profile has its own lifecycle and independently observed effect evidence. Production topology, current deployment, and distributed accounting require separate qualification. [Provider qualification](../docs/kedgeflow-compatibility.md) |

## Remaining proof obligations

Universal compiler refinement requires an account of the full supported provider semantics, evidence encodings and error rules. Distributed aggregate safety requires an invariant-preserving transition or linearization argument over every writer and failure domain. Scoped reuse requires a sufficient dependency-coverage and disclosure argument. LLM replanning requires authorized matched model runs with recorded decisions. [Assurance model](../spec/assurance-model.md)
