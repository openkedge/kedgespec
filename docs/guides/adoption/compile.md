# B · Compile and review one declaration

**For platform engineers.** Use a single concise YAML declaration for the
agent harness and Cedar authorization. The [example](../../../examples/developer-adoption/governance.yaml)
declares a `MAY` mandate, a `MUST_NOT` prohibition, a `SHOULD` tenet,
and a recovery obligation. The typed health evidence, budget and recovery
rules match the isolated local execution profile.

Use the [core installation](README.md#install) and run from the checkout root.

```sh
review=$(mktemp -d)
source=examples/developer-adoption/governance.yaml
providers=examples/cross-plane-sre/providers.yaml
execution=examples/governed-execution/provider.yaml
kedgespec validate "$source"
kedgespec normalize "$source" > "$review/normalized.json"
kedgespec compile "$source" --providers "$providers" --execution "$execution" --unit restart-adoption --out "$review/compiled" > "$review/compile.json"
python - "$review/compile.json" <<'PY'
import json, sys
with open(sys.argv[1]) as f:
    compile_report = json.load(f)
print(compile_report["deployment_status"])
print([row["name"] for row in compile_report["artifacts"]])
PY
```

Expect `READY_FOR_EFFECT_ADMISSION` with generated
`harness.bundle.json`, `cedar.policies.cedar`, and
`execution.contract.json`. The status describes static profile fit.
Deployment and admission remain separate stages. The
`source.map.json` file connects rule IDs to source lines and artifacts.

Modify the copy so the existing prohibition also covers `instance-b`.
Changing the revision labels the new declaration.

```sh
python - "$source" "$review/next.yaml" <<'PY'
from pathlib import Path
import sys
source = Path(sys.argv[1]).read_text()
updated = source.replace("revision: restart-1", "revision: restart-2")
updated = updated.replace("resources: instance-console", "resources: [instance-console, instance-b]")
Path(sys.argv[2]).write_text(updated)
PY
kedgespec plan "$source" "$review/next.yaml" --providers "$providers" --execution "$execution" --unit restart-adoption --finite --review --out "$review/plan.json" > "$review/plan-output.json"
python - "$review/plan.json" <<'PY'
import json, sys
with open(sys.argv[1]) as f:
    plan = json.load(f)
review = plan["review"]
print(review["authority"]["contraction"], review["authority"]["expansion"])
print([item["rule"] for item in review["rules"]])
print(review["may_require_revalidation"])
PY
```

Expect `WITNESSED UNKNOWN`, the rule `protect-console`, and revalidation
candidates including `snapshot_authorization` and `effect_admission`.
`authority.witnesses[*].case` contains the input used for the before
and after judgments. The witness proves a contraction at that snapshot.
Absent a structural identity or supported witness, the corresponding
direction remains unknown. The report also identifies preference-only
changes, typed execution requirements and the affected provider files.

If compile returns code 3, review `unsupported` in the manifest and its
source-located diagnostics. Add compatible providers to cover the
requirements or keep the result for offline review. If the authoring
command reports an unknown fact or duplicate ID, use the indicated
source location and validate again.

For an enrolled workspace, use
`kedgespec plan --workspace WORKSPACE --review --finite` to compare with
its last verified declaration, and `kedgespec drift --workspace WORKSPACE`
to inspect what it observes. Use the [CI example](../../../examples/developer-adoption/README.md)
to gate changes in a repository. Approval and apply belong to the
reviewed deployment process.

To review exact approval and shared capacity together, follow the
[composed compiler example](../../../examples/compositional-governance/README.md).
Read `execution.composition` alongside `deployment_status` and
`unsupported` in the output. The report distinguishes individual
requirements, a common boundary and static qualification.
