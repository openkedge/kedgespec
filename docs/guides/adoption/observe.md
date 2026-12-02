# A · Observe existing governance

**For security and governance engineers.** Compare a saved tool catalog
with an independently evaluated Cedar policy. Use the
[core installation](README.md#install) and run from the checkout root.

```sh
review=$(mktemp -d)
sample=examples/brownfield-adoption
existing=examples/governance-lifecycle
kedgespec import cedar "$existing/existing.cedar" --bindings "$existing/bindings.yaml" > "$review/policy.json"
kedgespec import harness "$sample/existing-tools.yaml" > "$review/tools.json"
kedgespec analyze "$review/policy.json" "$review/tools.json" --inventory "$sample/inventory.json" > "$review/assessment.json"
kedgespec analyze "$review/policy.json" "$review/tools.json" --inventory "$sample/inventory.json" --format text
```

Look for `COMPARED_FINITE_DOMAIN` and an `AUTHORITY_DRIFT` row whose
gateway decision is `DENY` and whose saved catalog has the tool exposed.
The action, mapped facts, rule references and native policy IDs reproduce
the discrepancy. The fixture also contains a reported revision mismatch and
a decision with missing provenance. The JSON includes artifact identities,
scope assumptions, grouped finding indexes and next steps. The indexes
refer to the top-level `findings` array.

The fixture uses an unspecified exposure expectation, so the discrepancy
is potential drift. If the deployment owner declares that the catalog must
mirror its gateway for those mappings, `mirror_gateway` can establish a
finite inconsistency. Intentional narrowing and unresolved dynamic
visibility retain their own classifications. An exposed tool and a denied
gateway decision may coexist without a protected effect.

If a mapping is unresolved, inspect `assessment.scope_assumptions` and
the mapping findings. Bind concrete action, principal, resource and scope
names before retrying. Use `kedgespec doctor` for native Cedar issues.

For Rego, follow the [brownfield guide](../brownfield-adoption.md) and
provision OPA 1.23.0. This task reads saved fixture artifacts and writes
only local reports. It measures the mapped finite fragment. Revision and
provenance entries from the inventory remain attributable observations.
