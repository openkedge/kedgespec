# OpenAI Agents SDK design-partner evaluation

**Intended integration.** Observe native FunctionTool metadata and bring
one exact mapped operation through a governed SDK Runner.

**Access and setup.** Obtain read-only access to a disposable agent
configuration and explicitly mapped function tools. Install `.[agents]`
and run `kedgespec doctor --integration agents`. Use
`python examples/brownfield-adoption/agents_catalog.py` for SDK metadata.
Run the [Assure quickstart](../../guides/adoption/assure.md) for native
invocation with a local model substitute and the additional LangGraph extra.

**Semantics.** Supported cases cover scoped FunctionTool metadata,
visibility and workflow approvals, typed parameters, and independently
governed fixture invocations. Dynamic visibility can remain unresolved.
The SDK workflow gate does not discharge a normative exact-action
approval requirement. Arbitrary tool execution profiles are outside this
trial.

**Tasks and evidence.** Export a catalog, record which approvals were
observable, and then invoke a mapped test tool. Capture the refusal,
the native provider judgment and scoped receipt and duty records.
Record framework and adapter versions and unsupported cases.

**Boundaries and exit.** Use an isolated agent and a model substitute.
Collect no keys, traces with private prompts, or production data.
Exit when the declared mappings, observable metadata and governed native
tool result can be reproduced from the shared evidence, or document the
remaining blocker.
