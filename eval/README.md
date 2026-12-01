# Agent Controls as Code — Revision 4 Evaluation & Verification Artifact Package

This directory contains the deterministic benchmark suite (E1–E4), independent pure-Python ground-truth oracles, bounded Cedar compiler-refinement verifier, standalone SCC-over-pairwise reference adapter, 30-test conformance suite, retained raw JSON results, environment and seed manifests, planned LLM study protocol, and auto-generated LaTeX tables for Revision 4 of *Agent Controls as Code: Declarative Governance for Autonomous AI Systems* (companion reference specification in [../SPEC.md](../SPEC.md)).

## Evaluated Implementation & Artifact Identity

- **Evaluated Implementation Repository:** `https://github.com/openkedge/kedgespec` (Apache-2.0)
- **Evaluated Immutable Commit:** `71354dcd9dbb02baf83ca2a380659f16d7b926f8` (package version `0.5.0`, extracted cleanly via `git archive` so uncommitted local workspace edits are excluded)
- **Public `origin/main` Head Audited:** `3a584dc1e79c591351726a673bf4dd75f510c04b` (`evaluated_commit_public_on_origin_main: true`; note that `3a584dc1` adds a separate developer-preview benchmark under `benchmarks/` which is distinct from this manuscript's `eval/` suite)
- **Pinned KedgeFlow Wire Commit:** `abfe6a403f6bad56c49637b71c64d4ef64d6b69c` (disposable SQL qualification CI run `46504648464`)
- **Evaluation Artifact Status:** Maintained in this standalone manuscript artifact workspace pending user-authorized public release alongside the preprint (tracked explicitly as the sole remaining publication blocker in `REVISION4_REPORT.md`).

## Files

- `pin_loader.py` — Exports exact commit `71354dcd` via `git archive` and writes `env_manifest.json`.
- `oracles.py` — Independent pure-Python ground-truth semantic oracles: Strong Kleene K3 admissibility, uncertainty-preserving Tarjan SCC preference choice, 14-field rely-guarantee coverage compatibility checker (Procedure 1), 7-state/6-timestamp obligation automaton, overlapping alternative support-set validity, and 9-condition scoped reuse predicate.
- `scc_reference.py` — Standalone reference SCC condensation adapter layered directly over KedgeSpec's `preferences.compare()` pairwise evaluator (matched 8/8 topologies against `oracles.py`).
- `verify_cedar_refinement.py` — Bounded Cedar compiler refinement verifier over the deterministic fragment $\mathcal{L}_{\mathrm{det}}$ (6,144 exhaustive finite-domain states + 384 native `cedarpy 4.12.2` differential checks + 5 deliberately corrupted lowerings).
- `test_conformance.py` — 30-test conformance suite covering CE1–CE6 + unique-operation replay, all 8 SCC topologies, all 8 obligation timing scenarios + KedgeSpec M1 boundary compatibility, reservation correspondence & capacity contraction, overlapping shared-mandate support sets & scoped reuse, and bounded Cedar refinement.
- `run_e1_evolution.py` — Experiment E1: 5 configurations (including `Compiled-Delayed`) across 1 baseline + 6 stateless transitions + 1 unsupported transition + tamper-drift check.
- `run_e2_modality.py` — Experiment E2: Modality preservation across 12 complete + 3 partial worlds, explicit prohibition-precedence test with deletion mandate, and 8 SCC preference topologies.
- `run_e3_aggregate.py` — Experiment E3: 3 configurations (`Coordinated-ACaC`, `Independent-Coordinated`, `Uncoordinated-Snapshot`) across 5 seeds × 6 `(N, B)` grids (30 trials, 150 burst rounds, 600 paired requests) reporting both peak and per-round utilization.
- `run_e4_reasoning.py` — Experiment E4: Fair 5-way ablation (`Invalidate-All + Hist`, `Untyped-Dependency`, `Untyped-AltSupport`, `Typed-AltSupport`, `Typed-AltSupport + ScopedReuse`) with identical `100/100` historical receipt preservation, equivalent basic ACL on raw permissions, and overlapping shared-mandate support sets.
- `process_results.py` — Generates `results/summary.json` and `generated/eval_tables.tex` directly from retained raw JSON outputs.
- `run_all.py` — Master runner executing bounded refinement, all 30 conformance tests, E1–E4, and regenerating all manifests and LaTeX tables.
- `llm_study_protocol.md` — Controlled 4-condition LLM-in-the-loop replanning study protocol (scoped future experiment; not executed in Revision 4).

## Reproduction Commands

From the `kedgespec` repository root:

```bash
# Run bounded Cedar refinement, 30 conformance tests, E1–E4, and regenerate LaTeX tables
.venv/bin/python eval/run_all.py
```
