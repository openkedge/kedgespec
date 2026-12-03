# KedgeSpec — Agent Controls as Code

**Declare once. Reason consistently. Enforce everywhere.**

An agent can see a restart tool that its gateway denies. A policy change can
update a gateway while the agent still follows yesterday's guidance. A tool
call can time out after the target has already changed. KedgeSpec helps teams
compare existing controls, review one versioned governance declaration, and
recover the actual effect of a protected operation.

Agent Controls as Code puts delegated permissions, mandatory safeguards,
preferences and follow-up duties in versioned source. For example, you can
delegate a restart of an unhealthy instance, cap concurrent disruptions,
prefer a local restart and require a health check after commitment.

## Choose an adoption path

| Path | What you can do |
| --- | --- |
| [Observe existing governance](docs/guides/adoption/observe.md) | Compare tools exposed to an agent with decisions made by native Cedar and inspect the evidence for a discrepancy. |
| [Compile one normative declaration](docs/guides/adoption/compile.md) | Generate Cedar authorization and harness guidance, review rule changes, and identify unsupported requirements before deployment. |
| [Assure protected execution](docs/guides/adoption/assure.md) | Run a governed tool call, enforce current requirements at the target, and retrieve the original receipt and duty after a lost response. |

Start with the [artifact installation guide](docs/guides/adoption/README.md).
The `0.9.0a2` developer prerelease targets CPython 3.11–3.13. Core examples
run locally without a model or production credentials. OpenAI Agents SDK
and LangGraph are optional. The [compatibility matrix](docs/interoperability/compatibility.md)
identifies each qualified enforcement boundary.

## Registered actions and operations

Use the [provider quickstart](examples/extensible-governed-execution/README.md)
to register and invoke a custom action. Use the
[operational quickstart](examples/operational-governance/README.md) to
inspect adoption, review an exact approval and reconcile an uncertain
effect. The [compositional governance walkthrough](examples/compositional-governance/README.md)
exercises operator approval and shared capacity in one local restart.
See the [0.9.0a2 migration notes](docs/guides/upgrade-0.9.md) and
[provider compatibility matrix](docs/interoperability/compatibility.md).

## Inspect a snapshot decision

After installing the package and extracting the [examples bundle](docs/guides/adoption/README.md#install),
run these commands from the bundle root.

```sh
kedgespec validate examples/autonomous-sre/governance.yaml
kedgespec normalize examples/autonomous-sre/governance.yaml > normalized.json
kedgespec evaluate examples/autonomous-sre/governance.yaml examples/autonomous-sre/restart.yaml > judgments.json
kedgespec explain judgments.json
python examples/autonomous-sre/demo.py
```

A minimal policy delegates a restart only when a snapshot reports that the production instance is unhealthy.

```yaml
version: "0.1"
revision: starter
facts:
  unhealthy: boolean
mandates:
  - id: restart-unhealthy
    modality: MAY
    selector:
      principals: [sre-agent]
      actions: [restart_instance]
      resources: ["*"]
      scopes: [production]
    when: {op: fact, name: unhealthy}
hard_policies: []
tenets: []
obligations: []
```

The full SRE example also caps concurrent disruptions at five and requires health verification within five minutes of a committed restart. Here are selected lines from its feasibility explanation.

```text
feasibility FEASIBLE_AT_SNAPSHOT [FORMAL_REFERENCE]
  An applicable mandate delegates the action and the applicable hard constraints are satisfied.
  Rule disruption-budget
  Rule restart-unhealthy
  Evidence obs-42/budget-42
  Evidence obs-42/health-42
  Outstanding reservation disruption-budget/reserve-disruption — Reserve the action's disruption units from the authoritative shared pool.
  Outstanding fresh_evidence restart-unhealthy/recheck-health — Confirm the instance is still unhealthy immediately before the restart.
```

The report also identifies the governance revision and digest, observation status, issuer, temporal scope, and judgment dependencies. A snapshot result can be favorable while an authoritative reservation or fresh check is still required. Missing health or budget observations yield `UNDETERMINED` for the demonstrated restart.

## Reference semantics

The authoring format validates into a typed Normative Intermediate Representation
(NIR). The reference evaluator derives feasibility, authorization, preference,
obligation, evidence validity, and execution requirements judgments. A Normative
Execution Contract (NEC) binds a protected action to its inputs and provider
requirements. The normative reasoning layer (NRL) uses a ledger to record
judgments, dependencies and historical outcomes. Use `validate`, `normalize`, `evaluate`,
and `explain` to inspect the results.

- Mandates (`MAY`) delegate scoped actions. Hard policies (`MUST`, `MUST_NOT`) apply default denial and give applicable prohibitions precedence.
- Tenets (`SHOULD`, `SHOULD_NOT`) express conditional pairwise preferences, exceptions, and optional advisory guidance. Conflicting tenets produce a conflict judgment.
- Obligations track duties on committed traces and distinguish pending, satisfied, and violated duties.
- Normalization produces reproducible canonical JSON and an artifact digest. Provider manifests and mock probes make capability gaps visible.

## Cross-plane compiler

Compile one declaration into a structured harness bundle, advisory agent guidance, and a native Cedar policy set.

```sh
kedgespec compile examples/cross-plane-sre/governance.yaml \
  --providers examples/cross-plane-sre/providers.yaml --out build/cross-plane
python examples/cross-plane-sre/demo.py --out build/cross-plane-demo
kedgespec explain build/cross-plane-demo/reasoning.json
```

The harness reports a preference for local restart. Cedar independently permits the admissible zone failover, denies customer-data deletion, and rejects incomplete mandatory bindings. The demo records both planes' source rules and evidence digests and compares a tenet change with a hard-policy change.

Use `kedgespec plan OLD NEW --providers CONFIG` to compare structural changes and generated artifact digests. A successful build indicates the declared rules fit the stateless profile. The original SRE example's shared reservations and durable obligations exceed that profile, so compilation emits analysis artifacts and exits 3. Evidence in this stateless profile is caller-supplied. Dedicated effect and aggregate profiles cover the bounded local deployment described below. [Compiler contract](spec/compiler.md) · [Evidence migration](spec/evidence-identity.md) · [Profile boundaries](spec/non-goals.md)

## Local governance lifecycle

Use a workspace to plan approved changes and observe the active Cedar and harness artifacts. Initialize a fresh workspace, then put the desired declaration at its configured source path.

```sh
kedgespec init --workspace ./sre-workspace
cp examples/cross-plane-sre/governance.yaml ./sre-workspace/governance.yaml
kedgespec validate ./sre-workspace/governance.yaml
kedgespec plan --workspace ./sre-workspace --out governance.plan.json
# Set REVIEWED_PLAN_ID to the full ID after reviewing the plan.
kedgespec approve governance.plan.json --workspace ./sre-workspace --plan-id "$REVIEWED_PLAN_ID"
kedgespec apply governance.plan.json --workspace ./sre-workspace
kedgespec refresh --workspace ./sre-workspace
kedgespec drift --workspace ./sre-workspace
kedgespec records --workspace ./sre-workspace > lifecycle-records.json
kedgespec explain lifecycle-records.json
```

The plan identifies the compiled artifacts and expected generation, so a newer deployment or changed observations invalidate an older plan. Approval belongs to the exact reviewed ID. Apply stages both projections, switches a single local pointer, and verifies the actual consumers. If observed bytes change, refresh records the new observation separately from the last verified deployment. [Lifecycle and recovery](spec/governance-lifecycle.md)

`authorize` revalidates a proposal against active native Cedar. `import` and `analyze` compare a restricted Cedar fragment with scoped harness visibility. The [lifecycle example](examples/governance-lifecycle/README.md) runs both workflows. Local activation manages co-located Cedar and harness artifacts. The protected restart provider supplies a separate local effect boundary. Cross-host activation and adoption remain pending. [Brownfield profile](spec/brownfield.md)

## Protected execution

The v0.4 compiler can derive a Normative Execution Contract for a bounded restart action. The harness proposes and native Cedar evaluates mandatory conditions. The local effect provider then rechecks current governance, actor authority, exact operation binding, authenticated health freshness and the resource version inside its protected transaction. A committed restart changes the isolated SQLite resource and produces a durable receipt.

```sh
python examples/governed-execution/demo.py --out build/governed-execution-demo
kedgespec explain build/governed-execution-demo/reasoning.json
```

The optional execution profile emits `READY_FOR_EFFECT_ADMISSION` only for the supported local requirements. Stateless compilation retains its own readiness result. The KedgeFlow bridge is pinned and tested against upstream wire fixtures. Qualification of a protected KedgeFlow restart remains open. [Execution contract](spec/execution-contract.md) · [Admission boundary](spec/admission-semantics.md) · [KedgeFlow compatibility](docs/kedgeflow-compatibility.md)

## Portable execution profiles

The v0.5 profile compiles `postgres.reservation.set.v1@1.0` for a bounded KedgeFlow deployment. The compiler emits a portable action descriptor, a source-bound NEC, and a separate provider binding with native Cedar and evidence registration. Static compatibility, disposable integration qualification, and observed external adoption have distinct evidence. [Portable execution](spec/portable-execution.md) · [Protected reservation example](examples/external-protected-reservation/README.md) · [Disposable workflow](.github/workflows/kedgeflow-qualification.yml)

## Aggregate governance

Declare shared occupancy budgets and delegated ceilings once, then enforce holds, protected commits and post-effect duties in one workspace. The multi-agent example exercises concurrency, discarded replies, deadline recovery and an authority-preserving tenet update.

```sh
python examples/multi-agent-governance/demo.py --out build/multi-agent
```

[Aggregate semantics](spec/aggregate-governance.md) · [M6 verification](docs/milestones/06-aggregate-governance.md)

## Shared reasoning

The reasoning ledger correlates reference, provider and execution records. It tracks the conditions under which past judgments remain usable, preserves historical effects and provides scoped explanations.

```sh
python examples/shared-normative-reasoning/demo.py --out build/shared-reasoning
```

[Reasoning contract](spec/shared-reasoning.md) · [M7 verification](docs/milestones/07-shared-reasoning.md)

## Release and research

See the [0.9.0a2 release notes](docs/releases/0.9.0a2.md) and
[release qualification](docs/milestones/18a-public-release.md).
The [reference specification](SPEC.md) and [portable conformance kits](conformance/README.md)
describe the implemented profiles. The [publication freeze](docs/milestones/09d-publication-freeze.md)
identifies separate historical implementations, experiments and replay evidence.

## Repository guide

| Path | Contents |
| --- | --- |
| `spec/` | Charter, formal semantics, assurance, and provider contract |
| `schemas/` | Versioned NIR, case, judgment, provider, harness and compilation schemas |
| `src/kedgespec/` | Typed records, reference evaluator, compiler, adapters, SDK, and CLI |
| `examples/` | Reference SRE scenarios and native Cedar cross-plane demonstration |
| `tests/` | Reference, native Cedar, lifecycle, protected execution, and KedgeFlow wire tests |
| `docs/decisions/` | Architecture decision records |
| `.github/workflows/` | CI conformance and example runs |

Run the suite with `python -m unittest discover -s tests -v`. See the project charter, definitions and proof agenda. [Charter](spec/charter.md) · [Normative semantics](spec/normative-semantics.md) · [Assurance model](spec/assurance-model.md) · [Roadmap](ROADMAP.md)

KedgeSpec is an independent OpenKedge project licensed under Apache 2.0. [License](LICENSE) · [Contributing](CONTRIBUTING.md)
