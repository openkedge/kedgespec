# Cedar or OPA design-partner evaluation

**Intended integration.** Assess an existing policy against a saved tool
catalog, then compile and compare a covered snapshot policy.

**Access and setup.** Request read-only exported artifacts and explicit
principal, action, resource and fact bindings. Run the core
[Observe quickstart](../../guides/adoption/observe.md). For Rego, install
OPA 1.23.0 and check it with
`kedgespec doctor --opa-binary /absolute/path/to/opa`. Follow the
[Rego branch of the brownfield guide](../../guides/brownfield-adoption.md).

**Semantics.** Native Cedar and restricted Boolean OPA projections
have documented coverage. A gateway response establishes a snapshot
decision within its context. Unsupported or dynamic artifacts remain
unresolved. Neither snapshot-only engine establishes protected effect
admission by itself.

**Tasks and evidence.** Import the existing policy and catalog. Report one
reproducible discrepancy or an explicitly unresolved mapping. Upload only
redacted artifacts with policy and mapping digests, intended visibility
scope, native engine version and a replayable witness. Compile the
reviewed declaration in a separate local workspace to inspect gaps.

**Boundaries and exit.** Keep the deployed policy unchanged during
assessment. Exit when the mapped cases, scope assumptions, unsupported
fragments and native outputs are reproducible, or record a specific blocker.
