# M21 — Portable requirement composition

`QUALIFIED_ATOMIC_COMPOSITION` applies to the enrolled
`resource.allocate_capacity@1` provider and its one SQLite writer. The
maintainer-run separate consumer executed from wheels on CPython 3.11.15,
3.12.13 and 3.13.9 and from the source distribution on 3.13.9. The profile
uses the existing NIR 0.6 semantics for MAY, MUST, SHOULD and obligations.
The registrable contract and one provider implementation implement the
additional protection. There is no compiler special case for the action.

| Identity | Value |
| --- | --- |
| Exact development package source | `348755bc0d7e2925b9aec7d73eb405dedb4fd3d4` |
| Package | `0.9.0a4.dev0` |
| Wheel SHA-256 | `1d496d627a0bf4616a91ff8f128987cb8e3a628e26f9f1137869aadcc91209f6` |
| Source archive SHA-256 | `f90f3e0fdd9572c0d24db7b29d9dbcf3a3f75d8c40ed5153cea826443ab5a090` |
| Provider artifact identity | `sha256:f452d4b85ee0e8bd0d3c15230ce874152662e796e231527f5a23f80c79333edf` |
| Reviewed composition ID | `sha256:8947153ec039e720855b8cb1fef85f3a7b0bfa492048baff2c65eaa0a96f90e6` |
| Installation pin | `sha256:8d4cf0047c0ba2ff53d7396e9fcc77cfccc87475211d7575b5b3bee1629dc562` |

Two clean builds produced identical artifact checksums with the M20B
builder. Strict Twine validation passed. The build, dependency inventory,
artifact audit and trial results are in `build/m21-candidate`.
The published `0.9.0a2` and staged `0.9.0a3` retain separate identities.

## Declaration and protected transaction

- The provider consumes a reviewed action descriptor, provider digest,
  freshness issuer, exact requirement payloads, parent budget with
  delegated ceilings, receipt and duty claim, and recovery boundary. An
  operator pin by itself leaves the atomic composition claim unavailable.
  Additional requirements, stale qualification and a missing common
  boundary fail coverage with identifiable rules or contract fields.
- The declaration supplies the approval predicate, positive operation
  quantity mapping, seven-unit capacity, delegated ceilings, maximum
  observation age and duty deadline. The intrinsic physical per-pool maxima
  remain observed target state. Native Cedar independently denies requests
  beyond a pool's observed physical capacity. The tenet prefers the priority
  pool while the application can choose the independently admissible pool.
- The SQLite writer checks the currently installed mandatory identity,
  enrolled actor/workload epoch, exact resource version and authenticated
  observation. It then consumes the single-use approval where applicable and
  commits shared occupancy, the effect, receipt and duty together. The
  active governance update uses the same writer lock. Recovery verifies
  the original operation and provider receipt. Missing or unavailable
  original queries leave the result unknown. Verified completion releases
  the exact liability and updates the duty.

## Native and formal observations

Four installed runs observed one winning four-unit allocation and one
capacity refusal with its grant unused. Separate read-only SQLite queries
observed six units occupied before recovery, two afterwards, the original
receipt and one satisfied recovery duty. Response loss recovered the same
receipt. The provider refused evidence submitted for another job and a
second release left the accounting unchanged.

Eight native tests, including subcases, covered actor, workload, authority
and policy changes, old or wrong-issuer evidence, resource incarnation and
version, missing, revoked, expired or misbound approval, concurrent reuse
and delegated, contracting capacity. SQL failures after approval update,
pool mutation, allocation/receipt insertion and duty insertion left the
prior rows unchanged. A post-commit reasoning publication failure retained
the receipt, effect and duty. Unavailable original lookup preserved the
unknown outcome. Cedar 4.12.2 and local SQLite provide the native boundary.
There is no external provider dependency for this exercise.

The exact wheel passed 227 product tests with zero skips, including the
optional OpenAI Agents SDK 0.26.2 and LangGraph 1.2.24 integrations and
native OPA 1.23.0. Five prior portable conformance runs and the Node
25.2.1 interchange client passed. TLC 1.7.4, Z3 4.15.4.0 and the bounded
composition runner passed all 24 checks, including 15 expected mutants.

The existing `AtomicRequirementComposition` model checks mandatory
approval and evidence at commit, atomic consumption and preserved liability.
The new bounded `RegisteredComposition` model explored 11 states. Its four
mutants exposed unreviewed capability promotion, readiness without a
common writer, effect under a mismatched operation and missing duty after
commit. The provider tests independently check the concrete protected state.
The existing native and independent portable profiles retain their original
claims. [Local composition vectors](../../conformance/registered/composition-vectors.json) · [Formal scope](../../formal/README.md)

## Developer experience

The trial uses 17 public enrollment, compile, invocation and explanation
entry points. These are the descriptor and pin constructors, registry
construction and its two registration calls, registry compilation,
operation construction, validation, authorization, original restoration
and compatibility, compilation writing, and the harness load, capabilities,
requirements and comparison calls. Public record constructors are additional.
The normative evaluator, action semantics and built-in restart/configuration
behavior remain intact. Changes are in the registration envelope, SDK
recovery/coverage, and the separate provider that owns its actual state.

Across the four prepared-fixture runs, registration completed 3.91–15.17 ms
from entry, compilation 15.13–26.16 ms, and the first protected effect
55.16–68.34 ms. These cumulative checkpoints include fixture setup and
preceding probes. A separate five-run measurement on CPython 3.13.9
timed each first successful protected invocation at 1.77–2.00 ms, with a
1.91 ms median. Participant integration effort remains unmeasured. The
recovery decoder replaces action-specific request
reconstruction. The current guide leaves room for an operator-facing
qualification catalog and explicit provider enrollment tooling. Use the
participant exercise and feedback template to measure actual external
integration effort once authorized. [Install and run](../../examples/independent-provider-trial/README.md#portable-composition-trial) · [Participant feedback](../../examples/independent-provider-trial/feedback.md)

## Assurance matrix

| Capability | Implemented and tested | Bounded formal or static scope | Distribution and external status |
| --- | --- | --- | --- |
| KedgeSpec `0.9.0a2` | Eight exact-source hosted gates and clean install | Existing bounded local and disposable profiles | Public GitHub prerelease |
| M20B `0.9.0a3` | Reproduced and passed local install, product and formal campaigns | Existing bounded local profiles | Local candidate. Exact-source hosted gate blocked |
| M19B upstream composition | Native same-host authority, SQL and event continuity replay | Static compatibility for the pinned enrollment. Bounded event ordering | Upstream commit recoverable locally. Hosted and third-party replay blocked |
| M21 registered allocator | Disposable provider transaction and independent target observations | Scoped static compatibility and reviewed atomic registration. Bounded readiness, identity and outcome transitions | Local development artifacts. Independent reproduction and adoption pending |
| Split-store consumables and terminal reissue | Unsupported in the qualified M19B/M21 profiles | Separate model assumptions only | M22 proposal pending |
| Independent cross-host qualification | Required hosts and authorities unavailable | No cross-host qualification | `BLOCKED_REMOTE_ENVIRONMENT` |

The original KedgeFlow disposable Linux peer workflow and the dedicated
M19B hosted workflow retain the blockers documented in M20A and M20B.
Shared external witness consumption, terminal non-commit and safe reissue,
external escalation delivery and cross-host qualification remain outside
this local profile. Frozen publication evidence retains its original
identities. [M20A](20a-reproducible-upstream-qualification.md) · [M20B](20b-release-identity-and-distribution.md) · [M22 proposal](../qualification/22-upstream-composition-proposal.md)
