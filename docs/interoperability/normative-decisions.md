# ACaC normative decision exchange, version 1

This proposed exchange specification profiles the modalities in ACaC
`acac-spec/0.8-draft`. The JSON Schema for
[`acac-decisions/1`](../../schemas/normative-decisions-v0.1.schema.json)
defines requests, replies, and exchange records. Its `$defs/request` and
`$defs/response` are the transport payloads. The existing
[`acac-interchange/1`](../../schemas/interchange-v0.1.schema.json) envelope
carries individually attributed records, including the governance identity,
operation, capability or qualification document, reservation reference, and
normative judgment. Typed requirements and evidence references retain their
existing envelope kinds.

## Negotiation and correlation

The client sends a `discover` request with an ID and its supported protocol
versions in `offers`. A successful response selects the envelope protocol
and returns capabilities and the provider's current context. An unsupported
protocol returns `UNSUPPORTED` and the supported versions. Use a unique ID
within each outstanding request stream. The consumer checks the selected
protocol, the echoed ID and method, the binding, the requested modality, and
the content identifier before interpreting a successful response. For the
reference process, send one UTF-8 JSON object per line and read one reply
per line.

A context names the governance unit, source revision, composite mandatory
identity, provider profile, authority epoch and evidence context digest.
Advisory profiles without an authority epoch use JSON null. An operation
identifies its action descriptor and version, principal, workload, resource
incarnation, scope, and typed parameters, alongside its native binding.
Each alternative has its own operation binding. Comparison preserves the
ordering of the alternatives. Changes to any binding field require a fresh
request. The reference approach uses the ordered snapshot array as the
evidence context.

An identity is a pair of a digest domain and a value. The reference advisory
operation domain uses sorted-key, ASCII-escaped compact JSON and SHA-256
over the operation without its binding. Its declaration domain hashes the
NIR excluding source revision and tenets. It represents a conservative,
declaration-level identity. Different digests can arise from representational
changes. Execution profiles preserve their action-specific identities,
provider settings, and native artifact digests in their own domains.
Compatibility is `SAME_MANDATORY_IDENTITY` for matching identity in the
same unit under the provider's domain and `UNKNOWN` otherwise. A match
still leaves authority epoch, evidence, scope, and provider coverage to be
verified. Providers must publish the canonicalization for any digest domain
they implement.

## Modalities, consumers, and failure behavior

| Method or record | Observable meaning | Consumers |
| --- | --- | --- |
| `feasibility` | Feasible, infeasible, undetermined, or invalid at a supplied snapshot | Planner, explanation |
| `preference` | Left or right preferred, with the opposite side less preferred, or incomparable, conflict, or uncertainty | Planner, explanation |
| `requirements` | Outstanding typed requirements, no declared requirements, or uncertainty | Planner, evidence and execution coordinator |
| `authorize` | Authorized at decision time, prohibited, or undetermined | Enrolled authorization consumers |
| `effect_admission` | Admitted, rejected, revalidation required, or undetermined | Target-side admission and audit |
| `effect_outcome` | Committed, aborted, or unknown | Reconciliation, audit, obligation monitor |
| `obligation_state` | Pending, satisfied, violated, fulfilled late, or unknown | Monitor and audit |
| `explain` | Previously issued judgment under the same bound context | Disclosed explanation |
| `revalidate` | Revalidation required with a link to the prior judgment | Planner and enrolled verification service |
| `compatibility` | Same mandatory identity or unknown | Negotiation, planning |

A judgment retains its issuer, declared assurance, temporal applicability,
source rule references, evidence references, outstanding requirements, and
provenance identifiers. Its ID is the content digest of the judgment with
the ID field omitted in the reference exchange. An outstanding requirement
keeps its own kind and rule identity even when a feasibility query suggests
the operation is feasible. Interpret differences only after aligning the
modality, operation, context, evidence, time, issuer, and authority.
`CONTEXT_CHANGED` requires fresh discovery and evaluation. An unsupported
feature returns `UNSUPPORTED`. Invalid fields or mismatched input bindings
return `INVALID_REQUEST`. A missing judgment within the requested binding
returns `NOT_FOUND`. An unknown outcome requires reconciliation with the
original operation. Treat transport failures as unknown.

## Trust, disclosure, and admission

Schema acceptance establishes structure. An attributed issuer name or a
content digest establishes neither provenance nor a right to act. Enrolled
consumers authenticate issuers with their deployed trust mechanisms, check
authorized types and scopes, verify referenced evidence independently,
check freshness and current epoch, apply a disclosure policy, and enforce
profile-specific replay rules. Single-use admission must be checked and
consumed atomically with the relevant protected transition. A historical
receipt is reconciliation evidence. A reservation reference identifies a
coordinated hold that remains subject to its own state and accounting epoch.

The local reference process exposes an advisory profile and returns
`UNSUPPORTED` for authorization. `TrustPolicy` expresses the required
host callbacks without creating a signing or identity system. A production
provider must implement those callbacks with enrolled issuers and implement
consumption at its protection boundary. The exchange process holds no such
credentials and never issues receipts or satisfies execution requirements.
Serve only already-disclosable inputs and results. Capability advertisements
describe implementation claims. Qualification depends on evidence tied to
the particular operation and boundary.
