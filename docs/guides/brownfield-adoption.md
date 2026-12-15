# Brownfield adoption

| Profile | Start here | Output and boundary |
|---|---|---|
| **Observe** | Import existing policy and a structured tool catalog. Run a read-only assessment. | Attributed observations, reproducible witnesses where the fragment permits them, and unresolved mappings. Runs without a workspace or KedgeFlow. |
| **Compile** | Maintain an approved declaration and generate reviewable projections for the harness and the native authorization provider. | The manifest names projections and uncovered semantics. Cedar and the independent OPA snapshot profile work without KedgeFlow. |
| **Assure** | Enroll qualified execution, evidence, coordination and reasoning providers for the boundary you need. | Effect receipts, obligation evidence and scoped reuse depend on the selected provider, operation, trust and topology. Inspect the applicable qualification. |

## Observe an existing deployment

From this checkout, use Python 3.11 or newer. Install with `python -m pip install .` inside a virtual environment. The included assessment runs locally without cloud resources or model credentials.

```sh
review=$(mktemp -d)
sample=examples/brownfield-adoption
existing=examples/governance-lifecycle

kedgespec import cedar "$existing/existing.cedar" --bindings "$existing/bindings.yaml" > "$review/policy.json"
kedgespec import harness "$sample/existing-tools.yaml" > "$review/tools.json"
kedgespec analyze "$review/policy.json" "$review/tools.json" --inventory "$sample/inventory.json" --format text
```

The example shows an exposed tool the gateway denies and a conditionally allowed capability missing from the tool catalog. Each supported witness carries the action, values of the mapped facts, and the gateway decision and source rules. A reviewed mirroring requirement can make the mismatch a proven finite-domain inconsistency. Without it, the report shows a potential discrepancy. Intentional narrowing and unknown visibility have distinct outcomes. The optional inventory contributes reported deployment revisions and decision provenance. It does not independently authenticate the deployment. [Import and assessment contract](../../spec/brownfield.md)

For the bounded Rego input, import `$sample/policy.rego` using `kedgespec import rego` and the same bindings. Use `kedgespec analyze --opa-binary /path/to/opa` with pinned OPA 1.23.0 to assess it. Unresolved Rego and unavailable OPA produce an incomplete assessment.

## Reconcile, compile and apply in a new workspace

Review the findings against the existing source and owner-approved intent. The import is an unapproved candidate. Edit the reconciliation as a separate declaration. In this fixture `intended.yaml` is the reviewed example to inspect and adopt.

```sh
kedgespec init --workspace "$review/work" --unit brownfield
kedgespec analyze "$review/policy.json" "$review/tools.json" \
  --intended "$sample/intended.yaml" --providers "$review/work/providers.yaml" \
  > "$review/migration-review.json"

cp "$sample/intended.yaml" "$review/work/governance.yaml"
kedgespec validate "$review/work/governance.yaml"
kedgespec compile "$review/work/governance.yaml" --providers "$review/work/providers.yaml" --out "$review/compiled"

kedgespec plan --workspace "$review/work" --finite --out "$review/plan.json"
```

The migration review compares the resolved import and intended declaration. Inspect authority expansion and contraction witnesses, mandatory and preference changes, added execution requirements, and unsupported coverage. Contractions can be intentional. A finite witness establishes the reported case. Missing mappings or semantic comparisons outside the bounded fragment remain unresolved. The workspace plan has its own deployment baseline, which is initially empty.

Read the saved plan. If you approve that exact plan for this disposable workspace, set `APPROVED_PLAN_ID` to its full `id`, then run the remaining commands.

```sh
kedgespec approve "$review/plan.json" --workspace "$review/work" --plan-id "$APPROVED_PLAN_ID"
kedgespec apply "$review/plan.json" --workspace "$review/work"
kedgespec drift --workspace "$review/work"
kedgespec authorize "$sample/restart.json" --workspace "$review/work" > "$review/decision.json"
kedgespec explain "$review/decision.json"
```

The approval is bound to the exact plan. Applying it changes the new local workspace. Keep real deployed providers in service until their separately approved installation and observation complete. This workflow demonstrates the import-to-adoption process through local snapshot authorization. The [governed execution demo](../../examples/governed-execution/README.md) exercises an actual protected local mutation.

## Adopt an existing reservation gateway

Use the [gateway workspace](gateway-lifecycle.md) when a KedgeFlow operator
has already installed the policy and enrolled the PostgreSQL writer. Use
imports for that reservation's principal, resource, action and scope. The
restart example above describes a different resource and cannot be used
for this step.

Generate the assessment against the intended declaration and inventory for
this workspace. Inspect the full report, including unresolved rules, native
witnesses and changes in tool visibility. The assessment describes static
coverage. The live binding separately checks the execution configuration,
the signed installation, its acknowledgement and the writer publication.

```bash
kedgespec analyze "$POLICY_IMPORT" "$CATALOG_IMPORT" \
  --intended "$WORK/governance.yaml" --providers "$WORK/providers.yaml" \
  > "$review/assessment.json"
target=(--workspace "$WORK" --control "$SOCKET" --observer "$OBSERVER" --journal "$JOURNAL")
records=(--signed "$SIGNED" --assessment "$review/assessment.json")
kedgespec binding plan "${target[@]}" "${records[@]}" --adopt-only --out "$review/adopt.json"
kedgespec show "$review/adopt.json"
# After reviewing ADOPT and the exact plan ID
kedgespec binding apply "$review/adopt.json" "${target[@]}" "${records[@]}" \
  --operator "$USER" --plan-id "$APPROVED_PLAN_ID"
kedgespec binding plan "${target[@]}" --adopt-only --detailed-exitcode
```

This example uses the SQLite journal. Use team proofs and the shared backend
for a [team workspace](team-operation.md). The approved plan records the
assessment digest, finding count and unresolved migration rule IDs. Keep
the reviewed report to check those findings. An undetermined comparison,
different declaration, provider inventory or unmapped target is refused.
The report cannot establish native authority. Missing or different
installations require investigation. Adoption never creates or replaces
a gateway. A successful adoption records the binding and the next plan
reports `NO_CHANGES`.

## Inspect reasons and scope

- Use `kedgespec explain REPORT` to inspect the named decision, matched rules and supporting records in a saved report.
- Use `kedgespec reasoning --ledger FILE requirements --operation ID` for outstanding requirements and `dependents --rule ID` for recorded dependents of a rule or support key. Supply the relevant tenant and trust view for shared records.
- Use `kedgespec reasoning what-if SPEC CASE` to test a supplied alternative. Its output describes that hypothetical evaluation.
- Use `reasoning revalidate --decision ID --context FILE` for a pending judgment and `reasoning --ledger FILE compare LEFT RIGHT` for recorded comparisons. An observation or judgment may be reused only under the applicable scope, dependencies and trust. Add `--format text` before the reasoning subcommand for a readable rendering. [Shared reasoning](../../spec/shared-reasoning.md), [Developer preview](developer-preview.md)

For editor completion, point the YAML language server at [the authoring schema](../../schemas/authoring-v0.8.schema.json), as in the sample declaration. Use `kedgespec validate` for expression typing, local module imports and semantics. Keep existing rule IDs stable when changing their definitions. Module inputs are typed whole-scalar values, and aliases qualify imported identifiers. [Language reference](../../spec/language-reference.md), [Module composition](../../spec/module-composition.md)
