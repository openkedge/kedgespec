# Atomic composition for local restarts

Use the execution configuration value
`requirement_composition: local_atomic_approval` for the bounded NIR 0.6
`restart_instance@1` profile. The compiler checks that each mandate with
an exact approval also has its own covered freshness and positive
occupancy requirements, and a durable recovery duty whose trigger covers
its selector. Other admitted restart mandates in the workspace can use
their own evidence, capacity and duty requirements. An approval names a
concrete authority and a mandate with one concrete scope. Both the
compilation and deployed plan report the boundary and its qualification.

| Requirement | Authoritative issuer and operation binding | At the protected commit | Failure |
| --- | --- | --- | --- |
| Delegation and hard policy | Enrolled principal and workload, operation digest, mandatory enforcement digest and current workspace policy epoch. Native Cedar evaluates the selected target and scope with authenticated facts. | The cooperating governance lock and SQLite writer serialize changes to active policy and authority. A changed mandatory digest or epoch requires a new binding. Tenet-only revisions preserve the mandatory projection. | Refuse stale authority, absent native projection, an independent denial or unresolved applicability. |
| Fresh health | Enrolled health issuer authenticates the exact operation, fact, audience and target incarnation/version. | Match protected target health. Check issuer revocation, observation time, envelope expiration and applicable source age both at admission and before commit. Health evidence remains operation-scoped throughout its validity interval. | Refresh evidence or reconcile the original operation. Preserve any unresolved hold. |
| Exact single-use approval | An independently enrolled operator grants the request bound to the action version, parameters, audience, principal and workload, target, rule, requirement, scope, approver epoch and mandatory/authority context. | A grant is valid from its issue time until its exclusive expiry (up to 900 seconds), subject to revocation and enrollment rotation. Present the exact request and grant IDs. Consume every applicable grant within the effect transaction. | Refuse missing, substituted, revoked, expired or consumed grants. Roll back tentative consumption if the transaction fails. |
| Shared capacity | The local coordinator issues positive per-budget holds for the exact operation, actor, policy and authority epochs, scoped budget pin and target binding. | Verify the parent limit and delegated ceiling before holding capacity. Recheck exact live reservations and their TTL at commit, then transition them to committed occupancy with the receipt. | Refuse unavailable or stale holds. Preserve existing exposure during draining. Release only a proven unused hold, a terminally fenced non-commit, or verified recovery of a committed effect. |
| Target preconditions and effect | SQLite owns the resource identity, incarnation, current version and health. | The same writer checks the protected state and declared target predicates. A conditional mutation changes the exact row and advances its version. | Reject a changed or unavailable target. The surrounding transaction rolls back partial writes. |
| Receipt and obligation | The target records the original operation digest, actual mutation, admission record and evidence references. Each matching durable duty names that receipt and a commit-anchored deadline. | Persist receipt, duty and execution history with the mutation, grant consumption and accounting transition. | Resolve the original operation by identity following uncertain acknowledgment. External escalation delivery may be redelivered using a stable ID. |

## Acquisition and commitment

1. Bind the proposal using current governance and authenticated workload credentials. Read the target state and perform local semantic eligibility checks before requesting any applicable approvals.
2. Ask the scoped operator to review the exact operation and decide each request. The operator may deny a request or revoke an unused grant. The admission provider checks the current grant set before reserving capacity. A grant alone allocates no capacity.
3. Acquire the coordinated reservation. Refresh health evidence from the enrolled issuer after the reservation. Before possible dispatch the host adapter records `DISPATCH_PENDING` so that ordinary TTL cleanup preserves liability through interruption.
4. Under the governance lock and SQLite writer transaction validate the operation, target, authority, evidence, current native Cedar decision, approval set and reservations. Stage the protected change, verify current policy contents and time-sensitive requirements again, then consume the grants, finalize accounting, and write the receipt and all matching duties before SQLite commit. Time validity is measured against the provider's trusted clock at the final in-transaction check. Competing revocations, resource writes and approvals serialize through the same database or governance lock.
5. Acknowledge after commit. Read the outcome using the original operation and binding when a response is lost. A successful transaction retains all consumed grants and committed occupancy. A terminal fence and release for a non-commit are one transaction. Independently verified target recovery releases committed occupancy. Explanation publication and escalation delivery use the authoritative records and may fail independently of commitment.

Use `LocalRestart.request_operation_approvals(operation, binding, actor_credential)`
to collect applicable request IDs. On an operator-controlled host, use
`enroll_approver` and `decide_operation_approval(operation, request,
operator_credential, decision="GRANTED")` for enrollment and decisions.
Use `invoke_candidate` with an `approvals_for(operation, requests)` callback
that returns a mapping from exact request IDs to granted IDs. The operator
credential stays in the operator's trust boundary. An unanswered request
returns a structured refusal and leaves capacity available. When driving the
primitive calls directly, persist `mark_dispatch` before calling `execute`
and use `reconcile` after interrupted dispatch or response loss.

## Trust and portability

A trusted host provisions independent actor, approver, health and recovery
credentials, the authoritative clock and the governance workspace. Confine
every effect writer and administrative update to the trusted SQLite boundary.
Back up the database and governance state consistently. Treat operator
credentials, the journal and database as sensitive. Fixture credentials and
the synthetic clock are for disposable local use.

An external evidence or authorization owner would need authenticated,
operation-specific identity and freshness, plus arrangements for sequencing
revocation against admission. External approval and accounting owners would also
need durable consumption and liability records, original-operation outcome
lookup, fencing and a coordination/recovery protocol covering each crash
boundary. Effect-to-duty delivery would require a durable outbox or equivalent
cursor and a deduplicating consumer. See the
[provider compatibility matrix](compatibility.md) and
[upstream contract gaps](../qualification/15-upstream-contract-gaps.md).

## External PostgreSQL forward reservation

In the existing version `0.5` KedgeFlow execution configuration, supply
`target_audience` for the enrolled PostgreSQL target and set `revocation`
to `at_target_commit`. The existing `audience` still identifies the gateway.
The compiler emits `execution.composition.json` with the selected provider
boundary and duty triggers. The canonical NIR and the local restart profile
keep their existing semantics. Static compatibility leaves deployment
qualification to the provider and environment evidence.

The verified native evidence is fresh at Cedar admission. The native grant
then binds the exact operation, descriptor, resource incarnation, policy and
ownership epochs. The target serializes acknowledged authority installation
with expiry, fencing and the protected write. PostgreSQL commits the effect,
original receipt and outbox event together. The consumer uses the authenticated
event, original query and verified lineage before creating duties in a
separate transaction. It acknowledges after persisting the duties, which
retain the provider event's time even after delayed delivery.

The consumer journal preserves uncertainty for the original operation. The
provider supplies neither a shared consumable witness transaction nor a
terminal fence for an absent original attempt. Shared approvals, reservation
budgets, recovery-dependent fulfillment or escalation, and safe reissuance
remain outside this profile. The [M19B qualification report](../milestones/19-distributed-composition.md)
records the native qualification and its assumptions.
