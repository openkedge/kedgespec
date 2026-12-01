# Reproduce the Agent Controls as Code evaluation

| Identity | Value |
|---|---|
| Corrected protocol | `acac-evaluation/revision5-m9a.1` |
| Evaluated implementation | `71354dcd9dbb02baf83ca2a380659f16d7b926f8` (KedgeSpec 0.5.0, M7) |
| Evaluation harness | The checkout's Git commit and SHA-256 of the evaluation sources, recorded per run |
| Manuscript | Revision 4 retained, Revision 5 draft retained, corrected Revision 5 qualified separately |
| Reference semantics | [Normative semantics](../spec/normative-semantics.md) and the finite protocols below |
| Retained results | [Revision 4](historical/revision4), [Revision 5 draft](historical/revision5-draft), [corrected runs](runs) |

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
| E3 | A single workload fixes seed, principals, resource identities, quantities, expiry probes, designated acknowledgment losses and a conditional recovery rule. Both transactional coordinators lose the response only when the designated operation durably commits. The snapshot negative control cannot reserve or reconcile. Each configuration can admit different winners. |
| E4 | Five typed-reasoning ablations over 100 synthetic graphs. A separate protected-operation fixture uses a real SQLite reservation, effect journal, duty, and scoped ledger checks. Assurance labels in synthetic graphs are declared fixtures. |
| Refinement | Revision 4 retains 6,144 formal states and 384 native checks. The corrected protocol exercises all 6,144 states through the independent interpretation and through native Cedar, with separate mutation confirmations. |

The E3 harness observes authoritative transaction snapshots at explicit points and checks known uncertainty against the exact operation's hold and committed receipt. It also measures physical target state from the resource and recovery tables. Reservation stages and independent coordinator timings cover different boundaries. Compare the labelled stages, counts, and latency distributions. Preserve the historical reservations medians for context. Winner identities, counts conditional on winner selection, and timings can vary across reruns.

For live study design and adapter setup, see the [LLM study protocol](llm_study_protocol.md). The model study status remains `NOT_EXECUTED`.

## Historical replay and supplemental performance

After installing the research dependencies, replay the unchanged Revision 4 harness in a disposable full-history checkout with `python eval/replay_revision4.py --output build/revision4-replay`. The wrapper materializes the pinned schema resources in the original harness's expected source layout. It writes only inside the new checkout and preserves the retained Revision 4 artifacts. Timings and scheduled winners can vary.

Run `python eval/coordination_benchmark.py --output build/matched-coordination.json` for a separate paired SQLite coordination-only benchmark and native end-to-end distribution. The release qualification records [its retained measurements](../docs/qualification/matched-coordination.json).
