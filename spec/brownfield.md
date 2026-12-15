# Brownfield import and consistency v0.3

`import cedar` accepts a Cedar file or a flat directory of `.cedar` files and explicit entity and fact bindings. The pinned native Cedar parser produces a typed policy syntax tree. The supported fragment is static permit and forbid, exact equality selectors for principal, action and resource, and Boolean `when` and `unless` predicates over literals and mapped Boolean context attributes. Boolean conjunction, disjunction, negation, equality, and inequality are supported in those predicates. Each external action maps to one action type and scope. Mappings must be one-to-one inside each dimension. Entity hierarchy, wildcard Cedar selectors, templates, sets and general expressions are unresolved. Any unresolved input withholds the complete candidate. The report retains each source's bytes and digest, native policy ID, source annotation, and candidate rule mapping.

`import harness` records tool visibility and explicit principal, action, resource and scope filters. It preserves source provenance. Visibility entries express an interface surface. The import creates no execution mandates or approval. Imports are candidates for review. The original gateway remains authoritative until an approved deployment changes it.

`analyze` enumerates at most 4096 assignments over the explicitly mapped principals, actions, resources and Boolean facts. Each concrete witness carries actions, bindings, fact values, the harness visibility result, and gateway results and determining source rules. It evaluates the original Cedar policies natively and compares the supported representation through the reference evaluator. Unsupported syntax, missing mappings, native evaluation errors and exceeded or empty domains are explicit. The finite comparison supplies no conclusions about omitted domains.

An exposed tool with a gateway denial produces an authority-drift witness. An allowed action missing from the visible harness surface produces a discretion-loss witness. The structured expectation controls the finding's assurance. A declared mirroring requirement makes a mismatch a proven inconsistency for that witness. Unspecified expectations leave a potential mismatch or autonomy loss. A deliberately narrower harness surface records an intentional narrowing for the exclusion. Visibility can differ from gateway authority by design.

## Restricted Rego import and M11 assessment

`import rego` reads one source file. Its header declares package `acac_brownfield`, default-false decisions for `allow`, `permitted` and `forbidden`, and the exact decision rule `allow if { permitted; not forbidden }`. Subsequent `permitted if {` or `forbidden if {` blocks each have an explicit `# rule: ID` and four equalities over `input.action.principal`, `type`, `resource` and `scope`. Optional conjuncts compare mapped `input.facts` entries to literal Booleans. See the [complete fixture](../examples/brownfield-adoption/policy.rego). A single unsupported block, dependency, scope, duplicate ID or predicate withholds the candidate. Byte digests and source line locations identify the reviewed input. [Rego language reference](https://www.openpolicyagent.org/docs/policy-language)

The Rego comparison is restricted to the declared mapped domain with complete typed Boolean input. `analyze --opa-binary` evaluates the original supported file with pinned OPA 1.23.0 and compares each decision to its imported interpretation. Rego files outside this fragment, missing engines, native errors and disagreements stay unresolved. Cedar retains its native comparison path. Neither comparison proves equivalence for omitted cases or qualifies actual deployment.

Structured tools can report framework revision, source of approval, and `null` when visibility depends on runtime conditions. The comparison does not assume such a tool was visible or hidden. Tool approval metadata stays attributed to the harness. It does not automatically add an execution approval requirement or a mandate.

The optional inventory records reported revisions, decision-to-artifact citations and operator-supplied links between intended and observed rules. A modality comparison over a supplied link checks those rule representations. It conveys no provenance for the link itself. A decision is attributable in this report only when its cited rule IDs match the supplied imported artifact digest. Exact duplicate rules and opposite modalities with equal selectors are review diagnostics. Their presence alone establishes no reachable contradiction.

Use `--format text` for operator review or the default JSON for processing. Supply `--intended` and `--providers` to include a migration comparison with bounded authority witnesses, preference and policy changes, new approvals and evidence requirements, and unresolved coverage. The assessment and migration preview write no provider state. [Adoption workflow](../docs/guides/brownfield-adoption.md)

## Gateway adoption

A migration assessment identifies its provider configuration by digest.
An adoption-only binding plan can reference the digest of the entire JSON
report. The mapped finite domain must cover the workspace principal,
resource, action and scope, and the intended governance and providers must
match. The report remains advisory. The operator reviews static coverage gaps
separately from the execution profile verified by the binding. Apply requires
the original report when the plan references it and rechecks native adoption.
The only permitted state change is recording ownership of an existing,
matching installation in the deployment journal. An absent installation
cannot turn into a create through this path.
