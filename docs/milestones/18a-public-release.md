# M18A | First public developer prerelease

**READY_FOR_PUBLIC_PRERELEASE**

KedgeSpec `0.9.0a2` is a developer prerelease of the reference
implementation of Agent Controls as Code. The candidate has passed all
eight required hosted workflows, reproducibility checks and installation
tests. Publication is a separate, explicitly approved maintainer action.
[Release notes](../releases/0.9.0a2.md) · [Publication commands](../releases/publishing.md)

## Exact release source

| Identity | Commit |
| --- | --- |
| Reviewed product source and intended `v0.9.0a2` tag target | `b3d184e55c4417fe653f55357850a78f2870b612` |
| Prior M17 artifact source, superseded by this candidate | `0caa9bce8463dd6000306bf1774bdf8a953ab41c` |
| M18A release tooling, documentation and assembly control | `092e12180f9ade8159b03635ad2ca260bd49f81d` |
| Disposable KedgeFlow checkout | `abfe6a403f6bad56c49637b71c64d4ef64d6b69c` |

The release was rebuilt from two clean, detached checkouts of the reviewed
product source. Each build used the source commit's timestamp and the same
pinned toolchain. All eleven resulting files, including the product manifest
and its checksum list, matched byte for byte. The rebuild replaces the
prior M17 archives. The public manifest records the separate M18A control
commit for the current install guide, release notes and packaging checks.
The control commit is available locally in `build/m18a-release-control.bundle`.
The intended tag points to the exact commit used to build the distributions.

## Required hosted checks

GitHub's current run and job conclusions were retrieved directly from
the Actions API by exact push head SHA on December 4, 2026.
Every run below reported `completed` and `success` on
`b3d184e55c4417fe653f55357850a78f2870b612`. All 19 jobs in the eight
runs succeeded on attempt 1. The public candidate includes
`ci-gates.json` with workflow paths, job results and canonical URLs.

| Gate | Jobs | Actual result |
| --- | ---: | --- |
| Reference conformance | 5 | [Passed](https://github.com/openkedge/kedgespec/actions/runs/46995464170) |
| Portable specification conformance | 5 | [Passed](https://github.com/openkedge/kedgespec/actions/runs/46995464276) |
| Normative interchange | 2 | [Passed](https://github.com/openkedge/kedgespec/actions/runs/46995464669) |
| Cross-framework governed tools | 1 | [Passed](https://github.com/openkedge/kedgespec/actions/runs/46995464132) |
| Qualified reference execution | 1 | [Passed](https://github.com/openkedge/kedgespec/actions/runs/46995464395) |
| Operational governance | 3 | [Passed](https://github.com/openkedge/kedgespec/actions/runs/46995464461) |
| Formal verification | 1 | [Passed](https://github.com/openkedge/kedgespec/actions/runs/46995464272) |
| Disposable KedgeFlow qualification | 1 | [Passed](https://github.com/openkedge/kedgespec/actions/runs/46995464500) |

The preparatory release workflow passed actionlint 1.7.7. Its local
equivalents built, installed and assembled this candidate. The updated
workflow awaits a hosted dispatch. It uploads a verified Actions artifact
with read-only repository permissions. GitHub and PyPI publication each
require explicit maintainer approval. [M18A workflow](../../.github/workflows/public-prerelease.yml)

Local checks confirmed that a missing Assure report or an altered wheel
prevents candidate assembly.

## Artifact identity and contents

The local candidate is in `build/m18a-verified-candidate`. The
`public-release-manifest.json` file names the product and control
revisions, intended tag, verification records and attached asset
digests. `PUBLIC-SHA256SUMS` covers the candidate and evidence files.
Its own SHA-256 is
`f9aabeee3cdee7335ce42b81291d82c2ed97e1c98473a12b9ca68dd52e39baca`.
`SHA256SUMS` covers the underlying product build.

| Distribution | SHA-256 |
| --- | --- |
| `kedgespec-0.9.0a2-py3-none-any.whl` | `b2da004446876fd0c8b5db4919d29633b6ccc28e8e2a69b968ce08199653975a` |
| `kedgespec-0.9.0a2.tar.gz` | `2f7fed9345dd8ec3886216a24a56c155023e7500e2783a10de51b0223d7f4884` |

The reproducible build used CPython 3.13.12 on macOS arm64, pip 26.3, build 1.6.1,
setuptools 84.1.0, wheel 0.48.0, packaging 26.4 and pyproject-hooks
1.3.3. `dependencies.json` records the platform, build pins, declared
dependencies and integration capabilities. The installation reports
record resolved core and optional runtime versions. The wheel and
source metadata identify package version `0.9.0a2`, the Python
requirement, and core and optional requirements matching the source.
Both distributions passed strict Twine 6.2.0 metadata validation.

The audit matched 48 packaged schemas byte for byte against the exact
checkout, source archive and reference bundle. It verified the provider
SDK, SDK documentation, example bundle, local deployment bundle, the
legacy and current portable kits, the registered-action kit, the
`acac-spec/0.8-draft` reference and the installation and migration
materials. The reference specification, research references, released
code and release controls have separately visible identities.
[Compatibility matrix](../interoperability/compatibility.md) · [Migration guide](../guides/upgrade-0.9.md)

## Installation from public artifacts

| Interpreter | Wheel core | Wheel Assure | Source core | Source Assure |
| --- | --- | --- | --- | --- |
| CPython 3.11.15 | Passed | Passed | Passed | Passed |
| CPython 3.12.13 | Passed | Passed | Passed | Passed |
| CPython 3.13.9 | Passed | Passed | Passed | Passed |

All six disposable environments reported `kedgespec 0.9.0a2` and passed
dependency checks. They ran the core examples from the extracted examples
bundle before installing any framework extras. Each then exercised
both the native OpenAI Agents SDK and LangGraph Assure paths using
deterministic local models. The candidate contains twelve JSON reports with
the exact distribution digest and resolved dependencies.

| Exercise | Expected and observed result |
| --- | --- |
| Observe | `AUTHORITY_DRIFT`. Native Cedar denies a visible tool. |
| Compile | `READY_FOR_EFFECT_ADMISSION`. A changed prohibition produces a `WITNESSED` contraction. |
| Assure | `RESERVATION_INELIGIBLE` and a `COMMITTED` alternative. One target restart per framework and one pending SDK duty. |
| Custom provider | `REQUIREMENT_OUTSTANDING` before approval. `HISTORICAL_RESULT` after lost acknowledgment. Target version 1. |
| Compositional governance | `QUALIFIED_ATOMIC_COMPOSITION`, one winning hold, revoked approval refused and two independently observed restarts. |

The exact artifact-based commands and expected output are also in the
candidate's `INSTALL.md`. A source checkout, paid inference and production
credentials are unnecessary for these runs. [Installation guide](../guides/adoption/README.md)

## Research integrity and scope

The frozen verifier replayed evidence at
`0fed0b8731ba176b49dc7684e24e3f224c323ca7`. It verified all 720
historical model episodes, the sensitivity manifest, four byte-identical
tables, and the retained independent Linux run at
`09e54e5f36b4f953f26c6844dca3975226008a2b` including E3 and E6
invariants. The reference checker verified 71 immutable Revision 7.1
references and attributed the Revision 8 inputs. The archived research and
specification checksums passed. The committed research and specification
paths match the approved source. The workspace already contained staged
edits in `eval/` and `SPEC.md`. The isolated verification and build used
clean checkouts. The evaluated `0.8.0a4` and historical `0.8.0a3`
implementations retain their original identities.
[Publication freeze](09d-publication-freeze.md) · [Revision 7.1 attribution](09d-revision-7.1-addendum.md)

The supported composition is the opt-in local SQLite restart. The
KedgeFlow result covers the pinned PostgreSQL reservation leaf in a
disposable environment. Split-store composition is unsupported.
Cross-host qualification remains `BLOCKED_REMOTE_ENVIRONMENT`.
Independent adoption is pending. [M17 assurance boundaries](17-compositional-execution.md)
