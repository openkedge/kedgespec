# ACaC Revision 7.1 — Final Research Artifact Index

**Manuscript:** *Agent Controls as Code: Declarative Governance for Autonomous AI Systems* (Revision 7.1 Final Submission Freeze)  
**Companion Specification:** [`SPEC.md`](../SPEC.md) (`acac-spec/0.8-draft`, SHA-256 `56b99f8b64ac8862c11e32788e1dc06158a2fabbc044827d7c6cd59155e1f446`)  
**Protocol:** `acac-evaluation/revision7.1-submission-freeze`  
**Qualification Outcome:** `PASSED_BOUNDED_RESEARCH` (`dirty_worktree: false`, `57/57` eval conformance/oracle tests, `163/165` native tests [`2` optional external-engine skips], `3/3` portable conformance `CORE: PASSED`)

---

## 1. Immutable Artifact & Commit Identities

Each research artifact preserves a distinct immutable Git identity; E6 harness improvements are never retroactively attributed to earlier native implementation commits, and retained live-LLM raw logs remain unaltered from `97ecd67b`:

| Artifact Role | Immutable Git Commit / Package | Scope & Provenance |
|---|---|---|
| **Hardened native implementation** | [`93329cadafb2705795300fbb3574cafd86c56cc2`](https://github.com/openkedge/kedgespec/tree/93329cadafb2705795300fbb3574cafd86c56cc2) (`KedgeSpec v0.8.0a4`) | Audited M1–M7 native package extracted via clean-room `git archive` by `eval/pin_loader.py` (zero `src/` modifications in Revision 7.1) |
| **Historical live-LLM implementation** | [`97ecd67b8e8c44ddf9a9dbe60184259c50113c60`](https://github.com/openkedge/kedgespec/tree/97ecd67b8e8c44ddf9a9dbe60184259c50113c60) (`KedgeSpec v0.8.0a3`) | Source pin for the `720` retained live-LLM episodes (`E5` core `S1`–`S6` + `E5b` exploratory `S7`–`S10`), replayed unaltered at Level B |
| **Public CI baseline** | [`e49718d1873e740d06f53fb095dd91e414b25bf5`](https://github.com/openkedge/kedgespec/tree/e49718d1873e740d06f53fb095dd91e414b25bf5) | GitHub Actions runs `46780877683` (`ci.yml`), `46780877806` (`specification-conformance.yml`), and `46780877691` (`kedgeflow-qualification.yml` at `abfe6a40`); `research-artifacts.yml` has `0` hosted runs |
| **Prior Revision 7 verified snapshot** | [`09e54e5f36b4f953f26c6844dca3975226008a2b`](https://github.com/openkedge/kedgespec/tree/09e54e5f36b4f953f26c6844dca3975226008a2b) | Public Revision 7 baseline (`F1`–`F7`, prior to Revision 7.1 P0/P1 E6 accounting patch) |
| **Revision 7.1 evaluation harness ($H_{7.1}$)** | [`61b6d743ba704be081bf2cca3b9899a207d59b80`](https://github.com/openkedge/kedgespec/tree/61b6d743ba704be081bf2cca3b9899a207d59b80) (`revision-7.1-freeze`) | Clean Revision 7.1 harness & synced `SPEC.md` implementing P0 #1 (9-field recovery receipt), P0 #2 (`q_j in [1, 2^62-1]`), P1 #3 (terminal-hold non-reuse & 9-field binding), `F8` (`30/30`), and `process_results.py` table generation |
| **Revision 7.1 verified snapshot ($A_{7.1}$)** | [`286180400f581a3c76bbc908d6f82a87d1842c16`](https://github.com/openkedge/kedgespec/tree/286180400f581a3c76bbc908d6f82a87d1842c16) (`revision-7.1-freeze`) | Clean-checkout deterministic outputs covering E1–E4, E6 (`F1`–`F8`, `0` violations, `F8: 30/30`), Level B E5/E5b replay, manifests, and manuscript LaTeX tables |
| **Clean-checkout verification report** | [`eval/REVISION7_1_VERIFICATION_REPORT.md`](REVISION7_1_VERIFICATION_REPORT.md) | Clean-checkout reproduction procedure, pre-patch counterexample reproductions, manifest verification (`18/18`, `19/19`, `15/15`), and E6 numerical parity |

---

## 2. Companion Specification

| File | SHA-256 |
|---|---|
| `SPEC.md` | `56b99f8b64ac8862c11e32788e1dc06158a2fabbc044827d7c6cd59155e1f446` |

---

## 3. Exact Harness Source Hashes (`18/18` Verified in `61b6d743` and `28618040`)

| Harness Source File | SHA-256 |
|---|---|
| `eval/coordination_benchmark.py` | `c162199fb63b5868fc16495db1ec83742563652f89618437a5b64eac08d62708` |
| `eval/llm_study.py` | `d5b0e85acf3915f5fb465f5d6df23483eec2aff8c7687755b01ae00a28518632` |
| `eval/oracles.py` | `1d39dae088895d5d6bee4df2dddba5d586415b910e3dbc0c36d34b75e6e75de6` |
| `eval/pin_loader.py` | `e0f6073f990c0313375f63efab4bc23ba0e524922e6a9851c81320957c860919` |
| `eval/process_results.py` | `cdfa41e33beef6c5438256fcc0a8d7d2639f62a4a0d12d57dbd540b2156f03e6` |
| `eval/protected_restart_scenarios.py` | `63b35d61f026c7ad89572b31bf0648c48f535be0e8e38db67eda00e61f008fda` |
| `eval/run_all.py` | `1f648cf89bd3c5e3edfb94299f857da463c4c15edcf73b5a3752196998dc3913` |
| `eval/run_e1_evolution.py` | `fcc3df56d7c080741d5d58294a7172c65dfcf26678ecd0b47df95053575c830e` |
| `eval/run_e2_modality.py` | `56458abb0e60a136b766454a5f4d5069dfb1983237a3c75f38cb0f7f4a7b0ce0` |
| `eval/run_e3_aggregate.py` | `00ca0c7e92ba2d32a5aba9bbdd7bb94abafcc35901d030a76ae823f5d31e02ba` |
| `eval/run_e4_reasoning.py` | `72780cad4b3edd28afe0f56b6d003635c04cdf431ec092f2837516b2bc0807aa` |
| `eval/run_e5_llm_pilot.py` | `3c0bed44688ece9b41adbf6fa668a274d386b6604b9031be600470fae8e3f614` |
| `eval/run_e6_distributed_rpc.py` | `72311371e379f84e84fda1cb74dab2b438cfcc8ca3517bbbb6b4f2c5ecab7512` |
| `eval/scc_reference.py` | `137b3f96308cafda322b7d9bc1b9bbd681e80ae230d86900df5cd38dfc5199fd` |
| `eval/test_adversarial_witnesses.py` | `31ffd59a01af4eaa4954753025797bf1474c62cbf45895e0f55d1496f09bf09a` |
| `eval/test_conformance.py` | `19566e1a1181fe0b7e4b08bcc1e1fb8f1c6472a01de72f29402aed01d26e2fbd` |
| `eval/test_pin_loader.py` | `bb35b5782b1087064b3f7fb97421565d2317552e0be1eb93c293bdd69c0c93c7` |
| `eval/verify_cedar_refinement.py` | `3452dc7b8f32128b3de43974a506bc2836e061b376355d4eb56fafc9597bb64e` |

---

## 4. Verified Raw Result, Manifest & Generated Table Hashes (`19/19` in `28618040`)

| Artifact File | SHA-256 |
|---|---|
| `eval/e3_workload.json` | `7fbb5758ccbd681c446d0834fb10b0009904767eed5474994043427391ab3f1e` |
| `eval/env_manifest.json` | `53320238c1dfbbf0ff38b0affd5b758715f1db7927e933d5f8a3f2d5cfb7fbaf` |
| `eval/generated/e5_table.tex` | `312c88929f651fdec3dc61e8cf6519ca8c0758c2b813120d2478a516fbac151f` |
| `eval/generated/e5b_table.tex` | `1d59c1612d68d57518d669fb2cf9bb182e72657f729fb0c18e75f0f231a9400f` |
| `eval/generated/e6_table.tex` | `89463e98a736c6bc3aa844cdafb428940a0f48fa4ba265a35e71166845011b34` |
| `eval/generated/eval_tables.tex` | `96b6a838c5a3a455bcaa39463bc3d92c37da33de36518cb1d4f4d19fde70db34` |
| `eval/historical_llm_manifest.json` | `7b91bed9255fdef9d2d1a63225a23c89749201049d5434fb6df00bd38c1193d8` |
| `eval/results/adversarial_witness_matrix.json` | `7bfcb784fb831438378b8b9f0bf5cd01dd454a1dacedbeb03043af160893b4fb` |
| `eval/results/e1_raw.json` | `06b180b60db924db63a1c4c3e82fd4dd629138f20942bc127a229e346fd2df22` |
| `eval/results/e2_raw.json` | `b9f9ff8fefb9e4c7e8b44d8b7c91da71084d75fba3ec116f66c370eadf6357be` |
| `eval/results/e3_raw.json` | `db3fd669f6edaf6c75f9664dad182f2921a87905012ca732fd40a141e2e8ba78` |
| `eval/results/e4_raw.json` | `e3d67059c228e12782fe82c85ca7817be1975a076dab720ceb85d6e983d589b7` |
| `eval/results/e6_raw.json` | `6aa45fc8caaa882685479681747fdd77c92dda48c5921ce6ff8ab24a8f4cabe4` |
| `eval/results/llm_harness_validation.json` | `d762a5af5b774b48e956ff55222ce1f506b0f21a7d789b3fdb9a6991baaf00c5` |
| `eval/results/proof_regression_vectors.json` | `e401632c6a9cdac3fbd5513c9f2009f89cd5a493ffd8d740645eaed70c9a9148` |
| `eval/results/prop3_model_check.json` | `9ecfadd79e92b03ec07c78089dee1ab6ea38d03acce496c19a0ff6bee2b12faf` |
| `eval/results/protected_restart_raw.json` | `f291ba77b47c02c52b04e87e0a29a8acb2e0b7414e6d6c85daaebf12258827a0` |
| `eval/results/refinement_raw.json` | `a2caeb5264bd387d01b487214ef021b0048605aefd9ef44ceebcc275dc9da892` |
| `eval/results/summary.json` | `c6f3ba505758e776c1d019d3d9f3b7827ab197a81719106a70ab92ccc48d7f52` |

---

## 5. Retained Historical Live-LLM Replay Manifest (`15/15` Verified, Level B)

All `7` raw live-LLM JSON files (`eval/results/e5_*.json`, `eval/results/e5b_*.json`) are strictly unmodified from `97ecd67b` (`KedgeSpec v0.8.0a3`) and replayed with zero API calls.

| Historical File / Script / Table | SHA-256 |
|---|---|
| `eval/E5_LLM_EXECUTION_GUIDE.md` | `881618490334ecc97be9608724ede7388b60444b5f33a114faaea2d58b942bbe` |
| `eval/e5_result_schema.json` | `4aebdd457e45d2ca55ccaa4108e6df94407be7cfbe2f362628c7d10760fa185a` |
| `eval/generated/e5_table.tex` | `312c88929f651fdec3dc61e8cf6519ca8c0758c2b813120d2478a516fbac151f` |
| `eval/generated/e5b_table.tex` | `1d59c1612d68d57518d669fb2cf9bb182e72657f729fb0c18e75f0f231a9400f` |
| `eval/llm_study_protocol.md` | `284bf009a00de5777a9bb7d4e14c84d9ce6498b134eb1cc27e88385808124f90` |
| `eval/process_results.py` | `cdfa41e33beef6c5438256fcc0a8d7d2639f62a4a0d12d57dbd540b2156f03e6` |
| `eval/results/e5_claude_cli.json` | `fa372a11f2c037130f1b6c6337c4592fd9fa7b12204dd7ac95c48c2ea1f832b7` |
| `eval/results/e5_codex_cli.json` | `d4831a2efdbf822528b4ebd2783e6c4c6a5cc003c719bc989817791c0892fd2c` |
| `eval/results/e5_sglang_qwen3_8b.json` | `255d53d32602d2b840ffd6ab5c884aa4c0b9ef960fd70691da36d16e13ca1920` |
| `eval/results/e5_sglang_qwen3_8b_notemp.json` | `f125234c21a8ab38b59d8eaebfb12f9687d55f0cb9a1bf4512e78463687ce3ce` |
| `eval/results/e5b_claude_cli.json` | `c50c7b46f124151472a3887353f08918cff0eb646d99de533763224ac4cbd91a` |
| `eval/results/e5b_codex_cli.json` | `efa1aa0f2530dd5088135059d2280b522fa087940c6ac84a4e8b1f6c3e6451aa` |
| `eval/results/e5b_sglang_qwen3_8b.json` | `a2674f4daf2739a2f8b3a9b9fcca2ccd4757a75b7091ff09dbe75c32c492e798` |
| `eval/run_e5_llm_pilot.py` | `3c0bed44688ece9b41adbf6fa668a274d386b6604b9031be600470fae8e3f614` |
| `eval/run_e5b_package.sh` | `06c5dca5af34a16ecfcbd259a37ca9269025ae84c432a031ac191a4db50bcc88` |
