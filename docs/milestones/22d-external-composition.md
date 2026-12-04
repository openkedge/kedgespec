# M22D — Qualified external composition

The reviewed KedgeFlow implementation is
`80be19d12e60b9727db367807d460f9d7495894d`, tree
`53082433e0b71c71a7acb7d18c11596d9b57aa4e). The provider delivery containing
the reports and evidence is `9d43ef3cff1c6ed3b39d1a27e1d142874dd9f307`.
The adapter selects three explicit cumulative tiers from independently executed
joint evidence. It keeps the M21 SQLite registration and its proof gates under
their own contract. [Disposable replay and exact provider pins](../../qualification/m22d/README.md)

KedgeSpec implementation `bf5468c7c8376e860ae4ba8c340be6191e0b7d6d`
was built twice into the identical `0.9.0a5.dev0` development wheel.
The evidence identifies the installed artifact and the separate native
and conformance results. [Qualification manifest](../../qualification/m22d/results/manifest.json)

## What was reviewed and observed

| Coverage | Native protection and evidence | KedgeSpec result |
| --- | --- | --- |
| Terminal recovery and safe reissue | The original effect and terminal fence use the same resource/authority locks. An enrolled resolver authenticates the proof by target reread. One durable target selection precedes current admission, certificate validation and native etcd issuance. | The adapter correlates the original proposal, grant, root, attempt, action, parameters, resource incarnation and authority. It builds the native successor frame against the retained selection and a fresh admitted proposal. |
| Approval and observed resource version | Separate enrolled PostgreSQL peers issue the exact operation-bound members. Approval consumption and the receipt extension commit with the effect in PostgreSQL. The target samples freshness during deferred pre-commit validation. | Compilation accepts the fixed approval type and exact observed-version witness mapping. The operation’s ordinary Cedar evidence retains its own admission check. Witness identities and the original receipt remain attributable to the issuer and effect. |
| Shared weighted occupancy | One authoritative PostgreSQL budget serializes tracked operations across protected rows. It retains individual unknown holds and credits the verified physical change only once. | Compilation maps an exact external reservation requirement to a registered budget, weight, unit, epoch and principal delegation. The adapter observes the provider’s actual holds and credits. Its journal records outcomes and duties. |
| Outbox and duty creation | The provider persists the original receipt and event together. The subscriber reads and acknowledges through a scoped native cursor. | The consumer matches issuance coordinates and the historical receipt, commits its durable duty, and then acknowledges delivery. External fulfillment and escalation remain outside the profile. |

The capability manifest reports a disposable provider result. GitHub Actions
returned no matching runs for the queried exact implementation and delivery
heads. The M22D replay separately exercised installed KedgeSpec locally.
`BLOCKED_REMOTE_ENVIRONMENT` remains the cross-host status because the
existing handoff has no authorized hosts, identities, clock bounds or
operational owners. [Cross-host handoff](../../qualification/remote/m22-environment.example.json)

## Operator and compiler contract

`kedgespec providers` displays the installed adapter, exact provider artifact,
joint evidence, action, protection boundary, enrollment requirements and gaps.
`kedgespec providers enroll execution.yaml --out enrolled.json` records the
validated operator declaration. Compile with that execution configuration and
use `kedgespec providers inspect <compiled-directory>` to verify the
reconstructed action, requirement mappings and compatibility.

The generated composition binds the normative requirement set and action
descriptor to the exact provider artifact, protection/authority boundaries,
consumption and accounting models, and outcome/recovery semantics. Compilation
still reports the physical deployment as unqualified until native evidence
exists for that installation. Capability tiers for the terminal-only route,
external atomic witness effects, and external atomic witness effects with
occupancy have separate joint evidence. Split-store effect and consumption
requests report a gap. Native issuance and the downstream duty journal use
separate stores.

A v0.2 external reservation requirement may name the enrolled provider budget
and exact resource weight. A v0.6 budget that requires a reservation lease
deadline receives `EXTERNAL_BUDGET_NOT_EQUIVALENT` at the budget declaration.
The native coordinator retains ambiguous holds until target resolution and
does not enforce the canonical lease deadline. A capacity endorsement
or other advisory judgment is never used as SQL approval. Missing enrollment,
unreviewed combinations, wrong issuer and incomplete mandatory requirements
leave compilation at analysis-only. The existing source map connects the
diagnostics to the corresponding rules and budget declarations.

## Qualification and formal scope

Disposable qualification used PostgreSQL 18.3, distinct SQL peer roles and
loopback etcd 3.6.5. The downstream SQL campaign independently read target
rows, exact outstanding/terminal liabilities, witness receipts, original
receipts, and the native recovery credit. It exercised capacity contention,
absent original outcome, a real fence, delayed dispatch, wrong and replayed
approval, expiry before commit, revocation, duplicate recovery rejection,
native effect delivery and durable duty creation. The signed issuer campaign
compiled the policy from KedgeSpec and passed the adapter’s correlated
request through the real mTLS/DPoP issuer. The old attempt was absent at the
target. One fresh successor committed at `[242, 2, "booking:pilot"]`, consumed
its exact approval and retained its own committed occupancy.

The consumer emits typed evidence relationships for the terminal proof,
superseded attempt, successor proposal, consumed approval, outstanding
liability, recovery credit and released capacity. Historical effects retain
their exact original evidence across later revocation. The M22D model checks
the new consumer boundary and retains counterexamples for releasing on
absence and issuing without a verified terminal proof. The native
experiments supply the current refinement evidence. The formal proof
assumptions for general cross-store coordination and the published
research artifact pins remain separate from this operational evidence.

The installed wheel passed 231 product tests and 428 subtests with zero
skipped product tests. All five portable replay suites and the independent
Node interchange client passed. The prior TLC and Z3 gates passed and the
research checker verified 71 frozen Revision 7.1 references. The new bounded
consumer model exhausted nine states and found both expected mutants.
[SQL evidence](../../qualification/m22d/results/native-sql.json) ·
[Signed issuer evidence](../../qualification/m22d/results/native-issuer.log) ·
[Formal evidence](../../qualification/m22d/results/formal.json) ·
[Consumer counterexamples](../../qualification/m22d/results/consumer-model.json)
