# Milestones 6–8 release qualification

## Summary and architecture

The KedgeSpec 0.8.0-alpha.1 developer preview builds on the reviewed M5 baseline `d51669c698af6f12b475643349204a1e345716fd`. One concise YAML declaration and its pinned modules lower into canonical NIR. The capability compiler projects advisory reasoning, independently evaluated mandatory policy and scoped execution requirements. The reference SQLite target owns budget, receipt and duty transitions. A separate reasoning index relates immutable authoritative records and derives current usability. Operator configuration, pinned provider executables and stores remain explicit dependencies.

| Milestone | Completion and scope |
| --- | --- |
| M6 `d995a15c66c793a927353f0fd4c755c2c110ebea` | Local concurrent occupancy, child ceilings, protected accounting, approved budget changes and durable duties. Windowed and cumulative accounting and remote aggregate effects remain unsupported. |
| M7 `71354dcd9dbb02baf83ca2a380659f16d7b926f8` | Scoped ledger, typed alternatives, integrity and disclosure, native record correlation, reuse and counterfactuals. Dependency completeness is bounded to recorded supports and the trusted intake and view. |
| M8 | Authoring, dependency locks, source maps, local/lifecycle CLI, native OPA and LangGraph, conformance tooling, flagship and alpha distributions. OPA covers Boolean snapshot authorization. Local activation remains tied to Cedar and the harness. |

[Aggregate specification](../../spec/aggregate-governance.md) · [Reasoning specification](../../spec/shared-reasoning.md) · [Language and modules](../../spec/language-reference.md) · [Provider development](../../spec/provider-development.md)

## Reproduce the demonstrations

```sh
python examples/multi-agent-governance/demo.py
python examples/shared-normative-reasoning/demo.py
python examples/agent-controls-as-code/demo.py --out build/preview
kedgespec budget --workspace build/preview/workspace inspect disruption
kedgespec obligations --workspace build/preview/workspace list --status pending
kedgespec drift --workspace build/preview/workspace
kedgespec opa examples/native-authorization/governance.yaml --binary /path/to/opa --case examples/native-authorization/case.json
python examples/agent-controls-as-code/langgraph_demo.py
```

The integrated run receives one large hold from three agents and two authoritative refusals. The smaller alternate and original operation commit through SQLite and create two duties. The lost response resolves through the original receipt. A tenet revision invalidates preference support, an approved revision expands the budget from five to six, and a verified redeployment restores synchronization after injected drift. The OPA case returns `AUTHORIZED_AT_SNAPSHOT` with attributable source rules. The LangGraph graph produces one protected commit and one capacity refusal using its deterministic candidates.

## Verification and evaluation

M5 started from 94 passing tests and five examples. M6 passed 102 tests and six examples, and M7 passed 111 tests and seven examples, each across Python 3.11.15, 3.12.13 and 3.13.9. The final preview discovers 120 tests and runs eight core examples across the same versions. Python 3.11.15 and 3.12.13 passed 118 tests each and skipped the two missing optional integrations. Python 3.13.9 passed all 120 tests with OPA 1.23.0 and LangGraph 1.2.24 installed. Missing optional engines skip their cases only in the base suite. The native CI job turns missing prerequisites into failures. Native Cedar stays pinned to cedarpy 4.12.2. Release verification ran on Darwin 25.5.0, arm64. [Previously qualified pinned KedgeFlow run](https://github.com/openkedge/kedgespec/actions/runs/46504648464)

[Evaluation data](../qualification/preview-evaluation.json) and the [benchmark guide](../../benchmarks/README.md) give exact counts, denominators, timings, seed and scope. The modeled comparison saw six shared-capacity violations in 12 waves under the unified stateless configuration and zero with coordinated occupancy. The separate local experiment exercised eight durable protected commits and found zero duplicate effects, incorrect releases, missing duties or stale reuse in its tested cases. It also measured native Cedar latency, planning, compilation, concurrent reservation, protected commit, reasoning lookup, revalidation and monitoring. The scope is deterministic single-host reference workloads. [Bounded model and open proof obligations](../../research/README.md)

## Preview status

The locally built wheel installed into all three tested Python environments. The source distribution independently rebuilt a wheel with `pip wheel --no-deps --no-build-isolation`. Build both distributions with `python -m build`. The reference matrix, native preview and installed package workflows are configured for the next CI run. Use the [quickstart](../guides/developer-preview.md) for installed CLI smoke tests, source migration and supported operations. Existing v0.1–v0.5 declarations and execution records retain their original meanings. New source mixes supporting budget and duty declarations through v0.6, typed reasoning through v0.7, and YAML lowering through the v0.8 frontend. Legacy artifacts can still be rebuilt through their versioned profiles. The continued M5 SQL fixture qualification covers its pinned single-resource action. The preview's aggregate coordination, reasoning intake, host clocks and authorizations use the documented reference trust boundaries. [Security review](../../SECURITY.md)

For M9, prioritize independent reproduction of safety and autonomy results, design-partner onboarding, and one verified external deployment under explicitly approved credentials and custody. Defer broader runtime and module abstractions until developers have exercised these profiles.
