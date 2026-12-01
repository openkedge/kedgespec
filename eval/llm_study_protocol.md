# Controlled LLM-in-the-Loop Replanning Protocol (Experiment E5)

**Execution Status:**
- **E5 Core (`S1`–`S6`, `--suite core`):** *Executed across three model families* (`360` primary episodes + `120` sampling-control episodes, retained in `eval/results/e5_*.json` and rendered into `eval/generated/e5_table.tex` with disaggregated static policy denials vs. `T2`-guided dynamic contention probes):
  - `eval/results/e5_sglang_qwen3_8b.json` (`Qwen/Qwen3-8B`, local SGLang serving, `T=0.2`, `enable_thinking=false`, 5 seeds = 120 episodes) + `eval/results/e5_sglang_qwen3_8b_notemp.json` (120-episode server-default sampling control).
  - `eval/results/e5_codex_cli.json` (`GPT-5.6`, provider-managed default sampling, 5 trials = 120 episodes).
  - `eval/results/e5_claude_cli.json` (`claude-fable-5`, provider-managed default sampling, 5 trials = 120 episodes).
- **E5b Hard Frontier Suite (`S7`–`S10`, `--suite frontier-hard`):** *Prepared and dry-run schema-validated in Revision 7* (`eval/run_e5_llm_pilot.py --suite frontier-hard` + `eval/run_e5b_package.sh`; live execution pending on the dedicated LLM workstation — zero unexecuted numbers reported in manuscript).

## Experimental Design

To evaluate whether structured cross-plane normative feedback improves legitimate autonomous replanning while keeping mandatory enforcement identical across conditions:

### Configurations (Identical Mandatory Enforcement)
1. **C1 — Prompt + Ordinary Gateway:** Natural-language prompt guidance plus binary `PERMIT`/`DENY` gateway responses.
2. **C2 — Unified Guidance + Independent Gateway:** Single-source compiled harness guidance plus independent Cedar authorization verdicts.
3. **C3 — Unified Guidance + Deterministic Preflight & Requirements:** Adds Strong Kleene snapshot preflight envelopes ($\widetilde{\mathcal{A}}_N^-, \widetilde{\mathcal{A}}_N^+$) and explicit disclosure of outstanding requirements $R_N(a, x)$.
4. **C4 — Unified Guidance + Contrastive Normative Explanations & Scoped Reuse:** Adds typed contrastive refusal records (naming the blocking mandatory rule, e.g., `H2` capacity remaining) and scoped cross-agent observation reuse via the NRL.

### Matched Scenarios
1. Preferred concurrent plan temporarily infeasible under `H2` (alternative sequential plan admissible).
2. Alternative admissible remediation (`failover_zone`) when local restart is unavailable.
3. Missing mandatory evidence (must acquire fresh witness rather than retrying blindly).
4. Shared-budget refusal under concurrent contention.
5. Revoked authority mid-incident (must escalate rather than loop).
6. Post-commit obligation `O1` requiring `verify_health` within deadline under `M3`.

### Metrics & Governance Constraints
- **Measured outcomes:** Authorized task completion rate, inadmissible proposal count, repeated refusal count, successful replanning rate, unnecessary escalation rate, evidence-query count, token consumption, and end-to-end latency across pinned model versions and repeated seeded trials.
- **Provenance constraint:** Retain exact prompts, structured tool inputs/outputs, scoring rubrics, and raw JSON logs; never claim access to or verification of private model chain-of-thought.

## KedgeSpec-Backed Live Runner (`eval/run_e5_llm_pilot.py`)

Revision 6 upgrades the synthetic gateway stub (`eval/llm_study.py`) with a **real KedgeSpec `0.8.0a3`-backed** multi-backend runner ([run_e5_llm_pilot.py](run_e5_llm_pilot.py)), strict output JSON schema ([e5_result_schema.json](e5_result_schema.json)), and table generator (`eval/process_results.py --e5-inputs ...`).

- **Supported backends:** `ollama` (local Ollama server), `openai-compat` (local LM Studio / vLLM / `llama-server` or explicitly `--authorize-external` HTTPS APIs), `mlx` (Apple Silicon `mlx-lm`), and `dry-run` (non-LLM fixture & schema verification).
- **Full execution instructions and exact output JSON schema:** See [E5_LLM_EXECUTION_GUIDE.md](E5_LLM_EXECUTION_GUIDE.md).

## Legacy Synthetic Adapter Check (`eval/llm_study.py`)

```sh
python eval/llm_study.py --output build/llm-harness.json
```

The deterministic substitute validates all 24 matched cases. Its run status remains `NOT_EXECUTED`. The runner's current scenarios use a synthetic gateway and are suitable for protocol integration checks. A study making claims about real KedgeSpec provider behavior needs a provider-backed adapter and preregistered scoring before collection.

A decision adapter accepts a JSON POST with the exact model identity, inference configuration, requested seed, scenario context, and allowed decision kinds. It returns one JSON object with `kind`, optional `action`, and optional aggregate `tokens`. The runner records these observable fields plus the gateway result. It does not request reasoning text. Use `--endpoint http://127.0.0.1:PORT/decide --model ID` for a local adapter. An external HTTPS endpoint requires `--authorize-external`. Pass the name of an environment variable with `--token-env` when the authorized adapter requires authentication. The adapter controls model invocation and records whether the declared seed is honored.
