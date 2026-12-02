# M12 | Interoperability and developer release

KedgeSpec `0.8.0a5` is a local developer release candidate. The reviewed
baseline was `1481a34bd14da48286c1586c65df83eee69d346c`. The source commit
for the built candidate is recorded as `source_commit` in its release
manifest. The implementation is split across
[M12A](12a-portable-conformance.md), [M12B](12b-normative-interoperability.md),
[M12C](12c-agent-framework-integration.md), and this release commit.

## Specification, coverage, and trust

The current draft is `acac-spec/0.8-draft`. Legacy portability remains
`acac-portable/0.1`. The successor is `acac-portable/0.2` with
`acac-conformance/2`. Across its 65 portable vectors, KedgeSpec passed
38 with 27 unclaimed and the independent Node implementation passed 48
with 17 unclaimed. The [traceability table](../../conformance/current/requirements.json)
maps requirements, tests, allowed variation and verification gaps. Pure
and stateful portable results have a separate assurance category from
[operational qualification](../../conformance/current/operational.json).

The [normative exchange contract](../interoperability/normative-decisions.md)
uses the existing `acac-interchange/1` envelope for records and
`acac-decisions/1` for correlated request and reply messages. The
independent Node client successfully negotiated and interpreted typed
Python decisions. A valid record is attributed and unverified. A relying
party still needs issuer and type enrollment, exact scope and binding
checks, evidence verification, temporal applicability, replay control,
and disclosure policy. The local exchange service supports advisory
decisions and returns unsupported for independent authorization.

## Native results and adoption

The shared declaration drove native SDK and LangGraph invocation through
Cedar and the protected SQLite restart profile. Each framework refused
the prohibited operation, committed one admissible preference deviation,
and persisted a duty. The SDK also exercised typed argument rejection,
evidence and approval gates, stale governance, reservation exhaustion,
replanning, duplicate calls and lost acknowledgment reconciliation. The
[fixture report](12c-agent-framework-integration.md) gives exact outcome
codes. The [compatibility matrix](../interoperability/compatibility.md) and
[inventory](../interoperability/integrations.json) distinguish static,
tested and operationally qualified roles.

The Node adapter is implemented independently within the project. No
third-party implementation or independent adopter was assessed.
Unsupported profiles include general-purpose remote exchange authority,
exact-action mandatory approval at the SQLite target, remote arbitrary
effect domains, and cross-host fault isolation. Abstract preservation,
aggregate, and reuse claims have the boundaries recorded in the vector
report. Neither framework fixture used live model inference.

The reviewed baseline passed 175 local tests. The M12 framework gate
passed all 181 product tests in the pinned native environment, including
the four interchange and two real framework regression tests. The
reference and independent legacy portable checks retained their original
profile. Product regressions, legacy portability, current portability,
the independent implementation, native providers, cross-framework
invocations, interchange, packaging, frozen research and external
qualification run under separate CI jobs or workflows.

## Candidate artifacts

```sh
python -m pip install build==1.6.1 setuptools==84.1.0 wheel==0.48.0
python tools/prepare_release.py --no-isolation --output build/m12-release
cd build/m12-release
shasum -a 256 -c SHA256SUMS
```

The build produces the wheel, source distribution, provider kit,
legacy and current conformance vectors, example bundle, reference
specification bundle, dependency inventory, release manifest and SHA-256
checksums. The manifest attests a clean source commit. The package
workflow independently installs the wheel and source distribution,
checks CLI discovery and validation, and runs the flagship against the
installed wheel. The evolving product distribution links to the
[publication freeze](09d-publication-freeze.md). The
[Revision 7.1 addendum](09d-revision-7.1-addendum.md) records its separately
executed E6 driver and the full reporting blocker.

## External qualification and next milestone

The exact [disposable SQL workflow](https://github.com/openkedge/kedgespec/actions/runs/46805996770)
succeeded on baseline `1481a34bd14da48286c1586c65df83eee69d346c`.
Artifact `15568857723` identifies the output. The qualified
`KF-POSTGRES-LEAF-0.1-draft` profile was the registered conditional
PostgreSQL reservation leaf at KedgeFlow
`abfe6a403f6bad56c49637b71c64d4ef64d6b69c`, with PostgreSQL 18.3 and
etcd 3.6.5. It exercised the generated policy, native control,
protected attempt, conditional mutation and original-attempt outcome
query on disposable infrastructure. That workflow was executed at the
baseline. The release candidate's KedgeFlow workflow remains unexecuted.

The M10 operating status is `BLOCKED_REMOTE_ENVIRONMENT`. Upstream
operational requirements remain a stronger target-side revocation
barrier, shared multi-witness consumption, effect-to-obligation
continuity, distributed aggregate coordination, all-writer mediation,
and cross-host clock qualification. KedgeFlow and Cura were outside the
changes in this milestone.

The next milestone is a scoped adoption pilot with an independently
implemented provider. Use the [provider onboarding kit](../interoperability/README.md)
and [proposed specification process](../interoperability/standards-process.md)
to record compatibility feedback, evidence and gaps before making any
broader operational claim.
