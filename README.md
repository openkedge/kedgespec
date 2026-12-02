# KedgeSpec — Agent Controls as Code

**Declare once. Reason consistently. Enforce everywhere.**

KedgeSpec gives teams one place to define what autonomous agents may do, where they must stop, what they should prefer, and what they must follow up on. When teams maintain prompts and gateway policies separately, a change in one can leave the other enforcing yesterday's rules. Versioned declarations give agents, reviewers, and enforcement systems a common governance source.

Agent Controls as Code is the practice of declaring delegated permissions, mandatory controls, discretionary guidance, and follow-up duties in versioned source, then projecting them to the components that reason about or enforce them.

Hard rules protect boundaries such as customer data and disruption budgets. Preferences guide decisions within those boundaries, such as choosing a local restart before a zone failover. An agent can exercise discretion and still meet its obligations.

## Choose a starting point

| Audience | Start here |
| --- | --- |
| Developers | [Choose a quickstart](docs/guides/adoption/README.md), [run a governed agent](docs/guides/adoption/assure.md), [language](spec/language-reference.md), [provider kit](docs/interoperability/README.md) |
| Researchers | [Publication freeze](docs/milestones/09d-publication-freeze.md), [reference specification](SPEC.md), [portable conformance](conformance/README.md), [current profile](docs/milestones/12a-portable-conformance.md), [reproduction](eval/README.md), [claims and evidence](research/claims.md) |
| Platform teams | [Compile and review](docs/guides/adoption/compile.md), [observe existing governance](docs/guides/adoption/observe.md), [lifecycle](spec/governance-lifecycle.md), [deployment boundaries](SECURITY.md), [design-partner guide](docs/guides/design-partner-evaluation.md), [external qualification plan](docs/qualification/external-execution-plan.md) |

## Registered actions and operations

Use the [provider quickstart](examples/extensible-governed-execution/README.md)
to register and invoke a custom action. Use the
[operational quickstart](examples/operational-governance/README.md) to
inspect adoption, review an exact approval and reconcile an uncertain
effect. The [compositional governance walkthrough](examples/compositional-governance/README.md)
exercises operator approval and shared capacity in one local restart.
See the [0.9.0a2 migration notes](docs/guides/upgrade-0.9.md) and
[provider compatibility matrix](docs/interoperability/compatibility.md).

## Try it

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .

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

The authoring format validates into a typed Normative Intermediate Representation (NIR). The reference evaluator uses the same NIR to derive feasibility, authorization, preference, obligation, evidence validity, and execution requirements judgments. Use `validate`, `normalize`, `evaluate`, and `explain` to inspect the reference semantics.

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

`authorize` revalidates a proposal against active native Cedar. `import` and `analyze` compare a restricted Cedar fragment with scoped harness visibility. The [lifecycle example](examples/governance-lifecycle/README.md) runs both workflows. The current deployment profile is co-located and stateless. Production provisioning, remote adoption guarantees, and effect consistency remain future work. [Brownfield profile](spec/brownfield.md)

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

## Developer preview

The `0.8.0a2` preview includes concise YAML, local module locks, restricted OPA snapshot authorization, LangGraph orchestration, and operator commands for inspecting decisions, capacity, and duties.

```sh
python examples/agent-controls-as-code/demo.py --out build/preview
kedgespec budget --workspace build/preview/workspace inspect disruption
kedgespec obligations --workspace build/preview/workspace list --status pending
```

[Developer guide](docs/guides/developer-preview.md) · [Language reference](spec/language-reference.md) · [Release qualification](docs/milestones/09c-preview-qualification.md)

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
