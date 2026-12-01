# Developer preview quickstart

Use Python 3.11–3.13. The isolated flagship requires no model API.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install .
python examples/agent-controls-as-code/demo.py --out build/preview
kedgespec budget --workspace build/preview/workspace inspect disruption
kedgespec obligations --workspace build/preview/workspace list --status pending
kedgespec drift --workspace build/preview/workspace
```

The flagship creates its own workspace and emits the verified deployment plans, source maps, compiled artifacts, reasoning database and a JSON result. It exercises three clients competing for capacity, two protected commits, durable duties, a lost response, stale preference support, a budget expansion, and a repaired artifact drift.

## Modify governance

Edit the concise declaration in the new workspace. For a changed import, provider, or execution dependency, review the dependency change and update the lock explicitly.

```sh
kedgespec fmt build/preview/workspace/governance.yaml
kedgespec lock build/preview/workspace/governance.yaml \
  --providers build/preview/workspace/providers.yaml \
  --execution build/preview/workspace/execution.yaml
kedgespec validate build/preview/workspace/governance.yaml
kedgespec normalize build/preview/workspace/governance.yaml
kedgespec plan --workspace build/preview/workspace --finite --out build/changes.json
kedgespec approve build/changes.json --workspace build/preview/workspace --plan-id "$REVIEWED_PLAN_ID"
kedgespec apply build/changes.json --workspace build/preview/workspace
kedgespec refresh --workspace build/preview/workspace
```

Set `REVIEWED_PLAN_ID` to the full ID after reviewing the plan. A scope-restricted Boolean selector fragment has bounded automatic witnesses. For other expressions, provide a concrete case using `--witness`. The planner describes independent differences in authority, constraints, preferences, duties, requirements and budgets. Runtime capacity changes are reported as accounting observations. Drift covers observed bytes, deployed revision, capabilities, structured normative divergence and optional aligned reasoning or effect mismatches.

Inspect a failed deployment with `kedgespec drift` or resolve an unresolved state using `kedgespec recover --workspace`. Reconcile a desired revision and observed drift through a new exact approved plan. [Lifecycle](../../spec/governance-lifecycle.md) · [Aggregate duties](../../spec/aggregate-governance.md)

## Explain decisions

```sh
kedgespec reasoning --ledger build/preview/reasoning.sqlite \
  --tenant sandbox --principal reviewer --scope fleet --privileged \
  trace --operation deployment-4
kedgespec reasoning what-if examples/native-authorization/governance.yaml examples/native-authorization/case.json
```

The human view for an individual decision is `kedgespec explain --ledger PATH --decision ID --tenant TENANT --principal PRINCIPAL --scope SCOPE`. Add `--privileged` for an enrolled local operator. The CLI assumes the process can already read the protected local database. At a service boundary the host must authenticate users and assign their views. `reasoning` also supports `why-not`, `requirements`, `dependents`, `compare` and `revalidate`. A revalidation context uses a UTC ISO timestamp, exact subject, governance digest, trusted issuers and typed pins with optional contradiction or supersession status. [Reasoning](../../spec/shared-reasoning.md)

## Start with an existing deployment

Use `kedgespec import cedar ARTIFACT --bindings BINDINGS` and `kedgespec import harness BUNDLE`. Save the resulting candidate reports and use `kedgespec analyze CEDAR_REPORT HARNESS_REPORT` to check mapped candidate semantics. Review the original artifacts, source identities, rule overlap and incomplete mappings. Write the candidate declaration into a workspace, then follow the validate, compile, plan, approve and verify cycle. The supported importers avoid treating prompt prose as authority. [Brownfield profile](../../spec/brownfield.md)

## Provider integrations

`kedgespec providers` reports built-in and optional profiles. `kedgespec opa SPEC --binary /path/to/opa --case CASE` uses pinned OPA 1.23.0 for the bounded Boolean stateless fragment. It can emit checked Rego with `--out policy.rego`. Independent effect admission uses the deployment's qualified executable provider. Install the optional framework using `python -m pip install '.[langgraph]'` and run `python examples/agent-controls-as-code/langgraph_demo.py`. The native graph discovers authority and alternatives, then invokes the actual local admission boundary. [Provider development](../../spec/provider-development.md) · [KedgeFlow qualification](../../spec/portable-execution.md)

## Command results

Exit code 0 indicates successful operation or evaluation. Code 2 indicates invalid, unreadable or incompatible input or a missing optional runtime. Code 3 indicates unsupported deployment or analysis-only coverage. Code 4 indicates an unresolved, drifted or refused lifecycle transition. JSON output distinguishes provider verdict from the process exit status.

## Release artifacts and evaluation

Use `kedgespec --version` to confirm the installed wheel. The wheel includes the normative JSON schemas. Example source and conformance files are available in the source distribution or their respective bundles. Verify `SHA256SUMS` before unpacking a candidate. The research protocol uses a full Git checkout because it validates and extracts an exact historical implementation commit.

OPA evaluates the restricted Boolean stateless fragment. It operates through the `opa` CLI profile and does not adopt policy through the existing plan/apply workflow. Use the operator-maintained binary and the checksum-pinned CI procedure for qualified native tests. [Flagship output](../../examples/agent-controls-as-code/README.md), [Preview qualification](../milestones/09c-preview-qualification.md)
