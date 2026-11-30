# Shared normative reasoning v0.7

The ledger stores immutable judgment envelopes and indexes subjects, native record identities and typed dependencies in SQLite. Epistemic, discretionary, mandatory, execution and lifecycle claims share an envelope while preserving distinct conclusions. An agent reports rationale. The reference evaluator derives snapshot conclusions. A provider issues authority or reports a bounded effect. The native lineage verifier can establish the reported historical chain under its public trust assumptions. Each provenance class carries its own assurance and temporal context.

The reference store is an index over provider-owned authoritative records. Projection verifies the content identities of existing local/native-shaped records. The external index accepts the result of an authorized native verifier, preserving the original native digests and recorded dependencies. The original signed envelope, historical trust and lineage report remain the proof. A named intake role is trusted only after the host authenticates and enrolls it. The reference uses authenticated in-process views from that host and assumes the process, database, origin journals and issuer registration directories are protected. A database administrator can alter storage, and receipt identities and append-only APIs do not prove completeness against that administrator. Exploratory records can arrive asynchronously.

## Support and reuse

Each support set is a conjunction over typed identities and pins. A complete conclusion is currently supported when at least one conjunction is satisfied. A missing dependency makes a conjunction unresolved. A known stale or contradicted member defeats that conjunction. Revalidation preserves an alternative that remains supported, distinguishes expired or withdrawn grounds, and keeps every historical record. A fresh assessment can link to the original record. Pending authority checks still occur at the actual effect boundary.

| Relationship | Meaning |
| --- | --- |
| SUPPORTED_BY | A necessary member of one declared support set |
| DERIVED_FROM | A causal derivation using the referenced judgment or native record |
| AUTHORIZED_BY, RESERVED_UNDER | Correlation to authorization or reservation at the guarded boundary |
| EVALUATED_UNDER, REQUIRES, BOUND_TO | Context, outstanding requirement or exact identity binding |
| COMMITTED_AS, TRIGGERS | Effect receipt or duty creation correlation |
| PREFERRED_OVER, DEFEATED_BY | Direction of discretionary comparison or defeat |
| SUPERSEDES, INVALIDATES, RECONCILES | Historical revision, current invalidation, or resolution of a prior claim |

The acyclic fragment covers causal derivation and support. Discretionary comparison cycles can remain an unresolved conflict. Revalidation is bounded to 64 nested relationships and to the supplied dependency and issuer scope. Typed consequences distinguish tenet reconsideration, authority revalidation, evidence refresh, target checks, reservation reacquisition, effect reconciliation and duty updates. An assertion with partial coverage remains undetermined. A retained qualified commit remains historical evidence after authority changes.

A reused factual observation requires a compatible resource/action/scope, supported evidence, trusted issuer and disclosure. Authorization also needs the exact scoped operation, principal, workload, parameters, authority context and governance. Returned reuse is explanatory support. The target always makes its own current admission decision. What-if calls use the same evaluator with explicitly hypothetical inputs. Optional occupancy estimates apply to provided bounded usage and literal reference quantities. They create no reservation or authoritative record.

A why-not query separates mandatory prohibition, missing delegation/evidence, an exhausted budget, outstanding approval, stale target or judgment, and lower preference. Missing consideration records yield `NOT_CONSIDERED`. Cross-plane comparison distinguishes modalities, governance, evidence, time, authority and assurance before reporting aligned verdict divergence. The modality checker refuses using a preference as authority, an authenticated origin as independently verified truth, a snapshot as admission, a foreign reservation as a local prerequisite, a grant as a commit, or a pending duty as fulfillment. Unknown behavioral divergence requires more evidence.

Records have scoped views. Restricted explanations preserve the verdict but hide source rule names, evidence references and grounds from unauthorized readers. Inaccessible records never appear in traces or dependent results. Standard projection carries attribution and identifiers while raw evidence and credentials stay with the source provider. Store explicit decision explanations and reviewed public summaries.

The optional OpenTelemetry exporter emits namespaced correlation fields using a caller-managed tracer. Export success has no bearing on authoritative persistence or truth. [OpenTelemetry Python instrumentation](https://opentelemetry.io/docs/languages/python/instrumentation/)

[Milestone report](../docs/milestones/07-shared-reasoning.md)
