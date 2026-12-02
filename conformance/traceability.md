# Reference requirement traceability

The [requirement register](requirements.json) binds each stable ID to its specification, profile, evidence and implementation scope. The 18 historical IDs have portable vector IDs. The draft entries have D08 IDs and link to research or native regression evidence. The earlier portable suite inherits its original profile requirements at the [M9B revision](https://github.com/openkedge/kedgespec/tree/dfc9859631ef336f13ab3b2c4d154c66bf1de98c/conformance). KedgeSpec supplies a portable adapter for CORE. The other profiles have varying levels of native evidence.

| Foundation | Draft IDs and assurance | Evidence and limit |
|---|---|---|
| MAY mandates and MUST / MUST NOT policies | D08-001, defined, implemented and tested. Non-interference is conditional. | Default deny, hard-rule precedence and mandate/deviation cases in [E2](../eval/results/e2_raw.json). |
| SHOULD tenets and SCC choice | D08-002, D08-008, structured comparator and native SCC implementation. Eight tested topologies and a finite-choice argument. | Scope covers admissible candidates and typed predicates. Semantic/hybrid assurance is partial. [E2](../eval/results/e2_raw.json) |
| Event-triggered obligations | D08-003, D08-017, D08-018, defined, bounded automaton tests and E6 outbox qualification. | Commit, fulfillment occurrence and evidence receipt have distinct meanings. Full automaton coverage across providers remains open. [Conformance tests](../eval/test_conformance.py), [E6 F6](../eval/results/e6_raw.json) |
| Partial-observation feasibility and metrics | D08-006, D08-007, defined and tested with conditional envelope argument. | A coherent possible-world set and the actual world in that set are premises. K3 may be conservative. [E1](../eval/results/e1_raw.json), [E2](../eval/results/e2_raw.json) |
| Capability-aware compilation and lifecycle | D08-004, D08-005, D08-010, D08-011, native tests and bounded Cedar check. | Observed adoption, structural identity, static compatibility and operational qualification are distinct. [Refinement](../eval/results/refinement_raw.json), [E1](../eval/results/e1_raw.json) |
| Normative Execution Contracts | D08-013, defined and implemented for selected profiles. Coverage soundness is conditional. | Full operation identity and compatible commitment boundaries are required. [Execution contract](../spec/execution-contract.md), [Proof vectors](../eval/results/proof_regression_vectors.json) |
| Concrete-edge invalidation | D08-009, conditional lemma and tested before/after snapshots. | Class 5 catches required quantity and accounting-epoch changes. The regression fixtures exercise edges, while general trace completeness remains an assumption. [Proof vectors](../eval/results/proof_regression_vectors.json) |
| Trusted witness verification and durable single-use | D08-012, D08-014, implemented and tested, with bounded E6 qualification. | Issuer/provider trust, local process races and restart durability are checked. [Witness cases](../eval/results/adversarial_witness_matrix.json), [E6 F5](../eval/results/e6_raw.json) |
| Protected effect admission and revocation | D08-013, D08-015, D08-016, conditional proof and bounded Option A qualification. | Target-side fencing, replay and qualified writes have distinct boundaries. Options B–D have no corresponding E6 evidence. [Subprocess replay](../eval/results/protected_restart_raw.json), [E6 F1/F2/F4/F7](../eval/results/e6_raw.json) |
| Aggregate capacity contraction and draining | D08-019, D08-020, conditional proof and bounded transition check. | E3/E6 sample bounded operational accounting. The full dynamic draining automaton is checked in the separate model. [E3](../eval/results/e3_raw.json), [Proposition 3 checker](../eval/results/prop3_model_check.json) |
| Shared normative reasoning and scoped judgment reuse | D08-021, local implementation, tests and bounded E4/E6 evidence. | Issued judgments, historical effects, current support and current permission are distinct. Distributed dependency coverage remains open. [E4](../eval/results/e4_raw.json), [E6 F6/F7](../eval/results/e6_raw.json) |

## Manuscript scenario correspondence

CV1–CV11 name the manuscript's illustrative scenarios. Matching portable vectors are listed where they overlap. The draft evidence can exercise stronger semantics than the portable vector.

| Manuscript scenario | Portable overlap | Revision 7 evidence |
|---|---|---|
| CV1 preference non-interference | `tenet-change-keeps-authority`, `tenet-projection-invariance` | E1, E2 |
| CV2 prohibition precedence | `prohibition-overrides-mandate` | E2, bounded native Cedar |
| CV3 unknown evidence | `missing-evidence`, `invalid-evidence` | E2, native conformance |
| CV4 authority drift | — | E1 |
| CV5 discretion loss | — | E2 hardened-tenet negative control |
| CV6 unsupported mandatory coverage | `mandatory-coverage-gap` | E1 unsupported-transition check |
| CV7 stale authority | `wrong-operation-binding` overlaps on protected admission only | Proof regressions, E6 F1 |
| CV8 reservation concurrency | `shared-budget-contention` | E3, E6 F3 |
| CV9 unknown outcome | `uncertain-liability-survives-expiry`, `unknown-outcome-reconciles` | E3, E6 F3/F4 |
| CV10 obligation timing | `committed-event-triggers`, `completed-trace-unfulfilled` | Obligation automaton regressions, E6 F6 |
| CV11 alternative support | `alternative-support-survives` | E4, native ledger tests |
