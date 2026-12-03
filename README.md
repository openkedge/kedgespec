# KedgeSpec · Agent Controls as Code

**Terraform for AI agent control.**

Declare what agents may do, what they must check, what they should prefer,
and what must happen after they act. KedgeSpec turns one versioned,
implementation-independent declaration into agent guidance and native
authorization rules. Execution contracts bind supported actions to their
provider's checks and receipts.

[Quickstart](#quickstart) · [Read the paper](https://arxiv.org/abs/2612.03493) · [Provider coverage](docs/interoperability/compatibility.md)

[![A versioned control declaration feeds planning and compilation. Supported provider projections reach agent reasoning, authorization, coordination, and protected execution. Linked decisions, receipts, and duties provide operational evidence.](docs/assets/cross-plane-governance.svg)](docs/assets/cross-plane-governance.svg)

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

Install the `0.9.0a2` CLI with uv. This builds a pinned GitHub revision in
an isolated Python 3.13 environment. [Install uv](https://docs.astral.sh/uv/getting-started/installation/)

```sh
uv tool install --python 3.13 "kedgespec @ https://github.com/openkedge/kedgespec/archive/999458332fe0af330d4d258a235d06e0de65c8c6.tar.gz"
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
For a worked SRE example with fixture data, use the source checkout.
[Installation and examples](docs/guides/adoption/README.md) · [Cross-plane SRE walkthrough](examples/cross-plane-sre/README.md) · [Migration guide](docs/guides/upgrade-0.9.md)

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
Judgment records connect the source rules, evidence and execution outcomes.
[Reference specification](SPEC.md) · [Compiler contract](spec/compiler.md)

## Provider coverage

- **Authorization and agent integration.** Native Cedar, a restricted OPA
  snapshot profile, and optional OpenAI Agents SDK and LangGraph integrations.
  [Compatibility matrix](docs/interoperability/compatibility.md)
- **Local protected execution.** The isolated restart fixture consumes an
  exact approval and commits a capacity hold, the effect, its receipt, and
  its recovery duty in one SQLite transaction. [Local composition](docs/interoperability/compositional-execution.md)
- **External protected execution.** A pinned KedgeFlow PostgreSQL forward
  reservation was qualified in a disposable same-host fixture with
  target-acknowledged revocation, original-attempt recovery, and durable duty
  creation. Independent cross-host qualification, shared witness consumption,
  and shared external accounting remain open. [Distributed qualification](docs/milestones/19-distributed-composition.md)

## Paper and evidence

Jun He and Deying Yu (2026), *Agent Control as Code: A Declarative
Specification for Cross-Plane Agent Governance*. The paper introduces the
implementation-independent model and states the assumptions behind its
verification results. [arXiv:2612.03493](https://arxiv.org/abs/2612.03493)

KedgeSpec is the reference implementation of Agent Controls as Code. The
publication freeze identifies the research snapshots and replay evidence
by revision and checksum. [Publication artifacts](docs/milestones/09d-publication-freeze.md) · [Portable conformance](conformance/README.md) · [Release notes](docs/releases/0.9.0a2.md)

[Roadmap](ROADMAP.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Apache 2.0 license](LICENSE)
