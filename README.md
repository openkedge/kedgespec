# KedgeSpec — Agent Controls as Code

**Terraform for AI agent control.**

**Declare once. Reason consistently. Enforce everywhere.**

Declare what agents may do, what they must check, what they should prefer,
and what must happen after they act. KedgeSpec turns one versioned,
implementation-independent declaration into agent guidance and native
authorization rules. Execution contracts bind supported actions to their
provider's checks and receipts.

[Playground](https://www.openkedge.io/kedgespec/playground) · [Quickstart](#quickstart) · [Read the paper](https://arxiv.org/abs/2612.03493) · [Provider coverage](docs/interoperability/compatibility.md)

[![KedgeSpec live cross-plane compiler routing: one versioned declaration of MAY mandates, MUST/MUST NOT hard policies, SHOULD/SHOULD NOT tenets, and AFTER...MUST obligations compiles through Typed NIR into Skill/Harness, Authorization Gateway (Cedar/OPA), Protected Execution (KedgeFlow NEC), and Obligation Monitor (Temporal/StepObl), with tenets strictly excluded from Cedar (Corollary 3) and receipts linked in the Normative Reasoning Ledger.](docs/assets/cross-plane-compiler-routing.svg)](https://www.openkedge.io/kedgespec/playground)

## Example spec

When a production instance is unhealthy, the SRE agent may restart it or
escalate the incident. A hard policy blocks restarts of `instance-primary`.
When both actions are allowed, the agent should prefer a restart. After a
committed restart, the agent must verify recovery within five minutes.

```yaml
api: kedgespec/v0.8
kind: governance
unit: production-sre
revision: restart-1
actions: [restart_instance, escalate_incident]
facts:
  instance_unhealthy: boolean

mandates:
  - id: remediate-unhealthy
    match:
      principals: sre-agent
      actions: [restart_instance, escalate_incident]
      scopes: production
    when: fact.instance_unhealthy

hard_policies:
  - id: protect-primary
    match: {actions: restart_instance, resources: instance-primary, scopes: production}
    must_not: true

tenets:
  - id: prefer-restart
    prefer: action.type == "restart_instance"
    over: action.type == "escalate_incident"

obligations:
  - id: verify-recovery
    after: {actions: restart_instance, scopes: production}
    outcome: health_verified
    within: 5m
    responsible: actor
    on_violation: escalate
    escalate_to: sre-oncall
```

Save the example as `governance.yaml` and run `kedgespec validate governance.yaml`.
This example illustrates the language. The default stateless workspace cannot
track the recovery duty. For a runnable scenario with matching provider
configuration, see the [local walkthrough](#local-walkthrough-development-build).

## Why cross-plane control?

An agent sees a tool its gateway denies. An approval goes stale while a request
is in flight. A restart times out after the target already changed. Each
plane has a piece of the answer. KedgeSpec gives them a common declaration
and links their decisions and receipts back to the rules that governed them.

Review a change with `kedgespec plan`. Compile the artifacts your providers
understand and inspect coverage gaps before deployment. In a local workspace,
approve the exact plan, apply it, and check which artifacts are active.

## Choose where to start

| Path | First result |
| --- | --- |
| **Observe** | Find a tool the agent can see that native Cedar denies, then inspect the rules and evidence behind the mismatch. [Observe guide](docs/guides/adoption/observe.md) |
| **Compile** | Generate agent guidance, a native Cedar policy and a source map from one declaration. Review how a rule change affects delegated authority. [Compile guide](docs/guides/adoption/compile.md) |
| **Assure** | Require an exact approval for a protected action. Recover the original receipt and duty when the reply is lost. [Local composition walkthrough](examples/compositional-governance/README.md) · [Agent framework guide](docs/guides/adoption/assure.md) |

## Quickstart

The published `0.9.0a2` developer prerelease supports CPython 3.11–3.13.
Download its wheel or source distribution and verify the checksums.
[Release assets](https://github.com/openkedge/kedgespec/releases/tag/v0.9.0a2) · [Release qualification](docs/milestones/18a-public-release.md)

From the directory containing the verified wheel, install the CLI with uv.
[Install uv](https://docs.astral.sh/uv/getting-started/installation/)

```sh
uv tool install --python 3.13 ./kedgespec-0.9.0a2-py3-none-any.whl
```

In a scratch directory, check the installation and plan a starter workspace.

```sh
kedgespec --version
kedgespec doctor
kedgespec init --workspace ./kedgespec-demo
kedgespec plan --workspace ./kedgespec-demo --out ./kedgespec-demo.plan.json
```

Expect `kedgespec 0.9.0a2` and `READY` from `doctor`. Open the plan to see the
proposed Cedar and agent-harness artifacts and the local approval requirement.
The examples bundle runs against the installed package with local fixture data.
[Installation and examples](docs/guides/adoption/README.md) · [Cross-plane SRE walkthrough](examples/cross-plane-sre/README.md) · [Migration guide](docs/guides/upgrade-0.9.md)

Use a pinned source preview or contributor checkout to test development
changes. [Installation options](docs/guides/adoption/README.md#source-preview-and-contributor-installation)

### Local walkthrough (development build)

Use a checkout of this revision with its installed package, or the matching
development wheel and extracted examples bundle. The following commands
require `0.9.0a5.dev1` or later and are separate from the published a2 quickstart.
[Review and policy tests](docs/guides/review-and-test.md) · [0.9.0a5 candidate](docs/releases/0.9.0a5.md)
Run from the directory containing `examples/`.

```sh
kedgespec --version
run=$(mktemp -d)
python examples/agent-controls-as-code/demo.py --out "$run"
kedgespec show "$run/initial.plan.json"
kedgespec show "$run/reconciled.plan.json"
kedgespec plan --workspace "$run/workspace" --format text --detailed-exitcode
```

The disposable fixture approves its own local deployments. It shows a
prohibited tool at preflight, two committed restarts, recovery of a lost
reply and reviewed repair of injected drift. The last command reports
`NO_CHANGES` at generation 4. A clean plan needs no approval.
[Walkthrough and cleanup](examples/agent-controls-as-code/README.md) ·
[Plan results and exit codes](spec/governance-lifecycle.md#workspace-plan-v04)

## What belongs in the declaration?

| Control | Example |
| --- | --- |
| **Mandate** | An SRE agent may restart an unhealthy instance in its delegated scope. |
| **Hard policy** | Customer data must never be deleted by this agent. |
| **Tenet** | Prefer the local restart when both responses are feasible. |
| **Obligation** | Verify service health after a committed restart. |

The typed Normative Intermediate Representation (NIR) captures these controls
independently of the model, framework or provider. A Normative Execution
Contract (NEC) binds a supported action to its provider requirements.
The Normative Reasoning Ledger (NRL) links judgment records to the source
rules, evidence and execution outcomes.
[Reference specification](SPEC.md) · [Compiler contract](spec/compiler.md)

## Provider coverage

[Provider portability](docs/guides/provider-portability.md) covers the allocation adapter, offline package locks and external duty settlement.

[Manage an enrolled KedgeFlow gateway](docs/guides/gateway-lifecycle.md) with a separate PostgreSQL authority observer in the development build. [Team operation](docs/guides/team-operation.md) covers signed approval, restore and drift checks.

- **Authorization and agent integration.** Native Cedar, a restricted OPA
  snapshot profile, and optional OpenAI Agents SDK and LangGraph integrations.
  [Compatibility matrix](docs/interoperability/compatibility.md)
- **Local protected execution.** The isolated restart fixture consumes an
  exact approval and commits a capacity hold, the effect, its receipt, and
  its recovery duty in one SQLite transaction. [Local composition](docs/interoperability/compositional-execution.md)
- **External protected execution.** The `0.9.0a2` baseline qualifies a pinned
  KedgeFlow PostgreSQL reservation leaf in a disposable fixture. Split-store
  composition is unsupported, and independent cross-host qualification is
  pending. Later same-host distributed evidence has its own source revision.
  [0.9.0a2 qualification](docs/milestones/18a-public-release.md) · [Later distributed qualification](docs/milestones/19-distributed-composition.md)

## Paper and evidence

Jun He and Deying Yu (2026), *Agent Control as Code: A Declarative
Specification for Cross-Plane Agent Governance*. The paper introduces the
implementation-independent model and states the assumptions behind its
verification results. [arXiv:2612.03493](https://arxiv.org/abs/2612.03493)

KedgeSpec is the reference implementation of Agent Controls as Code. The
publication freeze identifies the research snapshots and replay evidence
by revision and checksum. [Publication artifacts](docs/milestones/09d-publication-freeze.md) · [Portable conformance](conformance/README.md) · [Release notes](docs/releases/0.9.0a2.md)

[Roadmap](ROADMAP.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Apache 2.0 license](LICENSE)
