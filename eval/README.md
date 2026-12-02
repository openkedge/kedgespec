# Reproduce the Agent Controls as Code Evaluation

| Identity | Value |
|---|---|
| Current protocol | `acac-evaluation/revision7-final-closure` |
| Evaluated deterministic implementation | `93329cadafb2705795300fbb3574cafd86c56cc2` (KedgeSpec `v0.8.0a4`, M1–M7 native hardened) |
| Retained live-LLM implementation (E5/E5b) | `97ecd67b8e8c44ddf9a9dbe60184259c50113c60` (KedgeSpec `v0.8.0a3`, Level B replay) |
| Evaluation harness | `edc46cc0de8e6797d080909be76583d9be238cba` for the retained results. Each rerun records its checkout, worktree state and harness source hashes |
| Reference specification | [SPEC.md](../SPEC.md) (`acac-spec/0.8-draft`, implementation-independent) and [normative-semantics.md](../spec/normative-semantics.md) |
| Retained outputs | Latest Revision 7 outputs in `eval/results/`, `eval/generated/`, `eval/manifest.json`, and `eval/historical_llm_manifest.json` |

## Reproducibility Levels

### Level A — Pinned re-execution (zero inference calls)

Reproduce the exact Revision 7 protocol from a fresh checkout. Use Git and CPython 3.13.9.

```sh
git clone https://github.com/openkedge/kedgespec.git acac-revision7
cd acac-revision7
git checkout --detach 09e54e5f36b4f953f26c6844dca3975226008a2b
python3.13 -m venv build/research-venv
build/research-venv/bin/python -m pip install -r eval/requirements.lock
build/research-venv/bin/python eval/run_all.py --output build/research-run
```

The research archive includes a Git bundle with the required commits. For an archive-based reproduction, replace the clone command with `git clone -b revision7-baseline /path/to/reviewed-baseline.bundle acac-revision7`. After installing the locked packages, the experiments need no network service beyond the local E6 processes.

The output directory must be new and outside `eval/`. The harness verifies the archived implementation, schema and import origins. From the M9D candidate checkout, validate the fresh output with `python tools/verify_publication.py --run /path/to/research-run --require-linux` using an environment installed from the research lockfile. The archive's verifier and `eval/reproduction-criteria.json` can be copied into the frozen clone after running the harness to perform the same check.

Exact checks include refinement and mutation outcomes, E1/E2 verdicts, bounded model counts, proof vectors, E4 synthetic metrics and fixed E6 campaigns. E3 and E6 F3 reproduce workload and safety invariants. Scheduling can change winners, admission and release counts, the set of eligible acknowledgment faults and the resulting number of reconciliations. Hardware latency and absolute event times vary. For publication, all four retained tables regenerate byte for byte from their corresponding raw results. A new run's LaTeX must render its own observations. [Machine-readable criteria](reproduction-criteria.json)

Run native tests separately in a fresh dependency environment from a checkout of `93329cadafb2705795300fbb3574cafd86c56cc2`. Install `eval/requirements.lock` and `setuptools==84.1.0`, install the checkout with `python -m pip install --no-build-isolation --no-deps .`, then run `python -m unittest discover -s tests -v`. The Linux native run discovered 165 tests and skipped the two optional integrations. [Qualification report](../docs/milestones/09d-publication-freeze.md)

### Level B — Retained live-model replay (zero inference calls)

From the M9D checkout, run `python tools/verify_publication.py` with dependencies from `eval/requirements.lock`. It verifies raw hashes, scenario and condition coverage, recorded resolution and proposal outcomes, and regenerates all four tables into temporary storage. The historical sensitivity analysis uses retained responses and metadata from `0.8.0a3`. Hosted model inference was performed only during the original collection.

### Level C — Optional new live-model execution

New model-serving runs are a separate protocol execution and depend on provider, model revision, configuration and sampling. See [protocol](llm_study_protocol.md) and [execution guide](E5_LLM_EXECUTION_GUIDE.md). Level C was outside the M9D run.

## Experimental Protocol

| Experiment | Scope and Assurance Qualification |
|---|---|
| Conformance & Formal Oracles | `57` tests in `eval/test_adversarial_witnesses.py`, `eval/test_conformance.py`, and `eval/test_pin_loader.py`: `28/28` adversarial negative witness cases (native + independent oracle), `10/10` Theorem 1 proof-regression vectors over concrete-edge `Invalidates_phi(z, tr, z')` (incl. dynamic Class 5 quantity `1->2` and accounting-epoch `4->5`), and Proposition 3 substantive 12-transition bounded BFS (`525` states, `6,250` transitions, `0` violations, `4/4` defective watermark-recomputing/mode/credit mutants caught, plus liveness nuance traces). |
| Refinement | Exhaustive `6,144`-state native `cedarpy 4.12.2` bounded refinement (`0/6,144` mismatches) + `5/5` mutation detections. |
| E1 | Cross-plane governance evolution across 7 revisions $\times$ 64 cases = 448 evaluations per configuration, plus 1 unsupported-transition gate and 1 local tamper-drift check. |
| E2 | Modality preservation across 12 complete worlds $\times$ 5 candidates + 12 partial-observation evaluations across 3 partial worlds, comparing separated oracle, compiled ACaC, independent equivalent, and hardened-preference negative control. |
| E3 | Dynamic capacity coordination over 30 trials (150 concurrent burst rounds, 600 paired requests, 90 scheduled ack drops) across `Coordinated-ACaC` (hardened read-once cache + high-water anti-rollback + pre-commit revalidation; warm and cold timings), `Independent-Coordinated` (SQLite busy-wait), `Independent-Coordinated-Flock` (lock-matched POSIX `flock`), and `Uncoordinated-Snapshot`. |
| E4 | Five-way typed reasoning and revalidation ablation across 100 synthetic graphs (600 core nodes, 500 cross-agent reuse checks) plus real SQLite protected-operation fixture (`M7` revalidation latency). |
| E5 / E5b (Level B) | `720` retained live LLM episodes recorded on `97ecd67b` (`0.8.0a3`) across `C1`–`C4` (cumulative combined configurations) for `Qwen/Qwen3-8B` (320 eps incl. `notemp` control), `GPT-5.6` via Codex CLI (200 eps), and `claude-fable-5` via Claude CLI (200 eps). Hash-verified in `eval/historical_llm_manifest.json`; relabels historical Codex CLI totals as wrapper-reported token proxy, provides workspace-inspection (`11/60` vs. `10/59`) and Claude `num_turns=2` sensitivity analyses, and distinguishes BAL from formal $\mathrm{DL}$. |
| E6 (Classification 2) | Bounded process-separated cross-plane qualification across 4 OS subprocesses over loopback HTTP/JSON-RPC using **Option A: Acknowledged Revocation Barrier** across `F1`–`F7` with Control crash-restart barrier recovery (Fault Cases A & B), 6-case equal-epoch duplicate ACK vs. conflict rejection, fail-closed `TrustedWitnessVerifier` + `admit_verified_witnesses`, durable `SQLiteSingleUseEvidenceStore` (incl. crash-after-consume-before-commit safe rejection), recomputed canonical digest + 7-field replay binding, isolated reset domains, deterministic logical clocks, durable `(op, res, inc)` terminal fencing, atomic `committed_ops + receipt_outbox`, and durable Monitor deduplication. |
