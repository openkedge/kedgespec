# M9D publication freeze and reproduction

The Revision 7 artifact passed a fresh Ubuntu 24.04.5 LTS aarch64 reproduction in an isolated Linux guest. The run cloned the public repository, checked out the reviewed commit and installed the eight exact research dependency versions in a fresh CPython 3.13.9 environment. It exercised the published source extraction, source/schema integrity and actual import-origin checks, using Cedar 4.12.2 and SQLite 3.50.4. The guest ran on the maintainer's Mac. Independent third-party and hosted research-workflow runs are still pending. [Linux research manifest](../publication/linux-research-run.json), [Reproduction manifest](../publication/reproduction-manifest.json)

## Frozen identities

| Artifact | Identity |
|---|---|
| Deterministic implementation | [`93329cadafb2705795300fbb3574cafd86c56cc2`](https://github.com/openkedge/kedgespec/tree/93329cadafb2705795300fbb3574cafd86c56cc2), KedgeSpec `0.8.0a4` |
| Historical live-model implementation | [`97ecd67b8e8c44ddf9a9dbe60184259c50113c60`](https://github.com/openkedge/kedgespec/tree/97ecd67b8e8c44ddf9a9dbe60184259c50113c60), KedgeSpec `0.8.0a3` |
| Revision 7 harness | [`edc46cc0de8e6797d080909be76583d9be238cba`](https://github.com/openkedge/kedgespec/tree/edc46cc0de8e6797d080909be76583d9be238cba), `acac-evaluation/revision7-final-closure` |
| Retained raw and generated artifacts | [`09e54e5f36b4f953f26c6844dca3975226008a2b`](https://github.com/openkedge/kedgespec/tree/09e54e5f36b4f953f26c6844dca3975226008a2b), full published checkout used for the Linux run |
| Reference specification | [`acac-spec/0.8-draft`](../../SPEC.md), M9D freeze candidate. `acac-conformance/1` exercises the `acac-portable/0.1` profile, with its own immutable M9B source. [Profile metadata](../../conformance/specification-version.json), [Requirements](../../conformance/requirements.json) |

The implementation pin, baseline and harness source hashes, all retained raw and output checksums, and the historical manifest verified. The seven historical episode files are byte-identical to their first retained snapshot at `6a01be0a950819bf14562dda5bc3c7f063246f96`. Prior Revision 6, 5 and 4 artifacts remain available at `e49718d1873e740d06f53fb095dd91e414b25bf5`, `97ecd67b8e8c44ddf9a9dbe60184259c50113c60` and `f56f561ce08b548b8b091e971df9fbe70504a5c3`. [Retained checksums](../../eval/manifest.json), [Historical checksums](../../eval/historical_llm_manifest.json), [Archive checksums](../publication/SHA256SUMS)

## Executed checks

| Check | Result |
|---|---|
| Research tests and formal regressions | 57 passed, 0 skipped. The witness matrix passed 28/28 and the proof regression suite passed 10/10. |
| Native Cedar refinement | 6,144 differential cases, 0 mismatches. All five corrupted lowerings detected. |
| E1 and E2 | Exact retained outcomes for 448 E1 cases per configuration and 72 E2 cases per configuration, including 12 partial-observation evaluations across three partial worlds. E1 observed the unsupported transition and actual tamper drift. E2 matched eight preference topologies. |
| E3 | Same 30 trials, 150 rounds, 600 requests and 90 scheduled acknowledgment drops per configuration. Coordinated variants had zero observed over-capacity rounds, incorrect releases or duplicate consumption. The snapshot control exceeded capacity in 100/150 rounds. |
| E4 | Exact synthetic outcomes across 100 graphs and 500 reuse checks. The protected fixture reproduced effect and duty judgments. Latencies and fixture identities can differ. |
| E5/E5b | Replayed all 720 episodes and 1,404 historical invocations. No inference calls were made. The rendering and sensitivity data match the retained tables and manifest. |
| Proposition 3 | 525 states, 6,250 transitions, all 12 classes, zero violations and 4/4 deliberately defective transitions detected. Counterexamples and the liveness traces are retained. |
| E6 | F1–F7 passed. F3 reproduced the burst scope and occupancy invariant with zero violations or duplicate effects. Linux reconciled all 4 eligible drops (the retained run reconciled all 5). |
| Native implementation suite | Separate fresh environment at `93329cad`. 165 discovered, 163 passed and 2 skipped because optional LangGraph 1.2.24 and OPA 1.23.0 were absent. |
| Portable conformance | Three runner checks passed. The legacy CORE adapter passed its 11 vectors. The 15 vectors outside CORE were unclaimed. |

The initial sandbox dependency fetch failed and succeeded with network access. The initial Linux launch command named a missing guest working directory, so the run was retried from an existing directory. The Git diagnostic about an unknown object during the 57-test suite comes from its negative pin-loader case. The suite passed on Linux and in a separate macOS clean-checkout check.

The dedicated GitHub workflow had zero runs for the reviewed SHA when checked. Historical Linux product CI covered native preview including the optional integrations, the portable job covered legacy CORE, and disposable SQL qualified its own provider fixture. [Research workflow](https://github.com/openkedge/kedgespec/actions/workflows/research-artifacts.yml), [Product CI](https://github.com/openkedge/kedgespec/actions/runs/46780877683), [Portable CORE](https://github.com/openkedge/kedgespec/actions/runs/46780877806), [Disposable SQL](https://github.com/openkedge/kedgespec/actions/runs/46780877691)

## Proof and experiment boundaries

- **Lemma 1 and Theorem 1.** The regression oracle uses concrete before/after states for `ClockAdvance` and Class 5 required quantity 1→2 and accounting epoch 4→5. Favorable evaluation and trust come from the verifier's issuer and provider boundary. Commitment validity depends on compatible boundaries and the preservation premise over the whole suffix. The bounded snapshots cannot establish complete real-world histories. [Proof regressions](../../eval/results/proof_regression_vectors.json), [Witness matrix](../../eval/results/adversarial_witness_matrix.json)
- **Proposition 3.** Comparing pre/post liability, excess and recovery credit makes the invariant substantive even if a faulty model recomputes its watermark. New positive liability is forbidden while draining. Unknown outcomes retain liability until terminal evidence allows release. Liveness requires enough reductions at fixed capacity or sufficient progress under future capacity. A capacity expansion can end draining above the initiating limit. The fixed-capacity proof relies on progress for all reductions needed, including holds stalled outside `OutcomeUnknown`. [Bounded checker](../../eval/results/prop3_model_check.json)
- **Historical model study.** E5 has 360 primary episodes and 120 Qwen no-temperature controls. E5b has 240 exploratory episodes. E5 separates task actions from the S5 escalation resolution. E5b C1 moves from 11/60 to 10/59 after excluding the workspace-inspection episode. Claude E5b reported two CLI turns in 30 invocations across 21 episodes. With both exclusions, the pooled C1–C4 outcomes are 10/52, 15/56, 30/55 and 55/55. BAL measures unnecessary agent escalation in these fixtures. Formal discretion loss concerns authority sets. Codex CLI cached-input subfields are unavailable and its historical total is a wrapper proxy. The study compares cumulative configurations and controlled tasks. [Historical manifest](../../eval/historical_llm_manifest.json)
- **E6 Classification 2.** Four independent OS processes use loopback RPC and single-host durable SQLite. Option A distinguishes Control acceptance, Target fence installation and Control's effective acknowledgment. An unavailable Target remains unacknowledged. Target rejects revoked authority after its fence. The single-use store commits consumption separately from the Target effect database. The intervening crash safely rejects retries until fresh authority is supplied. Terminal non-commit fencing protects release, an atomic Target effect/outbox pair enables receipt retry, and Monitor deduplicates durably by effect and rule. Historical receipts preserve earlier effects without authorizing a new one. Evidence and duty clocks are logical. Execution latency and event timestamps use host clocks. WAN, arbitrary clock skew, multi-writer, cross-host and Byzantine guarantees are outside this qualification. [E6 evidence](../../eval/results/e6_raw.json)

## Publication blockers

- Reconcile the final manuscript against this qualification before submission. In the protected-effect theorem discussion, distinguish the E6 tested premises from the assumed atomic target-and-coordinator transition. Describe E3/E6 counts with schedule-dependent acceptance, and clarify that Proposition 3's termination statement requires progress for all needed reductions and can exit at capacity equal to outstanding liability. The audited manuscript source digest is in the reproduction manifest.
- The dedicated GitHub research workflow needs a successful hosted run and a run link if the publication claims hosted reproduction. The Ubuntu guest result covers the independent OS and environment check. Public archive upload, tag creation and manuscript submission remain pending.
- Keep implementation claims within the tested quantity and trust domains and track any later input-domain hardening in a new artifact revision. Revision 7's model assumes well-formed positive integral reservation quantities. The bounded E6 campaigns cover that domain.

## Reproduction and release

Run the [reproduction guide](../../eval/README.md) from the reviewed baseline with Python 3.13.9 and the locked dependencies. Level A reruns the research harness. Level B answers questions about retained model traces and regenerates the historical tables offline. Level C requires new model execution and was outside this freeze. Use the machine-readable acceptance criteria to verify the fresh run and rerender the four retained tables from the retained raw bytes. [Acceptance criteria](../../eval/reproduction-criteria.json), [Claim-to-evidence matrix](../../research/claims.md)

The recommended immutable tag is `acac-revision7-artifact-v1`. Build both archives with `python tools/prepare_publication.py --output build/publication-m9d` and compare the resulting checksums to the committed manifest. [Release notes](../publication/release-notes.md), [Archive digests](../publication/SHA256SUMS), [Citation](../../CITATION.cff)
