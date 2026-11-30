# Expression semantics v0.1

Expressions are closed trees. Every node has an `op`. `literal` has a `type` and `value`. `fact` has a declared `name`. `action` refers to the proposal's `type`, `principal`, or `scope` via `field`. `resource` refers to its resource `id` via `field`. `not` takes `arg`. `and`, `or`, `eq`, `ne`, `lt`, `le`, `gt`, `ge`, and `in` take `args`. Boolean conjunction and disjunction require at least two operands. Binary operators take exactly two.

Scalar types are `boolean`, `number`, `string`, `action_type`, and `resource_id`. References retain their nominal types. Set types append `_set` to a scalar type. Sets are authored as arrays without duplicate members. Equality requires identical types and compares sets by membership. Ordering is numeric only. Membership takes a scalar and a set of the same element type. Strings and identifiers compare exactly. Integers and finite floating-point values are numbers. Booleans are a distinct type. YAML non-finite numbers, recursive structures, and non-JSON values are invalid artifacts.

Rules use Boolean expressions. Unknown operators, missing declarations, invalid operand types, and malformed values fail validation, including in branches that would be masked at runtime. Arbitrary code, external lookups, trace quantification, and user-defined functions have no representation.

A missing fact is unknown. In strong Kleene logic `false ∧ unknown` is false and `true ∨ unknown` is true. Negation preserves unknown and comparisons with an unknown operand are unknown. Proposal references are supplied by the input contract. Observations carry distinct evidence IDs. Several agreeing observations for a fact are allowed. Undeclared facts, invalid observation types, duplicate evidence IDs, and disagreeing observations invalidate the evaluation snapshot. Invalid evidence is reported separately from absent evidence. A valid expression over valid evidence has no domain errors in this profile. Unexpected evaluator errors abort the invocation and produce no formal verdict.

## Bounded integer extension in v0.2

The v0.2 NIR adds `integer` and `integer_set`. An integer is a signed 64-bit JSON integer. Booleans and floating-point representations, including integral floats, fail this type. Numeric comparisons take operands of the same numeric type. There is no implicit coercion between `number` and `integer`. The Cedar lowering uses this bounded domain. Legacy `number` semantics remain unchanged in the reference evaluator.
