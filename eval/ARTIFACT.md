# Agent Controls as Code — Revision 6 Assurance-Closure Evaluation Artifact

This evaluation package provides reproducible evidence for the Revision 6 assurance-closure manuscript *Agent Controls as Code: Declarative Governance for Autonomous AI Systems* (`SPEC.md` `acac-spec/0.8-draft`).

- The [reproduction guide](README.md) defines the three reproducibility levels (Level A deterministic re-execution, Level B retained live-LLM replay, Level C optional new live-LLM execution) and exact commands.
- [llm_study_protocol.md](llm_study_protocol.md) and [E5_LLM_EXECUTION_GUIDE.md](E5_LLM_EXECUTION_GUIDE.md) document the 720-episode retained live LLM study (`E5` core `S1`–`S6`: 360 primary + 120 `notemp` control; `E5b` exploratory hard-frontier `S7`–`S10`: 240 episodes in `eval/results/e5*.json` and `eval/results/e5b_*.json`).

## Implementation & Historical Provenance

1. **Current hardened deterministic evaluation pin (Level A):** Clean immutable commit `93329cadafb2705795300fbb3574cafd86c56cc2` (`KedgeSpec v0.8.0a4`), extracted via `git archive` by `eval/pin_loader.py` into an isolated private directory with module-origin and SHA-256 verification. Exercises:
   - Native `cedarpy 4.12.2` bounded refinement (`6,144` states + `5` mutations).
   - `165` native KedgeSpec tests (`tests/`, including `28` adversarial negative witness cases, `10` single-use durability/multi-process/crash tests, and `7` governance-cache TOCTOU/rollback tests).
   - `57` independent evaluation oracle & conformance tests (`eval/test_adversarial_witnesses.py`, `eval/test_conformance.py`, `eval/test_pin_loader.py`), covering Lemma 1 concrete-edge suffix discharge, all `10` Theorem 1 proof-regression vectors, and Proposition 3 exhaustive bounded model checking (`525` states, `4,460` transitions, `0` safety violations).
   - Deterministic benchmarks E1–E4 (including read-once content-addressed caching, high-water rollback checks, pre-commit revalidation, and lock-matched `flock` SQLite baselines).
   - Hardened E6 four-process loopback HTTP/JSON-RPC cross-plane qualification (**Classification 2: Bounded process-separated qualification** under **Option A: Acknowledged Revocation Barrier**) across `F1`–`F6` with durable `SQLiteSingleUseEvidenceStore`, durable `(op, res, inc)` terminal fencing, atomic `committed_ops + receipt_outbox`, durable Monitor deduplication, and `SIGKILL` process-restart fault campaigns.
2. **Retained historical live LLM runs (Level B replay):** All `720` live LLM episodes (`eval/results/e5_*.json`, `eval/results/e5b_*.json`) were collected against prior immutable commit `97ecd67b8e8c44ddf9a9dbe60184259c50113c60` (`KedgeSpec v0.8.0a3`) on a dedicated model workstation and are replayed verbatim (zero API calls) through `eval/process_results.py` to regenerate `eval/generated/e5_table.tex` and `eval/generated/e5b_table.tex`.
3. **Preserved historical baselines:**
   - [Revision 5 / `0.8.0a3` (`97ecd67b`) archive](historical/revision5-0.8.0a3) preserves the exact pre-hardening deterministic results and generated tables alongside their environment manifest.
   - [Revision 4 data](historical/revision4) preserves byte copies from `f56f561ce08b548b8b091e971df9fbe70504a5c3`.
   - [Revision 5 draft data](historical/revision5-draft) preserves earlier worktree evidence prior to matched-workload corrections.

## Native Hardening Summary (`KedgeSpec v0.8.0a4`, `93329cad`)

- **Three-layer witness verification boundary (`execution/witnesses.py`):** `UntrustedWitnessClaim` (no self-asserted trust booleans) → `TrustedWitnessVerifier` (HMAC-SHA256 canonical digest, closed-enum checks, favorable verdict verification, private verification seal) → `VerifiedWitness` → fail-closed `admit_verified_witnesses` / `validate_runtime_witnesses(qualified_mode=True)` + non-admitting `analyze_witnesses_structural`.
- **Single-use durability separation (`execution/witnesses.py`):** `InProcessSingleUseStore` (`IN_PROCESS_ONLY`, rejected when `require_durable_single_use=True`) vs. `SQLiteSingleUseEvidenceStore` (`DURABLE_SINGLE_HOST`, POSIX `flock` + SQLite `BEGIN IMMEDIATE` + `PRAGMA synchronous=FULL`, transactional `AVAILABLE -> RESERVED_FOR_OPERATION -> CONSUMED`). Cross-host distributed single-use remains explicitly deferred.
- **Governance cache hardening (`compiler/pipeline.py`, `execution/admission.py`):** Single-read `read_compilation_from_bytes()`, monotonic high-water `generation` and `policy_epoch` anti-rollback checks, and pre-commit `_active()` revalidation after `_before_commit()` inside `StateStore.locked()`.
- **Explicit integration boundary:** `LocalRestart.execute()` enforces its own local SQLite admission transaction (does not call `validate_runtime_witnesses`); `admit_verified_witnesses` / `validate_runtime_witnesses` is the cross-plane witness admission API exercised by E6 Process 3 and conformance suites.
