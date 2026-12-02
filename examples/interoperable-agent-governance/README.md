# Govern one operation across two agent frameworks

From the repository root, install the reference implementation and its
pinned framework extras in a virtual environment.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install '.[agents,langgraph]'
python examples/interoperable-agent-governance/demo.py --out build/interoperable-demo
```

The quickstart runs native OpenAI Agents SDK tool calls and native LangGraph
nodes against separate disposable SQLite workspaces. The SDK uses a local
model substitute. The only effects are writes to the isolated restart
resources in those workspaces. Use a new output directory on subsequent runs
to get fresh resources. Omitting `--out` uses a temporary directory.

1. Read the shared [declaration](governance.json). It delegates scoped
   restarts, protects the console, budgets concurrent disruption,
   prefers local remediation, and requires health verification after a restart.
2. The example compiles and activates Cedar and the harness projection,
   then exposes the same scoped candidate set as SDK tools and LangGraph state.
3. Both frameworks refuse the protected console. Both report that the
   selected alternate is less preferred, execute it through the provider,
   and observe a single SQLite restart and a pending durable duty.
4. Read `langgraph-reasoning.json` and `openai-agents-reasoning.json` in the
   output directory for the planning, authorization, admission, and outcome
   records. The stdout JSON summarizes both frameworks and the SDK's failure,
   replanning, and reconciliation scenarios.
5. The example adds a second resource to the hard prohibition, activates
   the regenerated policy, and rebuilds both framework projections. A
   previous operation binding is refused. The fresh projections both report
   the updated hard rule. Inspect `sdk_scenarios.regenerated.artifacts` for
   the artifacts whose content changed.

For decision types, trust, and the limits of this fixture, see the
[exchange contract](../../docs/interoperability/normative-decisions.md) and
[framework qualification](../../docs/milestones/12c-agent-framework-integration.md).
