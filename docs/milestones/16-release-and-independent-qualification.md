# M16 | Release and independent qualification

Reviewed baseline `6bcdd8abc34184ad6a851029fac5cd65286a23e9`.
[M14](14-extensible-governed-execution.md) is
`afd30b2ed6e1ac0c7ce1e521b0918398a890c224`.
[M15](15-operational-governance.md) is
`3ef4f01b3c920e49a98967e6f49145c4cfa241a8`.
The M16 build records the exact final source revision in
`release-manifest.json`. The package is `0.9.0a1`. The core reference
remains `acac-spec/0.8-draft`, with the additive `acac-registered/0.1`
profile. See the [migration notes](../guides/upgrade-0.9.md).

## Conformance and verification

| Gate | Result and scope |
| --- | --- |
| Product runtime | 198 local product tests in the pinned native environment, including registration, authority, expiry, single-use, rollback, faults, aggregate and scoped operational inspection |
| Legacy portable | Native CORE passed; the legacy profile retains its prior vector identity |
| Current portable | 38 passed and 27 unclaimed in native KedgeSpec. 48 passed and 17 unclaimed in the independent Node implementation |
| Registered portable | Native provider passed 16. Node passed 15 and left native local recovery unclaimed. The runner holds the expected results separately |
| Native applicability | Registered approval, exact qualification binding, local pending and terminal recovery, durable duties and dynamic draining exercised against the actual SQLite providers and Cedar. Existing witness and reasoning tests retain their individual scopes |
| Optional integrations | Native pinned Cedar, OPA, LangGraph and Agents SDK checks passed locally. The two framework runs both execute the actual registered tool path |
| Formal engineering | Four exhaustive TLC checks and five named mutants. Two UNSAT refinement checks, five SAT controls and unchanged emitted Cedar under a tenet edit. Bounded composition caught six Model A and three Model B mutants |
| Security and operations | [Maintainer review](../qualification/16-security-review.md) and the [local operator fixture](../../examples/operational-governance/README.md) provide the disclosed single-host boundary |

The [formal instructions](../../formal/README.md) define the bounded
models and the exact NIR-to-Cedar fragment. The report captures
model and configuration hashes, the checksum-verified TLC jar, solver
and Java identities, actual invariant violations and counterexample
traces. Distinct-state counts were 1,440 and 798 for the two reservation
policies and 5,184 and 3,692 for split-store recovery. The model checks
recovery under finite assumptions. Approval consumption in the example
is tested using native concurrent invocations and rollback in a
single transaction. The formal effort establishes no implementation-wide
refinement or remote operational guarantee.

## Local performance

The [assay](../../benchmarks/operational_reference.py) used Python 3.13.9
on macOS arm64 and SQLite 3.50.4. Repeated phases used 12 samples.
The reference snapshot reports additional modalities. The native Cedar
and OPA rows show their own snapshot authorization paths using the same
declared action and facts. The OPA sample includes its subprocess cost.

| Boundary | Samples | Median ms | p95 ms |
| --- | ---: | ---: | ---: |
| Reference snapshot report | 12 | 0.211 | 0.447 |
| Cedar snapshot authorization | 12 | 0.215 | 3.944 |
| OPA snapshot authorization | 12 | 12.950 | 20.459 |
| Structured preference | 12 | 0.439 | 0.491 |
| Compile and plan, measured as separate calls | 12 each | 2.510 / 43.993 | 2.989 / 46.412 |
| Local activation and adoption inspection | 12 each | 121.584 / 22.520 | 124.572 / 24.145 |
| Approval issuance | 12 | 4.329 | 5.824 |
| Configuration authority, single-use consumption, mutation, receipt and duty | 12 | 5.935 | 9.547 |
| Concurrent restart reservation | 3 | 10.484 | 11.419 |
| Configuration original receipt lookup | 12 | 3.946 | 4.374 |
| Restart original reconciliation | 1 | 0.605 | 0.605 |

Three concurrent restart clients shared capacity five. Two three-unit
requests were refused; one urgent and one smaller restart committed.
The lost acknowledgment reconciled with the existing receipt. Over
both providers, direct resource state and recorded duties accounted
for 15 effects and 15 duties, with zero duplicate effects, observed
violations, or incorrect credits. The synthetic approval wait was
40.65 ms including an explicit 20 ms delay. The configuration resource
has separate accounting. Metrics clarify local approval and lifecycle
cost without extending to cross-host or live-model behavior. An
instrumented repeat measured medians of 0.022 ms for bound approval
verification, 0.619 ms for configuration Cedar authorization, and
0.102 ms for atomic duty creation across 12 samples each. The single
restart evidence verification took 0.299 ms. The delayed approved
operation remained admissible through a tenet-only update.

## Publication integrity

The frozen Revision 7 check confirmed retained hashes, all 720 live-model
episodes, four byte-identical tables and the prior clean Linux
reproduction. The immutable Revision 7.1 index passed 71 hash checks.
The later clean publication artifact identifies harness
`61b6d743ba704be081bf2cca3b9899a207d59b80` and snapshot
`286180400f581a3c76bbc908d6f82a87d1842c16`. The seven retained raw live-model
files match checkpoint `6a01be0a950819bf14562dda5bc3c7f063246f96`; their evaluated
implementation remains `97ecd67b8e8c44ddf9a9dbe60184259c50113c60`.
The Revision 8 additions at `450cdca056b5d38674c5b86be5d4dcbe290421c4`
passed their five detached-clone tests and the bounded composition gate.
The merged publication manifest carries the Revision 7.1 identity.
The Revision 8 extension checks are separate engineering evidence.
[Immutable index](../../eval/ARTIFACT_INDEX.md) · [Frozen gate](09d-publication-freeze.md)

## Release and assurance scope

Build from the checked-out release commit with
`python tools/prepare_release.py --no-isolation --output build/m16-release`
after installing the pinned build tools. The manifest identifies the wheel,
sdist, reference specification, provider kit, legacy and current vectors,
registered vector kit, examples and reference deployment. It includes
dependency inventory and versioned checksums. The deployment uses public
installation and core dependencies on one host. Frameworks and telemetry
retain separate extras. Clean provisional wheel installs exercised the
operational deployment on CPython 3.11.15, 3.12.13 and 3.13.9. A separate
3.13.9 source install passed the same deployment and interchange checks.
The installed 3.13 wheel also ran both native frameworks.

| Assurance state | Capability |
| --- | --- |
| Defined, implemented and tested | Versioned local registration, exact approval, recovery, scoped operator explanation and local drains |
| Mechanically checked | The bounded reservation, split-store and composition models plus the named Cedar refinement fragment |
| Statically compatible | Qualified declared registration and execution contracts, within the scoped provider matrix |
| Operationally qualified | Disposable SQLite reference and the separate reviewed KedgeFlow SQL fixture on baseline `6bcdd8a` |
| Independently validated | External developer adoption and deployment acceptance pending |
| Unsupported | Combined cross-target approval and accounting, arbitrary effects or claims, unqualified remote witness semantics |
| Blocked | Cross-host qualification remains `BLOCKED_REMOTE_ENVIRONMENT` |
| Not executed | Enterprise deployment, cross-host faults, outside participant study and paid model runs |

The [external qualification plan](../qualification/16-external-qualification.md)
identifies the needed hosts, clocks, trust roots, scoped identities,
approval and recovery owners and failure permissions. The
[upstream proposals](../qualification/15-upstream-contract-gaps.md) retain
the necessary provider contracts. The [design-partner packages](../adoption/design-partners/README.md)
and [authorized study protocol](../adoption/onboarding-study.md) are ready
for recruitment under the agreed consent and data-handling process.
Prioritize actual onboarding failures and a single independent provider
trial before expanding the number of adapters.
