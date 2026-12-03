# C · Invoke a governed agent

**For agent developers.** Use the native SDK and LangGraph fixture with
independent Cedar authorization and a protected local SQLite target.

Start from the extracted examples bundle after the [core installation](README.md#install).
Set `KEDGESPEC_WHEEL` to the absolute path of the downloaded wheel.
The framework extras use pinned versions. The SDK fixture uses a
deterministic local model substitute and disables tracing.

```sh
python -m pip install "$KEDGESPEC_WHEEL[agents,langgraph]"
kedgespec doctor --integration agents --integration langgraph
run=$(mktemp -d)
python examples/interoperable-agent-governance/demo.py --out "$run" > "$run/results.json"
python - "$run" <<'PY'
import json, sys
from pathlib import Path
run = Path(sys.argv[1])
results = json.loads((run / "results.json").read_text())
for framework, result in results["frameworks"].items():
    print(framework, result["denied"]["code"], result["preference"],
          result["less_preferred"]["status"], result["restart_count"])
records = json.loads((run / "openai-agents-reasoning.json").read_text())
for event in ("MANDATORY_AUTHORIZATION_EVALUATED", "ADMISSION_PERMITTED", "EFFECT_COMMITTED"):
    record = next(item for item in records if item.get("event") == event)
    (run / f"{event}.json").write_text(json.dumps(record))
PY
kedgespec explain "$run/MANDATORY_AUTHORIZATION_EVALUATED.json"
kedgespec explain "$run/ADMISSION_PERMITTED.json"
kedgespec explain "$run/EFFECT_COMMITTED.json"
kedgespec obligations --workspace "$run/sdk" list --status pending
```

For each framework, expect
`RESERVATION_INELIGIBLE RIGHT_PREFERRED COMMITTED 1`. The protected
console was denied. The alternate was less preferred and still admissible.
The provider committed one isolated restart. The explanation prints the
recorded native authorization, admission and commit. The obligation
inspector shows a `PENDING` duty owned by `incident`, with outcome
`health_verified`.

If a framework is unavailable, run the two selected doctor checks and
reinstall the indicated extras. Use a fresh output directory for repeated
runs. If a candidate fails with `CAPACITY_EXHAUSTED` or
`EVIDENCE_MISSING`, read the structured feedback and the requirements.
A revised candidate still goes through independent evaluation.

This fixture affects disposable SQLite records on one host. Runtime
authority comes from the enrolled provider and target boundary.
Framework projections guide selection and feedback. SDK workflow approval
governs tool dispatch. Exact-action authorization requires an enrolled
execution witness. No cloud resources, paid
inference or production credentials are required.

The [custom provider path](../../../examples/extensible-governed-execution/README.md) covers exact-operation approval and registration. The [operational quickstart](../../../examples/operational-governance/README.md) covers scoped recovery and capacity draining.

Run the [composed restart quickstart](../../../examples/compositional-governance/README.md)
to observe approval refusal, approved capacity contention, a lost
acknowledgment and independent target state in one local profile.
