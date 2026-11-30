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
