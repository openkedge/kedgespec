# M22 — Upstream composition proposal

The M19B owner of protected effects is the PostgreSQL writer. The provider
commits a forward effect, receipt and outbox event together, then serves the
original attempt and authenticated delivery cursor. KedgeSpec verifies the
lineage, records a duty and acknowledges delivery. Its journal has no
provider write authority. The proposed order follows that ownership.
[M19B authority and delivery](../milestones/19-distributed-composition.md) · [M20A source closure](../milestones/20a-reproducible-upstream-qualification.md)

| Priority and guarantee | Native provider change and trust boundary | KedgeSpec adapter and qualification evidence |
| --- | --- | --- |
| 1. Terminal non-commit and safe reissue | Add authoritative original-attempt resolution and fence installation for the exact attempt, descriptor, target incarnation, epochs and effect slot. The effect writer must serialize fence installation against mutation and preserve the fence and receipt through recovery. Add successor issuance only when it consumes or verifies the durable terminal proof at the native authority boundary. | Retain unknown liability on timeout, absence or stale evidence. Accept either historical commit or exact non-commit proof. Use separate read-only observations of fence, original row and successor effect. Inject a delayed original, concurrent fence/write, lost fence reply, restore and stale reincarnation. |
| 2. Shared operation-bound consumable witnesses | Native binding and claim APIs must carry the exact action, parameters, resource incarnation, issuer and authority. Place a typed all-or-none witness set and exact approval consumption under one qualified writer or explicitly qualified protocol. Record revocation and expiry checks at that boundary. | Compile normative payloads and issuer bindings. Test reuse across operations, partial witness acquisition, concurrent consumption, wrong approval scope, stale payload and crash after reservation with a direct witness/approval read. |
| 3. Shared additive occupancy, contraction and recovery credit | Add authoritative parent/delegated budget inspection, reserve/consume, verified release and epoch-bound accounting. Include draining and contraction in the same coordinated liability contract. Effects, outstanding attempts and verified recovery credit need a common ordering with all writers. | Map declared capacity and scope to the enrolled budget. Exercise over-capacity contention, contraction during unknown outcome, premature and duplicate release, stale recovery and authority restart. Independently read active liabilities, budgets, target rows and transaction proof. |
| Follow-on effect-bound freshness and external fulfillment | Bind trusted observation validity to the protected writer and measured clocks. Add an authenticated downstream completion receipt, native event ID and acknowledged escalation delivery where the duty is external. | Compare original event time and deadline, fresh target observations and exact completion proof. Inject admission-to-commit delay, clock skew, duplicate event and unavailable/restarted duty consumers. |

An absent original attempt remains `OUTCOME_UNKNOWN`. A split-store profile
would require a separately reviewed atomicity and recovery contract with
failure evidence from every writer. An adapter alone can preserve unknown
state, compare authenticated records and report coverage gaps. The native
provider must implement effects, fences, witness consumption and capacity
semantics before those guarantees can be advertised.

## Cross-host deployment handoff

Start with `qualification/remote/m22-environment.example.json`. Obtain
explicit authorization for the listed hosts and failure campaign, then
record exact source revisions, authenticated component instances and trust
roots with their owners. Inventory every effect writer and DB owner. Measure
clock bounds on each host and specify failure injection authority for
network partitions, storage fault/restart and restores. Name a recovery owner
and an independent acceptance authority with read-only target access.
The recorded status remains `BLOCKED_REMOTE_ENVIRONMENT` until those inputs
and authorities are available. The same-host replay cannot change that status.
[Existing remote qualification kit](../../qualification/remote/README.md)
