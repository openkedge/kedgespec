# M19B — Distributed composition qualification

**Status** · `QUALIFIED_DISPOSABLE_NATIVE` for one enrolled PostgreSQL
`postgres.reservation.set.v1` forward reservation. **Cross-host status** ·
`BLOCKED_REMOTE_ENVIRONMENT`.

The reviewed public KedgeFlow main was
`abfe6a403f6bad56c49637b71c64d4ef64d6b69c`. Its authority and outcome additions
were tested at local candidate `493989c606a0e51b81c2d0af36b86a26ade47e6f`.
The disposable replay used KedgeSpec `07449ab86daad6366ef28c7c32acad9592ed3276`
from a clean checkout. The candidate's hosted qualification remains pending.
[Public baseline](https://github.com/openkedge/kedgeflow/commit/abfe6a403f6bad56c49637b71c64d4ef64d6b69c) ·
[Qualification manifest](../../qualification/distributed/results/manifest.json) ·
[Pinned provider capability manifest](../../qualification/distributed/provider/distributed-execution-capabilities-v0.1.json).

## Composed operation

The [execution configuration](../interoperability/compositional-execution.md)
selects an external target audience and `at_target_commit` revocation.
One compiled mandate delegates the reservation to the scoped agent with fresh
registered capacity evidence. A hard policy denies production reservations.
The actual protected effect derives one reservation-review duty. The local
atomic restart profile retains its existing contracts and verification.

| Requirement | Responsible provider and boundary | Evidence, validity and response |
| --- | --- | --- |
| Scoped hard policy and exact operation | KedgeFlow native Cedar admission, issuer, ledger and broker | The approved NIR revision and source digest, scoped mandatory identity and portable operation stay in KedgeSpec's domains. The mandatory identity, including the duty semantics and target audience, is committed in the Cedar policy text hashed by KedgeFlow. Native lineage ties the proposal, descriptor, witness digests, certificate, grant, root and original attempt to the installed policy and ownership epochs. A snapshot judgment supplies no dispatch authority. |
| Fresh capacity fact | Registered native Ed25519 evidence provider and Cedar admission | The witness binds the registered resource, question, predicate and proposal. The native admission predicate applies the declared source and maximum age. Evidence freshness is qualified at admission. The effect writer separately checks grant/token expiry and actual resource state. This scope has no shared witness consumption. |
| Target adoption and acknowledged revocation | KedgeFlow publisher, authenticated gateway observation and PostgreSQL writer | Stage an exact target request and retain it independently of the protected database. A gateway installation and its current acknowledgement establish that plane's adoption. The exact target installation commits under the resource lock and the independently observed target acknowledgement identifies the effective revocation. An unavailable target leaves adoption partial or unresolved. An in-flight effect ordered before installation can commit. |
| Conditional reservation and original outcome | Protected PostgreSQL definer and separately authenticated original-attempt reader | The transaction compares target, incarnation, positive expected version, fence and current acknowledged authority. It commits the reservation row, original receipt, authority binding and outbox event. The retained query compares the original result even after a lost reply. The single row value represents a reservation, with no shared occupancy or recovery credit. |
| Durable trigger | PostgreSQL scoped subscriber and KedgeSpec SQLite effect journal | Read the next retained event and corroborate it with the original query and verified native lineage. Retain the exact native identities and link the deterministic KedgeSpec duty to the provider event ID. Sample the deadline from the event's in-transaction commit time. Create the duty and retain the native event before advancing the cursor. Duplicate delivery retries the exact acknowledgement. |

The effect and outbox share a transaction. The consumer and provider use
separate stores, with authenticated delivery and original receipt verification.
The journal retains liability for the original proposal before dispatch in the
SDK campaign. It holds the exact target/resource/version when the original
query is absent or unavailable and refuses another identity for that same
slot. Only a corroborated native event confirms commitment and creates a duty.
This journal supplies no provider budget reservation or authority refund. The
provider has no terminal fence for an absent original attempt. Safe reissue,
shared consumption, verified capacity release and shared accounting therefore
remain coverage gaps.

## Native evidence

The [replay driver](../../qualification/distributed/run.py) starts the pinned
native etcd, PostgreSQL peer fixture and KedgeFlow services. The Rust test
overlay links the compiled registration to the official Node SDK harness and
keeps the production target, broker, writer and verification code in use.
It configures a dedicated publisher, target executor, original-query role and
outbox subscriber. Independent SQL connections inspect the target row and
original receipt. The fixture uses one physical host and OS identity.

| Case | Result |
| --- | --- |
| Governed effect and reply loss | The normal and lost-reply flows each changed the row from version 241 to 242, with one fence and one reservation. Recovery read the original attempt and retained the exact result after SDK restart, without another broker mint or mutation. |
| Compiled denial and wrong bindings | The compiled hard denial left version 241, fence zero and no event. A wrong resource incarnation and obsolete authority were refused by the real protected SQL function. The independent read confirmed the expected state. |
| Evidence expiry and concurrency | The pinned native admission test refused expired, missing, substituted and non-satisfying evidence. The native ledger test found one successful claim under concurrent requests for the same root. Neither result establishes shared witness consumption. |
| Target installation and loss | Target reads showed absent installation before propagation and exact installation afterwards. A separate query to an unavailable PostgreSQL socket yielded partial adoption. The provider replay tested control interruption, lost acknowledgement, stale restoration and actual effect/revocation lock order. |
| Durable consumer | Separate consumer processes retained a duty before acknowledgement, recovered the same event on restart, lost a committed cursor acknowledgement and retried it against the native cursor. A future acknowledgement was refused. An absent original query preserved liability and created no duty. A delivery processed after the deadline kept its original event-time deadline and one duty. |
| Unsupported scenarios | The compiler withholds readiness for non-native evidence, exact approval and shared accounting. The profile does not admit a wrong-approval or duplicate shared-witness execution campaign. Verified physical recovery, terminal non-commit and reissue remain unsupported. |

The [native results](../../qualification/distributed/results/native-evidence.json)
retain the direct target observations, exact native events and receipts,
pending/partial adoption and derived duties. The upstream source pin, native
replay hashes, retained signed fixture lineage and public verification inputs
are recorded in the qualification manifest.

The exact downstream regression ran 219 tests with six skips, and all five
portable conformance checks passed. The independent pinned provider replays
passed ten authority groups, six outbox groups and the original 23 SQL cases
in each run. The integrated replay passed three SDK cases and two upstream
admission and concurrency checks.

Use the pinned provider checkout with its lockfile-installed SDK dependencies,
Rust 1.98.0, Node 25.2.1, etcd 3.6.5, and PostgreSQL 18.3 peer binaries.
From a KedgeSpec checkout with its Python dependencies installed, run:

```sh
python qualification/distributed/run.py \
  --upstream "$KEDGEFLOW_CHECKOUT" \
  --postgres-bindir "$POSTGRES_BIN" \
  --etcd "$ETCD" \
  --out "$EVIDENCE_DIRECTORY"
```

The driver requires the exact provider commit and an empty evidence directory.
`PASSED_DISPOSABLE_NATIVE` reports the tested local scope.

## Formal alignment and remaining environments

`ExternalEffectDelivery` checked 149 states. Its early-acknowledgement and
observation-time deadline variants each violated the intended invariant. The
model treats provider effect/outbox commit and consumer persistence as
independent atomic transitions. Its ordered cursor and durable event-time
premises are exercised by the native campaigns. Existing TLA+, SMT and
bounded composition checks retain their original scope. The new model neither
establishes provider refinement beyond the exercised boundary nor grants the
split-store consumption and fencing assumptions of the existing models.

Cross-host qualification requires authorized control, execution and observation
hosts with documented trust roots, writer inventories, measured clock bounds,
network and storage failure campaigns, and named recovery owners. No approved
environment supplied those prerequisites. The disposable peer, etcd and SDK
processes provide same-host evidence. Trusted PostgreSQL ownership, protected
Unix sockets, retained independent authority floor, stable local clock and
coordinated restores remain explicit deployment assumptions.
