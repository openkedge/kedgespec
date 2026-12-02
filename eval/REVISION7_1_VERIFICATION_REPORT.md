# ACaC Revision 7.1 — Clean-Checkout Verification Report

**Manuscript:** *Agent Controls as Code: Declarative Governance for Autonomous AI Systems* (Revision 7.1)  
**Native Evaluated Pin:** `93329cadafb2705795300fbb3574cafd86c56cc2` (`KedgeSpec v0.8.0a4`)  
**Historical Live-LLM Pin:** `97ecd67b8e8c44ddf9a9dbe60184259c50113c60` (`KedgeSpec v0.8.0a3`, Level B replay)  
**Revision 7.1 Harness Commit ($H_{7.1}$):** `61b6d743ba704be081bf2cca3b9899a207d59b80` (`revision-7.1-freeze`)  
**Revision 7.1 Verified Snapshot ($A_{7.1}$):** `286180400f581a3c76bbc908d6f82a87d1842c16` (`revision-7.1-freeze`)  
**Reproduction Classification:** Author clean-checkout reproduction (explicitly distinguished from independent third-party replication; `research-artifacts.yml` has `0` hosted GitHub Actions runs).

---

## 1. Environment & Locked Dependencies

| Property | Value |
|---|---|
| OS / Architecture | `macOS-26.5.2-arm64-arm-64bit-Mach-O` (`arm64`, `10` CPUs) |
| Python | `3.13.9` (isolated virtual environment from `eval/requirements.lock`) |
| Core Dependencies | `cedarpy==4.12.2`, `PyYAML==6.0.3`, `jsonschema==4.26.0`, SQLite `3.50.4` |
| Source Extraction | `fresh git archive in a process-private directory with SHA-256 verification` |
| `dirty_worktree` | `false` |

---

## 2. Pre-Patch Counterexample Reproductions (Baseline `09e54e5f`) & Fixes (`61b6d743`)

Before executing the Revision 7.1 snapshot, each accounting boundary discrepancy was deterministically reproduced against unpatched `09e54e5f` and then regression-tested in E6 Campaign `F8` (`30/30` pass, `0` violations):

1. **P0 #1 — Authoritative Operation-Bound Recovery Credit (`F8a`: `10/10` pass):**
   - *Pre-patch (`09e54e5f`):* With $B=3$ and three committed 1-unit holds ($L=3, C_{\mathrm{phys}}=3$), calling `POST coordinator:/recover {"op_id": "op-1"}` without target recovery allowed a 4th commit, yielding **$L=3, C_{\mathrm{phys}}=4, B=3$**.
   - *Fix (`61b6d743`):* Target durably records `recovered=1` inside `BEGIN IMMEDIATE` and issues an HMAC-SHA256-signed 9-field `target_recovery_receipt` (`authority_domain`, `op_id`, `resv_id`, `commit_receipt_id`, `resource_id`, `incarnation`, `recoverable_quantity`, `recovery_event_id`, `trusted_issuer="target-svc"`). Coordinator `/recover` requires and verifies the receipt before transitioning `COMMITTED -> RECONCILED` at most once (authenticating target-modeled recovery, not independent physical-world recovery).
2. **P0 #2 — Strict Positive Integral Reservation Quantities (`F8b`: `10/10` pass):**
   - *Pre-patch (`09e54e5f`):* With $B=3$ and $L=2$, `POST coordinator:/reserve` with `quantity=-2` returned `reserved=True` and reduced active liability `2 -> 0`.
   - *Fix (`61b6d743`):* `validate_positive_int_quantity()` enforces strict JSON integers in $[1, 2^{62}-1]$ (`4611686018427387903`) plus overflow guards (`active + q <= MAX_SUPPORTED_QUANTITY`) across Control, canonical digest, Coordinator, Target, and SQLite `CHECK (quantity > 0)` constraints. Rejects `0`, `-1`, `-B`, `1.5`, `true`, `null`, `"1"`, and `> 2^62-1` with `400` and zero state mutation.
3. **P1 #3 — Terminal-Reservation Non-Reuse & 9-Field Duplicate Binding (`F8c`: `10/10` pass):**
   - *Pre-patch (`09e54e5f`):* Retrying `POST coordinator:/reserve` for a `RECONCILED` hold returned `reserved=True` with a fresh signed `FAVORABLE` active-reservation witness.
   - *Fix (`61b6d743`):* Coordinator persists and verifies all 9 duplicate-binding fields plus `authority_domain`, `accounting_epoch`, and `msid`: active holds (`RESERVED`, `EFFECT_PENDING`, `OUTCOME_UNKNOWN`) return idempotent witness only on full match (allowing compatible tenet-only `policy_epoch` rollovers preserving `msid`); `COMMITTED` returns historical lookup only (no witness); `RELEASED` and `RECONCILED` return `409 TERMINAL_RESERVATION_NOT_REUSABLE:<STATE>`; conflicting reuse returns `409 CONFLICTING_OP_ID_REUSE`.

---

## 3. Clean-Checkout Verification Results

### Run 1 — Primary Clean Clone of Harness Commit `61b6d743` (Recorded in Snapshot `28618040`)

Commands executed in a fresh `git clone` at `61b6d743ba704be081bf2cca3b9899a207d59b80` with an isolated locked virtual environment (no editable install during `run_all.py`):

```sh
python3.13 -m venv /tmp/venv-rev71
/tmp/venv-rev71/bin/python -m pip install -r eval/requirements.lock
/tmp/venv-rev71/bin/python eval/run_all.py --output /tmp/out-rev71
/tmp/venv-rev71/bin/python -m pip install -e . --no-deps
/tmp/venv-rev71/bin/python -m unittest discover -s tests
/tmp/venv-rev71/bin/python -m unittest discover -s conformance
```

Observed results:
- **Qualification:** `PASSED_BOUNDED_RESEARCH` (`dirty_worktree: false`, `0` `src/` diff vs `93329cad`).
- **Evaluation oracle & conformance suites (`eval/test_*.py`):** **`57/57` PASS** (`28/28` adversarial negative witness cases, `10/10` Theorem 1 concrete-edge proof-regression vectors, `10/10` single-use durability / 4-PID race checks, Proposition 3 bounded BFS `525` states / `6,250` transitions / `0` violations / `4/4` defective mutants caught).
- **Native Cedar refinement:** `6,144/6,144` exact matches (`0` mismatches, `5/5` mutations detected).
- **E1–E4:** E1 `0/174` Ctrl AD & `0/336` cross-plane disagreements; E2 `0/25` AD & `0/35` DL (`8/8` SCC); E3 `0/150` invariant violations across `30` trials (`329/329` committed, `93.6%` round / `74.6%` time-weighted util, `3.105 / 6.544 ms` warm cache vs `0.487 / 1.072 ms` lock-matched bare SQLite, `31.817 / 69.543 ms` cold reload); E4 `0/380` all / `0/280` active false invalidations, `0/220` missed, `0/420` improper reuse (`238.6 us` med / `295.5 us` p95).
- **E6 Bounded 4-Process Loopback RPC (`F1`–`F8`, Classification 2, Option A):** **`0` violations across all 8 campaigns**:
  - `F1`: `20/20 + 8/8` (`0` violations)
  - `F2`: `20/20 + 10/10` + concurrent revoke+rollover (`0` violations)
  - `F3`: `20/20` rounds, `80` reqs, $B=3$, peak `3`, `5/5` dropped acks reconciled, `0` duplicates (`0` violations)
  - `F4`: `20/20 + 4/4` (`0` violations)
  - `F5`: `20/20 + 2/2` (`0` violations)
  - `F6`: `20/20 + 4/4` (`0` violations)
  - `F7`: `9/9` (`0` violations)
  - `F8`: **`30/30`** (`10/10` recovery receipts + `10/10` quantity validation + `10/10` terminal non-reuse & 9-field binding, `0` violations)
- **E6 Loopback Latency (med / p95):**
  - Control auth: `1.51 / 2.09 ms` (`n=80`)
  - Coordinator reserve: `0.71 / 0.93 ms` (`n=80`)
  - Target Proc. 1b + outbox: `0.91 / 1.13 ms` (`n=25`)
  - Monitor / NRL ingest: `1.41 / 2.06 ms` (`n=25`)
  - **End-to-end 4-process:** **`5.71 / 6.84 ms`** (`n=25`)
- **Level B Historical E5/E5b Replay (`0` API calls):** Regenerated `e5_table.tex` (`312c8892...`) and `e5b_table.tex` (`1d59c161...`) byte-identically from the `7` unmodified `97ecd67b` raw JSONs; verified workspace-inspection sensitivity (`11/60 -> 10/52`, `15/60 -> 15/56`, `35/60 -> 30/55`, `60/60 -> 55/55`).
- **Native test suite (`tests/`):** `163/165` PASS (`2` optional external-engine skips).
- **Portable specification conformance (`conformance/`):** `3/3` OK (`CORE: PASSED`).

### Run 2 — Independent Second Clean Clone of Snapshot Commit `28618040`

- **Manifest & Source Integrity Verification:**
  - `eval/manifest.json` `harness_source_sha256`: **`18/18` exact SHA-256 matches** against both `61b6d743` and `28618040`.
  - `eval/manifest.json` `files_sha256`: **`19/19` exact SHA-256 matches** against `28618040`.
  - `eval/historical_llm_manifest.json` `files_sha256`: **`15/15` exact SHA-256 matches** against `28618040`.
  - `SPEC.md`: exact SHA-256 match (`56b99f8b64ac8862c11e32788e1dc06158a2fabbc044827d7c6cd59155e1f446`).
  - Generated LaTeX tables (`eval_tables.tex`, `e5_table.tex`, `e5b_table.tex`, `e6_table.tex`): exact byte-for-byte match with the submitted manuscript tables.
- **Re-executed `eval/test_*.py` (`57/57` OK) and `eval/run_e6_distributed_rpc.py`:** Exact deterministic parity across `F1, F2, F4, F5, F6, F7, F8` (`30/30`), `F3` `20/20` rounds / `0` violations / peak `3` / `6/6` dropped-ack reconciliations (`5/5` in Run 1) / `0` duplicates, E2E loopback latency `5.86 / 7.09 ms`.
