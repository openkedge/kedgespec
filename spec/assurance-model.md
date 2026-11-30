# Assurance model

The normative and expression specifications define hard admissibility, pairwise tenet effects, trace duties, and conservative preflight under partial evidence. Formal reference judgments derive from those definitions over a supplied case. Evidence validity checks consistency, identity uniqueness within the source, declared types, and trace time and trigger relationships. The caller supplies truth, provenance, and freshness. Snapshot feasibility and authorization have no standing at the execution boundary.

## Executable properties

| Property | Executable check |
| --- | --- |
| Admissibility non-interference | Replace, remove, and reverse tenets across feasible, infeasible, and uncertain input combinations. Compare the mandatory judgments' decision fields and grounds. |
| Discretion preservation | Show that a less-preferred alternative stays authorized and an undelegated alternative stays unauthorized even if favored. |
| Epistemic soundness | Compare partial health and budget cases with all completions in a small fixture domain. Exercise invalid evidence, unknown propagation, and Boolean masking. |
| Prohibition precedence | Grant and prohibit the same action and verify that the prohibition wins. |
| Obligation preservation | Change tenets and compare pending, violated, and satisfied duties, including cutoffs and responsibility. |
| Judgment traceability | Validate emitted judgments against the schema, resolve dependencies, and verify rule IDs, evidence IDs, and content identities. |
| Deterministic normalization | Reorder mapping keys and compare canonical output and digests. Verify the CLI's repeated output. |
| Provider coverage | Detect unclaimed capabilities and dependency cycles. Exercise a mock probe and unsupported capabilities. |

## Remaining proof obligations

- Prove expression type preservation, determinism, and soundness of strong Kleene results for all coherent fact completions, including rules that share facts.
- Prove that composing mandates and hard constraints preserves sound bounds, and characterize precisely where the evaluator is incomplete.
- Prove non-interference and obligation preservation for every valid governance artifact and trace, beyond the executable fixtures.
- Prove the correspondence between incremental obligation tracking and full-trace evaluation under the intended event identity and ordering model.
- Define and prove refinement from provider-specific artifacts to the reference semantics. Establish that combined providers preserve mandatory rules under concurrency, stale evidence, revocation, partial failure, and target-side admission.
- Specify and verify an atomic reservation and commit protocol for shared budgets. Composition and liveness claims require a distributed model and implementation.

The executable checks are finite witnesses. Neither canonicalization nor the coverage check proves semantic equivalence.

## Cross-plane conformance in Milestone 2

The audited baseline was commit `730b31a2461d8e78d7366020e6f1780cde3036c1`. All 22 baseline tests and the ten-scenario autonomous SRE example passed before implementation. The new differential suite runs 224 complete cases through the Python reference and the independently implemented native Cedar engine. The cases vary principal, action, resource and scope, mandate evidence, budget boundary values, conditional applicability, and set membership. Additional tests cover Unicode identity mapping, explicit prohibition, replayed evidence IDs, compiled artifact integrity, and avoidance of Cedar's skip-on-error Allow. Cases with partial evidence check fail-closed execution rejection separately from reference uncertainty.

Tests also verify independence from the harness verdict, discretionary authorization, no Cedar artifact changes on a tenet-only revision, unresolved cycles, typed requirement validation, and unsupported mandatory coverage. A counterexample witnesses a specific authority change. Tests provide finite coverage. A general compiler refinement proof must establish expression and selector encoding, full-policy permit/forbid composition, and fail-closed request validation for all supported inputs. A deployment proof must additionally establish trusted bindings, freshness, temporal semantics, and an atomic effect boundary.

## Lifecycle conformance in Milestone 3

The reviewed baseline was `39b6ae1e39c14f7eadff755759270a9feab70c21`. All 42 baseline tests and both SRE demonstrations passed before changes. Lifecycle tests exercise exact approval, plan determinism and tamper detection, source and provider binding, concurrent processes, restart and recovery, native authorizations after activation, drift observation, and audit record integrity. Failure injection covers preparation interruption, failures before and after pointer replacement, verification failure, and ambiguous recovery. Brownfield tests check native witnesses, provenance, unsupported syntax, and declared narrowing.

Formal work remains on the refinement of active-generation transitions across every process and filesystem crash boundary, closure of selector-based Cedar slicing including error behavior, completeness of the bounded importer, and binding between an authorization decision and a subsequent effect. Local conformance tests and finite witnesses establish no distributed consistency guarantee.

## Effect admission in Milestone 4

The reviewed baseline was `d51d1016156337645746f138d0f323355c45b51a`. All 66 baseline tests and all three demonstrations passed before implementation.

The existing semantic oracle, Cedar projection conformance, native policy decision, authenticated evidence verification, SQLite guarded mutation, external provider qualification, and production operational assurance are distinct. The local conditional soundness property assumes approved activation, correct key and clock custody, serialized policy and authority changes and an exclusive protected writer. Tests exercise exact action and parameter binding, authenticated evidence and time boundaries, revocation, SQLite transaction rollback, uncertain acknowledgments and query reconciliation, concurrent replay, approval continuity and revision changes. The pinned KedgeFlow tests check schema, digest and request framing compatibility. They establish no protected external effect.

Remaining proof work includes the refinement of compiler requirements and native evaluation into the admission predicate, coverage of all SQLite and filesystem crash interleavings, monotonic policy and authority lineage, stronger time models, and proof and qualification of an actual external restart boundary. [Conditional property and assumptions](admission-semantics.md)
