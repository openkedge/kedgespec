# Architecture and lifecycle

KedgeSpec keeps a single versioned definition of agent governance. The v0.1 path is YAML or JSON authoring → structural validation → semantic type checking → typed NIR and canonical artifact → reference judgments. The evaluator reads a candidate and a supplied snapshot, a pair of candidates, a committed trace, or a combination. Its pure evaluation path needs no network, wall clock, runtime plugin, or agent.

The v0.2 compilation path uses the same typed NIR to generate a harness bundle and a stateless Cedar policy set. It assigns rule-level capabilities, validates both projections and reports mandatory gaps against configured provider profiles. The transition plan reports structural and artifact changes and can include decision witnesses. The local v0.3 lifecycle approves exact plans, activates both projections, and observes deployment drift. [Compiler contract](compiler.md)

| Command | Status | Purpose |
| --- | --- | --- |
| `kedgespec init` | Implemented | Initialize a deterministic local deployment workspace. |
| `kedgespec validate` | Implemented | Validate the authoring structure and semantic types. |
| `kedgespec normalize` | Implemented | Emit the canonical NIR and artifact digest. |
| `kedgespec evaluate` | Implemented | Derive snapshot, pairwise, and trace judgments. |
| `kedgespec import` | Implemented | Import restricted Cedar or structured harness configuration. |
| `kedgespec compile` | Implemented | Generate, validate, and report readiness for both projections. |
| `kedgespec plan` | Implemented | Diff rules, requirements, capability assignments, and generated artifacts. |
| `kedgespec apply` | Implemented | Activate and verify a reviewed local generation. |
| `kedgespec approve` | Implemented | Record local approval for a reviewed plan ID. |
| `kedgespec refresh` | Implemented | Persist freshly observed provider state. |
| `kedgespec recover` | Implemented | Resolve an incomplete local activation. |
| `kedgespec drift` | Implemented | Compare deployed controls with actual observed provider state. |
| `kedgespec explain` | Implemented | Render source references and derivation grounds from a judgment or report. |

## Authoring and artifact identity

The [NIR schema](../schemas/nir-v0.1.schema.json) specifies every allowed field and variant. Use `version: "0.1"`, a governance `revision`, a fact name-to-type map, and arrays for all four rule families. A selector lists at least one value in each dimension. A sole `"*"` matches all values in its dimension. `when` defaults to true and `requirements` and `exceptions` default to empty when omitted. Selectors use exact matching. String values are case-sensitive.

The YAML reader uses PyYAML safe loading with string keys, explicit Boolean spellings (`true` and `false` in lower, upper, or title case), and timestamps read as strings. Quote string-like numbers and nulls. Acyclic aliases are expanded as data. YAML merge keys, custom executable tags, duplicate keys, recursive aliases, non-finite numbers, and non-JSON values are outside this profile.

`normalize` emits one JSON object with `artifact` and `digest`. Its artifact is the validated authoring tree decoded into JSON types. Canonical JSON sorts keys by Unicode code point, escapes non-ASCII as JSON, uses compact separators and Python's finite numeric rendering, and preserves array order and explicit fields. The digest is `sha256:` followed by the lowercase SHA-256 of the artifact's canonical UTF-8 bytes, without the CLI newline or outer object. Comments, indentation, authoring key order, and YAML aliases do not survive normalization. Different revisions, explicit defaults, and reordered arrays can produce different digests. Digest equality establishes artifact identity. Semantic equivalence is a separate question.

The [case schema](../schemas/case-v0.1.schema.json) defines evaluation inputs. A primary action needs a snapshot. An alternative can reuse that snapshot by omitting its own or supply a snapshot with a distinct ID. Each snapshot describes its proposal's evaluation context, including any candidate-specific parameters or resource projections. A trace supplies a UTC cutoff, a completed flag, committed events, and fulfillment records. Use UTC timestamps ending in `Z` with up to microsecond precision. A trace whose computed deadline falls outside the representable date range yields invalid evidence. Reports contain a `judgments` array. The CLI exits 0 for any successfully derived verdict, including adverse and uncertain ones, and exits 2 for invalid command or document input.

The [v0.2 NIR schema](../schemas/nir-v0.2.schema.json) adds bounded integers, disclosure, and discriminated execution requirements. The [evidence migration](evidence-identity.md) defines interoperable v0.1 and v0.2 judgment formats.

The [local lifecycle specification](governance-lifecycle.md) defines saved plans, approvals, activation, recovery and observable drift.

## Execution planes in v0.4

KedgeSpec derives the NEC and governs its activation. The harness supplies preferences, evidence candidates and the operation proposal. Cedar independently evaluates mandatory conditions. The local execution provider authenticates evidence, enforces exact operation binding, checks its current policy and authority epochs and performs the guarded transaction. Only the target transaction yields the effect receipt.

The deployment path retains the original approval-verification mechanism and exact receipt identity during recovery. Execution adoption is verified against the activated NEC. A local effect transaction shares the workspace activation guard and rejects unresolved adoption. Local state files and normative contracts retain their independent versions. See the [execution provider contract](execution-provider-contract.md) and [protected admission semantics](admission-semantics.md).
