# M18B | Independent provider integration trial

The maintainer-run trial registered `resource.allocate_capacity@1` and
committed protected allocations using the public SDK in KedgeSpec
`0.9.0a2`. It required zero changes to the normative evaluator,
compiler, schemas or built-in actions. The application enforced its
physical capacity limit and authenticated observations in its own
SQLite transaction. Registered normative composition of approval,
freshness and shared reservations remains unsupported.

## Source and setup

| Identity | Value |
| --- | --- |
| Qualified product source | `b3d184e55c4417fe653f55357850a78f2870b612` |
| Qualified wheel SHA-256 | `b2da004446876fd0c8b5db4919d29633b6ccc28e8e2a69b968ce08199653975a` |
| Consumer source | `97da277ac1d74416afa4a321f00445adb7ad395b` |
| Reproducible consumer archive SHA-256 | `31ec4d277c4c7c64a9a7ac3eb9c67a0f1560bb2acc1d3510c6bb0bd2cf86641c` |
| Pinned provider implementation | `sha256:8ec5eb061dfcb94306b747b8587d042ca95a0ddb7ab5943016fe59346e66e802` |
| Trial operator registration pin | `sha256:92008b2921c436214cb881925429ab9475f76b1d79160cdc418544cb1ddfd8bc` |

The starting materials were the M18A provider kit, its public extension
quickstart and the bundled schemas. The trial used a fresh CPython
3.13.9 environment outside the KedgeSpec checkout. The package's
installation record named the checked wheel and Python loaded it from
that environment. The consumer ran from an extracted archive, with
ambient import paths cleared. An import review found public
`case`, `execution.extension`, `sdk` and `serialization` calls.
Agent frameworks, model accounts and production resources were
unnecessary. All fixture roles received newly generated credentials.

The [exercise](../../examples/independent-provider-trial/README.md) gives
commands, tasks, expected observations and feedback collection
instructions. The archive and `TRIAL-SHA256SUMS` are in
`build/m18b-trial`. Recreate it from the consumer source with:

```sh
git archive --format=tar 97da277ac1d74416afa4a321f00445adb7ad395b \
  examples/independent-provider-trial | gzip -n > kedgespec-m18b-allocation-trial.tar.gz
```

## Observed outcomes

Five fresh SQLite runs from the archive passed. Both possible winners
were observed. A separate read-only connection confirmed allocations,
pool versions, approval consumption and duties. The trial also passed
the 16 registered conformance vectors using the qualified native wheel
and the published registered conformance kit.

| Task or fault | Result |
| --- | --- |
| Scope and tenet | The harness found both declared mandates and preferred the priority pool. |
| Invalid per-pool request | Cedar independently denied a five-unit request to the three-unit pool and identified `pool-hard-limit` as a determining policy. |
| Preferred versus admissible | The preferred four-unit request returned `APPROVAL_OUTSTANDING`. The ordinary two-unit alternative committed. |
| Concurrent approved demand | Two four-unit requests competed when five units remained. One committed. The other returned `APP_CAPACITY_EXHAUSTED` and its grant stayed `GRANTED`. |
| Authority, evidence and approval | A different actor credential, an expired signed observation, a stale mandatory digest and a grant for a different operation were refused. |
| Duty-write failure | An injected SQLite failure after approval consumption rolled back the entire write. Direct state comparison confirmed the grant, pool version and capacity were preserved and no receipt existed. |
| Response lost after commit | The provider reopened the database and reconstructed the saved request under its original binding. It returned the exact original receipt and rejected the same operation ID with a different digest. Replay left the effect count unchanged. |
| Verified release | Missing proof, altered proof and another job's valid proof failed. The exact completed-job attestation released four units, satisfied the linked duty and preserved the original receipt. Occupancy fell from six to two. A duplicate release returned `ALREADY_RELEASED`. |

## Composition boundary and SDK friction

| Boundary | What the trial established |
| --- | --- |
| Public methods | `Registry.compile` provides native Cedar authorization. Harness access is available through `RegisteredAction.compilation.write` and `Harness.from_file`. The initial quickstart named the registry and native authorization but left this handoff implicit. |
| Current operation checks | `validate_operation` accepted a well-formed request carrying the old mandatory identity. The provider compared the operation's `mandatory` digest with current `enforcement` and returned `STALE_GOVERNANCE`. |
| Conditional requirements | The Cedar decision for the low-impact allocation still listed the high-impact requirement by selector. `Harness.requirements` over the same verified snapshot established conditional applicability. The provider required the result to agree with the supported approval rule and threshold. |
| Registered receipt lookup | The SDK supplies the operation constructor and validation. This trial retained the exact original request, reconstituted it under the original registered compilation and queried the application's database. A standalone registered operation decoder, an authoritative outcome client and terminal non-commit fencing remain outside this registered SDK profile. |
| Capability representation | Facts can be declared as `target_transaction`. Typed `fresh_evidence` fails coverage, and adding it to qualification fails validation because `requirements[].kind` is restricted to `approval`. |
| Composition registration | The registration contracts require `accounting: none`. Changing that field, even with a matching new operator pin, fails with `stale qualification or incompatible capability bindings`. `Registry.compile` rejects budgets with `unqualified specification profile or accounting model`, including the attempted approval, evidence and reservation combination. |
| Runtime protection | The provider owns actor and issuer enrollment, evidence freshness, resource preconditions, physical accounting, consumption and SQLite commit. The fixture duty has a deadline and verified fulfillment. External escalation delivery and cross-store recovery are outside the fixture. |
| Qualification evidence | The run covers this exact allocator, parameters, transaction and recovery checks. Generalized composition needs a qualification record binding an action, requirement set, provider artifact, common protection boundary, transaction assumptions and original-operation failure and recovery evidence. |

The trial exercised the existing SDK subset and left the stronger
composition unavailable. The public [registered integration guide](../interoperability/registered-execution.md#integrating-a-separate-application)
now documents the verified harness handoff, exact contract values,
conditional applicability, current mandatory identity and recovery.
The concrete errors were useful for identifying missing qualification
but the accounting error groups the profile and budget mismatch into
one diagnostic. The witness error identifies the exact rule and
requirement, `high-impact-allocation/current-pool`.

## Timing and adoption evidence

The fresh environment creation, wheel installation and dependency check
took 0.59 seconds. The first archive run reached registration in 4.68 ms,
compilation in 36.37 ms and the first verified allocation in 59.39 ms
from process entry into the run. These measurements time the prepared
fixture. Operator review, implementation work and reading the guide
were outside the timers. The exercise used 20 distinct public callable
and constructor entry points, including record construction and judgment
serialization. The [raw observations](../qualification/m18b-provider-trial.json)
retain the import audit, individual timings, exact SDK diagnostics and
the first complete run.

The team can hand the archive to a developer with the
[participant feedback template](../../examples/independent-provider-trial/feedback.md).
External recruitment and data collection remain pending. This evidence
comes from a maintainer working in a separate consumer codebase.
