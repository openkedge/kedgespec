# Architecture and lifecycle

KedgeSpec keeps a single versioned definition of agent governance. The v0.1 path is YAML or JSON authoring → structural validation → semantic type checking → typed NIR and canonical artifact → reference judgments. The evaluator reads a candidate and a supplied snapshot, a pair of candidates, a committed trace, or a combination. Its pure evaluation path needs no network, wall clock, runtime plugin, or agent.

The intended compilation path reads the same NIR and a deployment's provider manifests. Compile-time checks will establish whether every mandatory semantic requirement can be realized under the configured providers' assumptions and limitations. A plan will describe which components enforce which rules and at which effect boundaries. Apply and drift will compare the realized deployment with that plan. This milestone includes manifests and a syntactic coverage check. The compiler and deployment lifecycle are specified as future interfaces.

| Command | Status | Purpose |
| --- | --- | --- |
| `kedgespec init` | Planned | Create an authoring project. |
| `kedgespec validate` | Implemented | Validate the authoring structure and semantic types. |
| `kedgespec normalize` | Implemented | Emit the canonical NIR and artifact digest. |
| `kedgespec evaluate` | Implemented | Derive snapshot, pairwise, and trace judgments. |
| `kedgespec import` | Planned | Translate external artifacts with explicit coverage gaps. |
| `kedgespec compile` | Planned | Validate provider adequacy and lower supported semantics. |
| `kedgespec plan` | Planned | Report enforcement placement and deployment changes. |
| `kedgespec apply` | Planned | Apply a reviewed deployment plan. |
| `kedgespec drift` | Planned | Compare deployed controls with a versioned plan. |
| `kedgespec explain` | Implemented | Render source references and derivation grounds from a judgment or report. |

## Authoring and artifact identity

The [NIR schema](../schemas/nir-v0.1.schema.json) specifies every allowed field and variant. Use `version: "0.1"`, a governance `revision`, a fact name-to-type map, and arrays for all four rule families. A selector lists at least one value in each dimension. A sole `"*"` matches all values in its dimension. `when` defaults to true and `requirements` and `exceptions` default to empty when omitted. Selectors use exact matching. String values are case-sensitive.

The YAML reader uses PyYAML safe loading with string keys, explicit Boolean spellings (`true` and `false` in lower, upper, or title case), and timestamps read as strings. Quote string-like numbers and nulls. Acyclic aliases are expanded as data. YAML merge keys, custom executable tags, duplicate keys, recursive aliases, non-finite numbers, and non-JSON values are outside this profile.

`normalize` emits one JSON object with `artifact` and `digest`. Its artifact is the validated authoring tree decoded into JSON types. Canonical JSON sorts keys by Unicode code point, escapes non-ASCII as JSON, uses compact separators and Python's finite numeric rendering, and preserves array order and explicit fields. The digest is `sha256:` followed by the lowercase SHA-256 of the artifact's canonical UTF-8 bytes, without the CLI newline or outer object. Comments, indentation, authoring key order, and YAML aliases do not survive normalization. Different revisions, explicit defaults, and reordered arrays can produce different digests. Digest equality establishes artifact identity. Semantic equivalence is a separate question.

The [case schema](../schemas/case-v0.1.schema.json) defines evaluation inputs. A primary action needs a snapshot. An alternative can reuse that snapshot by omitting its own or supply a snapshot with a distinct ID. Each snapshot describes its proposal's evaluation context, including any candidate-specific parameters or resource projections. A trace supplies a UTC cutoff, a completed flag, committed events, and fulfillment records. Use UTC timestamps ending in `Z` with up to microsecond precision. A trace whose computed deadline falls outside the representable date range yields invalid evidence. Reports contain a `judgments` array. The CLI exits 0 for any successfully derived verdict, including adverse and uncertain ones, and exits 2 for invalid command or document input.
