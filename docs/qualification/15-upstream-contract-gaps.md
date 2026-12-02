# Scoped upstream execution contracts

KedgeFlow main was inspected at
[`abfe6a403f6bad56c49637b71c64d4ef64d6b69c`](https://github.com/openkedge/kedgeflow/commit/abfe6a403f6bad56c49637b71c64d4ef64d6b69c).
The pinned PostgreSQL reservation leaf has the
[reviewed baseline's disposable qualification](https://github.com/openkedge/kedgespec/actions/runs/46842767991).
These proposals describe additional capabilities for that external boundary.

M17 rechecked upstream main and the pinned checkout at the same commit.
The SQL migration still binds reservation mutation and the original attempt
outcome in one PostgreSQL transaction. The bounded upstream receipt
snapshot retry queries the original reservation. The release baseline's
[disposable qualification](https://github.com/openkedge/kedgespec/actions/runs/46941065071)
covers that leaf. The matrix below also applies to the gap between the
M17 local composition and the external profile.

| Required contract | Current gap | KedgeSpec and provider responsibilities | Failure scenario and artifact |
| --- | --- | --- | --- |
| Acknowledged target-side revocation | Current pre-dispatch authority lacks a durable target acknowledgment ordered against every admitted effect | KedgeSpec binds authority epoch, publication and target identity. Provider supplies an authenticated, idempotent epoch install and acknowledgment that the target orders against protected commit. | Restart the control and target before and after acknowledgment, redeliver an older epoch and race the original dispatch. Preserve target state, signed acknowledgment and native attempt results. |
| Shared authoritative single-use consumption | The native attempt/grant path lacks a shared all-or-none owner for arbitrary bound witnesses | KedgeSpec projects the exact witness requirements and group identity. Provider atomically consumes all claims or supplies an explicit split-store fail-closed protocol with original-operation inspection and fencing. | Race concurrent consumers and lose a reply at the store boundary. Preserve claim history, attempt state and the direct effect count. |
| Effect-to-obligation continuity | Original-attempt SQL receipts lack qualified durable delivery to an independent obligation monitor | KedgeSpec maps receipt rule references and commit-anchored deadlines. Provider exposes a durable outbox or equivalent receipt cursor with stable event IDs, redelivery and authenticated outcome lookup. | Crash between commit and delivery, delay the event past its deadline, then deliver duplicates. Retain the effect row, outbox and deduplicated duty facts. |
| Aggregate coordination across protected resources | The scoped SQL leaf has no shared budget, draining or terminal release semantics across target resources | KedgeSpec binds budget, unit, scope, epoch and quantity. Provider serializes admissions and capacity updates, preserves unresolved debt, and credits only verified original-operation recovery or terminal non-commit. | Race concurrent workloads with contraction and lose outcome replies. Preserve primary accounting, independently observed state and terminal receipts. |

All-writer mediation requires an inventory of operator, migration, recovery,
replication and privileged storage paths. Cross-host clock qualification
requires measured skew, explicit freshness policy and an agreed fail-closed
response when an enrolled clock becomes unknown. The local M15 reference
deployment shares a host and provides no evidence for those upstream
premises. External deployment still needs authorized hosts, provider
instances, test roles, trust roots, recovery owners and failure-campaign
approval. See the [remote plan](../milestones/10-distributed-operational-qualification.md).
The external status remains `BLOCKED_REMOTE_ENVIRONMENT`.
