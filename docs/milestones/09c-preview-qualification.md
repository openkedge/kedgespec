# Milestone 9C developer preview qualification

KedgeSpec `0.8.0a2` is a local developer preview candidate. The [flagship](../../examples/agent-controls-as-code/README.md) exercises authoring, module locks, compiled harness and gateway projections, exact plan approval, contested capacity, protected restart, duties, typed explanations, changed governance and reconciliation. The installed CLI reports the release version.

## Build and install

```sh
python -m pip install build==1.6.1 setuptools==84.1.0
python tools/prepare_release.py --no-isolation --output build/release
(cd build/release && shasum -a 256 -c SHA256SUMS)
```

The builder assembles the wheel, source distribution, example bundle, reference specification with independent runner, and research artifact. The release manifest records the checkout identity, source date, file sizes and digests. The wheel contains packaged schemas. The sdist includes examples and portable conformance source. The research archive includes the retained evidence and harness, which reproduce against an exact implementation from full Git history.

A clean wheel environment on CPython 3.13.9 installed both optional extras, passed 122 tests with no skips, exercised native Cedar 4.12.2, OPA 1.23.0 and LangGraph 1.2.24, and passed all 11 portable CORE vectors. The installed flagship produced two durable duties and repaired a drifted deployment. An independent clean environment verified the CLI and schema validation from a wheel rebuilt from the sdist. [Qualification inventory](../qualification/dependencies), [Security review](../qualification/security-review.md)

## Matched coordination timings

A separate historical M7 benchmark runs 12 paired two-client bursts under the same SQLite durability and contention settings. The median coordination-only transaction was 2.000 ms for native KedgeSpec and 1.511 ms for independent SQLite with 24 attempted reservations each. Native end-to-end median latency was 111.111 ms for commits and 86.588 ms for refused operations, with 12 of each. Native end-to-end timing covers binding, reservation, evidence and receipt. The independent benchmark implements occupancy coordination. The exclusive coordination paths both include connection, SQLite lock acquisition and durability. The native path also records exact reservation terms and principal ceilings. [Benchmark](../../eval/coordination_benchmark.py), [Raw samples and tails](../qualification/matched-coordination.json)

The historical replay wrapper supplies the missing schema package layout without editing the Revision 4 scripts. A disposable clone completed the archived run, including its 30 conformance tests. The corrected runner validates JSON result shape before regenerating publication tables. Further evidence covers subprocess interruption after inspecting a receipt and before releasing capacity, and ten additional E4 graph fixtures for contradicted evidence and mandatory policy changes. [Historical replay](../../eval/README.md#historical-replay-and-supplemental-performance), [Subprocess traces](../qualification/supplemental-restarts.json), [E4 perturbations](../qualification/supplemental-e4.json)

## CI and profile boundaries

| Category | Evidence |
| --- | --- |
| Product | The candidate passed 122 tests on CPython 3.13.9. CPython 3.11.15 and 3.12.13 each ran 122 tests with two optional native tests skipped. GitHub CI passed at the audited baseline on CPython 3.11–3.13. |
| Native providers | Actual local Cedar, OPA and LangGraph ran. OPA is bounded Boolean snapshot authorization with no integration into existing plan/apply adoption. |
| Research | The historical M7 pin reproduced from the committed M9A harness in a fresh local checkout. The research bundle retains the historical implementation and results. |
| Specification | Portable CORE passed locally. Other profiles have bounded product fixtures and independent vectors for future adapters. |
| Packaging | Local wheel, sdist and evidence bundles built and were checksum-verified. |
| External execution | Historical pinned disposable KedgeFlow SQL success. Candidate remote provider qualification awaits approved execution and independent observation. |

GitHub has no run for these local commits. The release package is prepared for review. Independent onboarding and production evaluation remain pending. [Product, native and packaging jobs](../../.github/workflows/ci.yml), [Research workflow](../../.github/workflows/research-artifacts.yml), [Specification workflow](../../.github/workflows/specification-conformance.yml), [Design-partner protocol](../guides/design-partner-evaluation.md), [External execution plan](../qualification/external-execution-plan.md)
