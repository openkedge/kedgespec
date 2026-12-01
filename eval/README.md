# Reproduce the Agent Controls as Code evaluation

| Identity | Value |
|---|---|
| Current protocol | `acac-evaluation/revision7` |
| Evaluated implementation | `97ecd67b8e8c44ddf9a9dbe60184259c50113c60` (KedgeSpec `v0.8.0a3`, M1–M7 native) |
| Evaluation harness | The checkout's Git commit and SHA-256 of the evaluation sources, recorded per run |
| Manuscript | Revision 7 (`agent_controls_as_code.tex`, `SPEC.md` `0.7-draft`); earlier Revision 4/5 artifacts retained in `historical/` |
| Reference semantics | [Normative semantics](../spec/normative-semantics.md), `SPEC.md`, and the finite protocols below |
| Retained results | `eval/results/*.json` (Revision 7), [Revision 4](historical/revision4), [Revision 5 draft](historical/revision5-draft), [corrected runs](runs) |

## Reproduce

Use a full Git checkout of this repository with `origin/main` available, CPython 3.13 and Git. A shallow checkout can fetch history with `git fetch --unshallow origin`. The local run used macOS arm64. The dedicated Linux workflow is defined in the repository.

```sh
python3.13 -m venv build/research-venv
build/research-venv/bin/python -m pip install -r eval/requirements.lock
build/research-venv/bin/python eval/run_all.py --output build/research-run
```

The output directory must be new and outside `eval/`. The harness checks the fixed historical pin, extracts its source and schemas into a fresh private directory, and verifies module origins and content hashes. The environment manifest records locally fetched ancestry. Public ancestry was checked separately by comparing the historical implementation to the reviewed public revision. [GitHub comparison](https://github.com/openkedge/kedgespec/compare/71354dcd9dbb02baf83ca2a380659f16d7b926f8...f56f561ce08b548b8b091e971df9fbe70504a5c3)

The output includes raw JSON, checksums, scope and counts, seeded workload, native engine and package versions, the LaTeX tables, and subprocess restart evidence. Run `python eval/process_results.py --output build/research-run` to regenerate the summary and tables from that run. Use an environment without an imported current KedgeSpec. Research exercises Cedar and SQLite and requires no external providers, accounts, model API, or existing product install.

## Experimental protocol

| Experiment | Comparison and scope |
|---|---|
| E1 | Five authoring and adoption configurations across seven revisions and 64 candidates per revision. Compiled-Delayed isolates delayed adoption. Independent-Incomplete misses the cap tightening, prohibition and evidence changes by design. The synchronized independent baseline retains equivalent intended mandatory semantics. Actual local drift is separately tested by tampering with an installed Cedar artifact. |
| E2 | Separated finite oracle, compiled Cedar and harness, hand-authored Python decision procedure, and hardened-tenet fault control. Direct comparison uses native preferences. SCC condensation uses a companion adapter. |
| E3 | A single workload fixes seed, principals, resource identities, quantities, expiry probes, designated acknowledgment losses and a conditional recovery rule across four configurations: `Coordinated-ACaC` (warm SHA-256 cache + cold reload), `Independent-Coordinated` (SQLite `BEGIN IMMEDIATE` busy-wait), `Independent-Coordinated-Flock` (lock-matched POSIX `flock` + SQLite), and `Uncoordinated-Snapshot`. Per-concurrency ($N \in \{2,4,6\}$) latency distributions diagnose the `sqliteDefaultBusyCallback` tail anomaly. |
| E4 | Five typed-reasoning ablations over 100 synthetic graphs. A separate protected-operation fixture uses a real SQLite reservation, effect journal, duty, and scoped ledger checks. Assurance labels in synthetic graphs are declared fixtures. |
| E5 / E5b | 720-episode live LLM-in-the-loop study (`eval/run_e5_llm_pilot.py`, `eval/run_e5b_package.sh`) across `C1`–`C4` with disaggregated static policy denials vs. dynamic contention probes across `Qwen/Qwen3-8B`, `GPT-5.6`, and `claude-fable-5`: core suite `E5` (`S1`–`S6`, 360 primary + 120 sampling-control episodes in `results/e5_*.json`) and hard frontier suite `E5b` (`S7`–`S10`, 240 live episodes in `results/e5b_*.json`, `0/720` safety violations, `C4` reaching `90/90` on E5 and `60/60` on E5b vs. `11/60` for `C1`). |
| E6 | Four-process loopback HTTP/JSON-RPC cross-plane benchmark (`eval/run_e6_distributed_rpc.py`) decoupling Control (`CedarAdapter`), Coordinator (SQLite daemon), Target Proxy (native Procedure 1b + `SingleUseEvidenceStore`), and Monitor/NRL (`ObligationAutomaton` + M7 `Ledger`) across five fault classes (`F1`–`F5`). |
| Refinement & Conformance | Exhaustive 6,144-state native `cedarpy 4.12.2` bounded refinement + 5 mutation checks, plus 52 conformance, pin-loader, Lemma 1 seven-class preservation discharge, and Proposition 3 dynamic draining watermark tests (`eval/test_conformance.py`, `eval/test_pin_loader.py`). |

The E3 harness observes authoritative transaction snapshots at explicit points and checks known uncertainty against the exact operation's hold and committed receipt. It also measures physical target state from the resource and recovery tables. Comparing `Independent-Coordinated` against `Independent-Coordinated-Flock` isolates SQLite busy-wait tail amplification from steady-state governance overhead.

For live study design, adapter setup, and running `E5b` on a model workstation, see [llm_study_protocol.md](llm_study_protocol.md) and [E5_LLM_EXECUTION_GUIDE.md](E5_LLM_EXECUTION_GUIDE.md). Validate the `E5b` package locally with zero LLM calls via `./eval/run_e5b_package.sh --dry-run`.

## Historical replay and supplemental performance

After installing the research dependencies, replay the unchanged Revision 4 harness in a disposable full-history checkout with `python eval/replay_revision4.py --output build/revision4-replay`. The wrapper materializes the pinned schema resources in the original harness's expected source layout. It writes only inside the new checkout and preserves the retained Revision 4 artifacts. Timings and scheduled winners can vary.

Run `python eval/coordination_benchmark.py --output build/matched-coordination.json` for a separate paired SQLite coordination-only benchmark and native end-to-end distribution. The release qualification records [its retained measurements](../docs/qualification/matched-coordination.json).
