# M15 | Operational governance

The [reference deployment](../../examples/operational-governance/README.md)
uses a POSIX workspace for restart policy and a separately bound
SQLite configuration provider on one host. Management creates and
approves exact plans. Harnesses produce advisory feasibility and
preference results. Cedar and provider-owned verification govern
admission. Incremental adoption remains possible through Observe and
Compile without enabling the effect provider.

## Management and recovery

| Interface | Observable result |
| --- | --- |
| `kedgespec operations deployment` | Declared and verified revisions, exact active plan, compiled enforcement identity, provider adoption, drift and activation recovery |
| `operations runtime` | Scoped native binding, epoch, reservations, committed liability, unresolved progress, duty and delivery state |
| `operations runtime --plan FILE` | Potential revalidation relative to the bound mandatory identity. Historical receipts remain historical |
| `operations explain` | Provider record IDs, reasons, rule and issuer references with raw evidence withheld |
| `operations reconcile` | Original-operation inspection and fenced non-commit where supported |
| Configuration `manage.py` | Scoped approval review, issue, denial, revocation and expiration inspection. Separate activation and receipt recovery |

M15 adds explicit **reject** and **drain** contraction behavior for the
local occupancy profile. The default rejects an overcommitted update. An
enrolled drain mode retains compatible liabilities, blocks new positive
reservations while overcommitted and computes normal mode from authoritative
remaining debt. Live budget identity changes and removal of a principal
holding liability still block. Durable dispatch prevents a marked
reservation from expiring outside reconciliation. Explicit resolution
fences the original operation before release. Recovery credit requires the
independently enrolled verifier and its exact original receipt.

The reference workload used two storage boundaries. One configuration
approval became a consumed grant, an original receipt and a durable duty.
The restart case retained one marked hold after lease expiry, reconciled
a lost acknowledgment and distinguished a tenet-only change from a
mandatory change. Capacity contracted from five to two with four units
retained. An explicit fence released the uncommitted unit, verified
recovery credited the committed three once, and a new reservation was
possible under the reduced limit. The fault drill also exercised
interrupted activation, a missing provider artifact, unauthorized
recovery, stale adoption, failed duty delivery followed by deduplicated
retry and independent command-process restarts.

## Trust boundaries and external operation

The reference topology trusts the local account, registry pins, Cedar
binary, database files, trusted clock, enrolled issuers and the declared
target transaction. Local backup, restore and database administration
belong to that trust boundary. Operation viewing requires the enrolled
credential, principal, workload and recorded scope. Telemetry exports
counts through an optional managed tracer. It does not discharge any
operational proof requirement.

There is no atomic cross-target activation. Each provider has its own
identity and observed adoption result. Missing or invalid observations
leave that provider unresolved. The [upstream gap proposals](../qualification/15-upstream-contract-gaps.md)
describe target-side revocation, shared witness consumption, durable
effect-to-obligation delivery and aggregate coordination. M10 remains
`BLOCKED_REMOTE_ENVIRONMENT`, with the externally qualified disposable
leaf still scoped to its baseline workflow and pins.

Verification passed 198 native product tests, including three dedicated
operational scenarios, and the unchanged formal checks. The clean
CPython 3.13.12 wheel installation ran the disposable reference
deployment with core dependencies and reproduced observed adoption,
draining and recovery to normal mode. This was an author-run
single-host qualification.
