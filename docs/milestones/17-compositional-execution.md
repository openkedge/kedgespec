# M17 | Compositional execution assurance

The opt-in `local_atomic_approval` profile qualifies one bounded
`restart_instance@1` action. It serializes current delegation, native
Cedar, authenticated health, exact single-use approval, scoped capacity
and target preconditions with the SQLite effect, receipt and durable
recovery duty. The [composition contract](../interoperability/compositional-execution.md)
defines issuer, identity, validity, consumption and failure for each
requirement. The [provider matrix](../interoperability/compatibility.md)
shows which combinations have a common boundary and qualification.

## Source and release provenance

| Role | Commit |
| --- | --- |
| Reviewed 0.9.0a1 baseline | `3b42369567181efc54d5d91d33fb5386f56cf2e1` |
| M17 implementation, native tests and bounded model | `3b59ad277c40c9f5f3860d9f8540f4fad6326099` |
| Exact clean 0.9.0a2 build source, including the corrected Compile quickstart | `0caa9bce8463dd6000306bf1774bdf8a953ab41c` |
| Reinspected upstream KedgeFlow main and pinned checkout | `abfe6a403f6bad56c49637b71c64d4ef64d6b69c` |
| Frozen Revision 7 publication snapshot | `0fed0b8731ba176b49dc7684e24e3f224c323ca7` |
| Retained independent Linux replay | `09e54e5f36b4f953f26c6844dca3975226008a2b` |
| Revision 7.1 immutable reference snapshot | `286180400f581a3c76bbc908d6f82a87d1842c16` |

The candidate's `build/m17-release` directory contains the wheel,
source distribution, portable bundles, provider kit, examples, reference
deployment, dependency inventory, provenance manifest and checksums. The
nine artifact hashes and the manifest hash verified. The
[GitHub release-note draft](../releases/0.9.0a2.md) is ready for review.

| Distribution | SHA-256 |
| --- | --- |
| `kedgespec-0.9.0a2-py3-none-any.whl` | `6c41360149d870519d678ac523dccdb22fdb4cf87111f3741ccb38fe781dccad` |
| `kedgespec-0.9.0a2.tar.gz` | `c15fe033b2e04b62ec86f5dbcc4c5ee209f973e257d3e0ddc702e42cc4da30d6` |

The wheel installed in fresh Python 3.11.15, 3.12.13 and 3.13.9
environments. The source distribution installed in a fresh Python 3.13.9
environment. All four installations reported version `0.9.0a2`, passed
dependency checks, compiled the composed fixture and ran the demonstration.
Observe reported a native Cedar authority discrepancy. Compile produced
effect-ready artifacts and a witnessed mandate contraction due to a
changed hard prohibition. Assure ran the native OpenAI Agents SDK 0.26.2
and LangGraph 1.2.24 workflows against local Cedar 4.12.2. The registered
provider SDK example ran from the source-installed provider kit and
through both frameworks from the wheel. The [migration guide](../guides/upgrade-0.9.md)
and [trust assumptions](../../SECURITY.md) describe deployment scope.

## Native composition and failures

The [demonstration](../../examples/compositional-governance/README.md)
uses three controlled clients, a separately enrolled operator, an
independent recovery verifier and a separate read-only connection to
observe the target. The preferred proposal stays unadmitted until there
is an exact grant. An independently authorized alternate commits.
One of three approved contenders reserves shared capacity. Revoking that
grant stops the effect and the original operation is fenced on
reconciliation. A later approved restart survives a tenet-only update.
Its lost acknowledgment recovers the original receipt and links to a
single duty. Direct observation counts two actual restarts across the
five fixture targets. Removing the profile configuration blocks activation.

| Transition or fault | Observed result |
| --- | --- |
| Missing grant or grant copied from another exact operation | No hold. The target stays unchanged. |
| Approval granted, capacity unavailable | Two concurrent requests are refused. Both losing grants remain unconsumed. |
| Reservation acquired, evidence expires before commit | The effect and consumption roll back. The hold persists and refreshed evidence can admit the original operation. |
| Approval expires, is revoked, or issuer enrollment changes | The effect is rejected even while a hold exists. |
| Mandatory governance changes during approval collection | An outstanding request cannot be granted using its stale binding. |
| Authority revoked after preparation | A grant and live hold cannot authorize the protected mutation. |
| Capacity contracts before admission | Reject mode blocks activation. Drain mode retains the old liability and refuses the stale binding. |
| Target version advances | The provider refuses the operation. Independent target state shows no restart. |
| Concurrent consumption of an exact grant | One restart, one consumption event, one receipt and one duty. The concurrent result retrieves the same receipt. |
| Failure after grant consumption | SQLite rolls back the tentative consumption, effect and duty. |
| Effect commits, response lost | Consumed approval and committed liability persist. Original-operation reconciliation retrieves the receipt. |
| Receipt persists, reasoning publication fails | The native effect and duty remain present. The caller sees degraded reporting. |
| Duplicate obligation delivery | The retry carries the same delivery ID and the original duty remains singular. |
| Recovery interrupted after dispatch | TTL cleanup preserves liability. Interrupted recovery rolls back release and fencing. A later exact reconciliation atomically proves non-commit and releases capacity. |

The native release gate ran 216 product tests with the Cedar, OPA and
framework checks required, including 18 dedicated composition tests. The
portable gates passed 5 runner tests, 11 claimed legacy CORE vectors, 38
claimed current native vectors, 48 claimed current Node vectors, 16
registered native vectors and 15 registered Node vectors. Node leaves the
one native recovery vector unclaimed. Portable conformance covers its
declared profiles and does not confer composed execution qualification.

## Formal checks and publication replay

Java 21 ran the checksum-pinned TLC 1.7.4 distribution. The
[composition model](../../formal/tla/AtomicRequirementComposition.tla)
explored 26,656 distinct states with no invariant or historical receipt
violations. Four mutation controls independently detected bypassed
approval, stale evidence, premature release and consumption outside the
effect transition. The prior reservation-draining and split-store
configurations, Z3 4.15.4.0 refinements and bounded composition models A
and B passed. The combined report records 16 successful checks. The
finite model abstracts the clock, authority, native policy and storage.
The native suite checks actual target writes and durable SQLite recovery.

Replaying the retained Revision 7 Linux evidence matched all 720 episodes
and four byte-identical retained tables. The frozen reference verifier
passed 71 Revision 7.1 hash checks and attributed the Revision 8 inputs.
The committed research paths are identical to the reviewed baseline.

The [hosted formal workflow](https://github.com/openkedge/kedgespec/actions/runs/46941065789)
and [portable workflow](https://github.com/openkedge/kedgespec/actions/runs/46941065243)
are from the reviewed baseline. Eight baseline push workflows completed
successfully. The M17 evidence above was generated locally. The
[operational CI definition](../../.github/workflows/operational-governance.yml)
now gates fresh wheel and source installation. Machine-readable local
reports are in `build/m17-verification`.

## External scope and adoption

The registered configuration action still qualifies its scoped approval,
effect and duty with `accounting: none`. The compiler blocks deployment
for uncovered composition. One qualified common transaction exists for
the opted-in local restart profile. Cross-store approval, shared accounting,
effects and duty delivery need a coordination and recovery agreement across
all participating stores and writers.

The pinned KedgeFlow PostgreSQL leaf owns its fenced reservation and original
attempt outcome. Its [disposable CI qualification](https://github.com/openkedge/kedgespec/actions/runs/46941065071)
has that scope. The [upstream contract gaps](../qualification/15-upstream-contract-gaps.md)
remain target-acknowledged revocation, coordinated single-use witnesses,
effect-to-duty continuity, shared accounting, all-writer mediation and
cross-host clock qualification. Cross-host testing remains
`BLOCKED_REMOTE_ENVIRONMENT` pending authorized hosts and provider
instances, trust roots, operator roles and an agreed failure campaign.

The [participant packet](../adoption/participant-packet.md) covers the
composed fixture. The [design-partner task](../adoption/design-partners/custom-provider.md)
asks an independent developer to register a new disposable action with
public SDK documentation and existing evaluator semantics. Independent
participants and feedback remain pending.
