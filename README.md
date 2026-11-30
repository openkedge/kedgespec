# KedgeSpec

**Declare once. Reason consistently. Enforce everywhere.**

KedgeSpec gives teams one place to define what autonomous agents may do, where they must stop, what they should prefer, and what they must follow up on. When teams maintain prompts and gateway policies separately, a change in one can leave the other enforcing yesterday's rules. Versioned declarations give agents, reviewers, and enforcement systems a common governance source.

Hard rules protect boundaries such as customer data and disruption budgets. Preferences guide decisions within those boundaries, such as choosing a local restart before a zone failover. An agent can exercise discretion and still meet its obligations.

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

## Milestone 1

The authoring format validates into a typed Normative Intermediate Representation (NIR). The reference evaluator uses the same NIR to derive feasibility, authorization, preference, obligation, evidence validity, and execution requirements judgments. Implemented CLI commands are `validate`, `normalize`, `evaluate`, and `explain`.

- Mandates (`MAY`) delegate scoped actions. Hard policies (`MUST`, `MUST_NOT`) apply default denial and give applicable prohibitions precedence.
- Tenets (`SHOULD`, `SHOULD_NOT`) express conditional pairwise preferences, exceptions, and optional advisory guidance. Conflicting tenets produce a conflict judgment.
- Obligations track duties on committed traces and distinguish pending, satisfied, and violated duties.
- Normalization produces reproducible canonical JSON and an artifact digest. Provider manifests and mock probes make capability gaps visible.

The intended compiler will map a governance revision to controls in existing harnesses, gateways, policy engines, and execution environments. It will reject deployments that cannot preserve mandatory semantics. Current budgets and evidence are simulated or caller-supplied. The reference does not enforce effects, reserve budget, authenticate evidence, or track obligations durably. Candidate generation, natural-language preference evaluation, production adapters, and deployment commands are outside v0.1. See the full profile boundaries and architecture. [Non-goals](spec/non-goals.md) · [Architecture](spec/architecture.md)

## Repository guide

| Path | Contents |
| --- | --- |
| `spec/` | Charter, formal semantics, assurance, and provider contract |
| `schemas/` | Draft 2020-12 NIR, evaluation case, judgment, and provider schemas |
| `src/kedgespec/` | Typed records, loaders, evaluator, provider coverage, and CLI |
| `examples/autonomous-sre/` | Governance, snapshot, mock manifest, and runnable SRE scenarios |
| `tests/unit/`, `tests/conformance/` | Profile and CLI tests, plus executable research properties |
| `docs/decisions/` | Architecture decision records |
| `.github/workflows/` | CI conformance and example runs |

Run the suite with `python -m unittest discover -s tests -v`. See the project charter, definitions and proof agenda. [Charter](spec/charter.md) · [Normative semantics](spec/normative-semantics.md) · [Assurance model](spec/assurance-model.md) · [Roadmap](ROADMAP.md)

KedgeSpec is an independent OpenKedge project licensed under Apache 2.0. [License](LICENSE) · [Contributing](CONTRIBUTING.md)
