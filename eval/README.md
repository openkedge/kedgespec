# Reproduce the Agent Controls as Code Evaluation

| Identity | Value |
|---|---|
| Current protocol | `acac-evaluation/revision7.1-submission-freeze` |
| Evaluated deterministic implementation | `93329cadafb2705795300fbb3574cafd86c56cc2` (KedgeSpec `v0.8.0a4`, M1–M7 native hardened) |
| Retained live-LLM implementation (E5/E5b) | `97ecd67b8e8c44ddf9a9dbe60184259c50113c60` (KedgeSpec `v0.8.0a3`, Level B replay) |
| Evaluation harness | `61b6d743ba704be081bf2cca3b9899a207d59b80` (`revision-7.1-freeze`); each rerun records checkout commit, `dirty_worktree`, and `18/18` harness source SHA-256s |
| Reference specification | [SPEC.md](../SPEC.md) (`acac-spec/0.8-draft`, implementation-independent) and [normative-semantics.md](../spec/normative-semantics.md) |
| Retained outputs | Verified Revision 7.1 snapshot `286180400f581a3c76bbc908d6f82a87d1842c16` (`F1`–`F8`, `30/30` `F8`) in `eval/results/`, `eval/generated/`, `eval/manifest.json`, `eval/historical_llm_manifest.json`, [ARTIFACT_INDEX.md](ARTIFACT_INDEX.md), and [REVISION7_1_VERIFICATION_REPORT.md](REVISION7_1_VERIFICATION_REPORT.md) |

## Reproducibility Levels

### Level A — Deterministic End-to-End Re-execution (Zero External APIs)

Requires Git, Python 3.13+, and dependencies from `eval/requirements.lock`. Runs offline against pinned immutable commit `93329cadafb2705795300fbb3574cafd86c56cc2` extracted via `git archive`:

```sh
python3.13 -m venv build/research-venv
build/research-venv/bin/python -m pip install -r eval/requirements.lock
# 1. Native KedgeSpec test suite (165 tests: 163 OK + 2 optional external-engine skips)
build/research-venv/bin/python -m pip install -e . --no-deps
build/research-venv/bin/python -m unittest discover -s tests
# 2. Full pinned deterministic evaluation (57 oracle/conformance tests, refinement, E1-E4, E6)
build/research-venv/bin/python eval/run_all.py --output build/research-run
```

The output directory must be new and outside `eval/`. `eval/run_all.py` extracts commit `93329cad` into a private directory, verifies module origins and SHA-256 hashes, runs all deterministic suites and independent verification oracles, and emits `manifest.json`, `env_manifest.json`, raw JSONs, `summary.json`, `generated/eval_tables.tex`, and `generated/e6_table.tex`. Exact latency timings vary with hardware load; all semantic counts, violation totals, and model-checker counts are deterministic.

### Level B — Retained Live-LLM Replay (Zero API Calls)

Regenerates `e5_table.tex` and `e5b_table.tex` verbatim from the 720 retained historical `0.8.0a3` (`97ecd67b`) live-LLM episode logs (`eval/results/e5_*.json`, `eval/results/e5b_*.json`) after strict JSON-schema validation:

```sh
build/research-venv/bin/python eval/process_results.py \
  --e5-inputs eval/results/e5_sglang_qwen3_8b.json eval/results/e5_codex_cli.json eval/results/e5_claude_cli.json \
  --e5-model-labels e5_codex_cli.json=GPT-5.6 e5_claude_cli.json=claude-fable-5 \
  --e5-table-label tab:e5-results \
  --e5-suite-title "Experiment E5 — Core Suite S1--S6" \
  --e5-tex-out build/research-run/generated/e5_table.tex

./eval/run_e5b_package.sh --render
```

### Level C — Optional New Live-LLM Execution

See [llm_study_protocol.md](llm_study_protocol.md) and [E5_LLM_EXECUTION_GUIDE.md](E5_LLM_EXECUTION_GUIDE.md). Validate fixtures with zero LLM calls via `./eval/run_e5b_package.sh --dry-run`. New live runs depend on external/local model serving availability and hosted provider sampling.

## Experimental Protocol

| Experiment | Scope and Assurance Qualification |
|---|---|
| Conformance & Formal Oracles | `57` tests in `eval/test_adversarial_witnesses.py`, `eval/test_conformance.py`, and `eval/test_pin_loader.py`: `28/28` adversarial negative witness cases (native + independent oracle), `10/10` Theorem 1 proof-regression vectors over concrete-edge `Invalidates_phi(z, tr, z')` (incl. dynamic Class 5 quantity `1->2` and accounting-epoch `4->5`), and Proposition 3 substantive 12-transition bounded BFS (`525` states, `6,250` transitions, `0` violations, `4/4` defective watermark-recomputing/mode/credit mutants caught, plus liveness nuance traces). |
| Refinement | Exhaustive `6,144`-state native `cedarpy 4.12.2` bounded refinement (`0/6,144` mismatches) + `5/5` mutation detections. |
| E1 | Cross-plane governance evolution across 7 revisions $\times$ 64 cases = 448 evaluations per configuration, plus 1 unsupported-transition gate and 1 local tamper-drift check. |
| E2 | Modality preservation across 12 complete worlds $\times$ 5 candidates + 12 partial worlds, comparing separated oracle, compiled ACaC, independent equivalent, and hardened-preference negative control. |
| E3 | Dynamic capacity coordination over 30 trials (150 concurrent burst rounds, 600 paired requests, 90 scheduled ack drops) across `Coordinated-ACaC` (hardened read-once cache + high-water anti-rollback + pre-commit revalidation; warm and cold timings), `Independent-Coordinated` (SQLite busy-wait), `Independent-Coordinated-Flock` (lock-matched POSIX `flock`), and `Uncoordinated-Snapshot`. |
| E4 | Five-way typed reasoning and revalidation ablation across 100 synthetic graphs (600 core nodes, 500 cross-agent reuse checks) plus real SQLite protected-operation fixture (`M7` revalidation latency). |
| E5 / E5b (Level B) | `720` retained live LLM episodes recorded on `97ecd67b` (`0.8.0a3`) across `C1`–`C4` (cumulative combined configurations) for `Qwen/Qwen3-8B` (320 eps incl. `notemp` control), `GPT-5.6` via Codex CLI (200 eps), and `claude-fable-5` via Claude CLI (200 eps). Hash-verified in `eval/historical_llm_manifest.json`; relabels historical Codex CLI totals as wrapper-reported token proxy, provides workspace-inspection (`11/60` vs. `10/59`) and Claude `num_turns=2` sensitivity analyses, and distinguishes BAL from formal $\mathrm{DL}$. |
| E6 (Classification 2) | Bounded process-separated cross-plane qualification across 4 OS subprocesses over loopback HTTP/JSON-RPC using **Option A: Acknowledged Revocation Barrier** across `F1`–`F7` with Control crash-restart barrier recovery (Fault Cases A & B), 6-case equal-epoch duplicate ACK vs. conflict rejection, fail-closed `TrustedWitnessVerifier` + `admit_verified_witnesses`, durable `SQLiteSingleUseEvidenceStore` (incl. crash-after-consume-before-commit safe rejection), recomputed canonical digest + 7-field replay binding, isolated reset domains, deterministic logical clocks, durable `(op, res, inc)` terminal fencing, atomic `committed_ops + receipt_outbox`, and durable Monitor deduplication. |
