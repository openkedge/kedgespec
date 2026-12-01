# Planned Controlled LLM-in-the-Loop Replanning Protocol (Revision 4, Section 20)

**Execution Status:** *Not executed in Revision 4 (scoped future experiment).* No authorized free local model endpoint (e.g., Ollama) is installed in this environment, and no unapproved paid model API calls were incurred. No LLM numbers are fabricated or reported in the manuscript.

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
