# M11 brownfield adoption and interoperability

M11 adds an Observe entry point for teams with independently maintained policy and tool catalogs. Compile generates reviewable governance projections for existing authorization and controller tooling. Assure adds the execution evidence supported by the selected provider and topology. Observe and Compile work without KedgeFlow. The existing ACaC specification and retained research artifacts keep their published identities. [Public workflow](../guides/brownfield-adoption.md), [ACaC reference specification](../../SPEC.md)

## Implemented and exercised

| Workflow | Evidence and scope |
|---|---|
| Observe | Pinned native Cedar and OPA each agreed with the bounded import on six cases. The fixture identified potential authority drift, potential autonomy loss, a reported deployment revision mismatch, and an unattributable decision. The report keeps the original tool approval reference. Dynamic SDK visibility remains unresolved. |
| Compile and migrate | The disposable walkthrough compiled local harness and Cedar artifacts, rejected application before exact-plan approval, and applied the reviewed local plan. After a second approved update, the gateway changed the same restart sample from `CEDAR_AUTHORIZED` to `CEDAR_DENIED`. The finite planner produced a contraction witness. |
| Interchange | A versioned JSON envelope advertises supported types and schema revisions. Accepting a well-formed judgment, evidence reference or conformance report leaves its authority unverified. |
| Portable implementation | The internally developed Node adapter passed 11 CORE and two selected PROJECTION vectors using the public runner. Its profile covers Boolean snapshot behavior and the declared projection checks. |
| Provider onboarding | The scaffold exercised ten scenarios against native OPA, including preparation, decision provenance, failure and tenet non-interference. It reports bounded snapshot authorization. |
| Authoring and reasoning | The editor schema supplies shape hints. Validation reports unknown keys and typed module parameter errors at their source. Formal reasoning questions use deterministic commands, with optional readable output. |

[Fixture evaluation](../qualification/m11-brownfield.json), [Portable conformance](../qualification/m11-independent-conformance.json), [Provider report](../qualification/m11-provider.json), [Interchange](../../spec/interchange.md)

The installed wheel passed 175 product tests with native OPA, LangGraph and the OpenAI Agents SDK present. The portable runner passed three self-checks, and the reference adapter passed its 11 CORE vectors. The M9D checker revalidated the frozen evidence and reproduced all four retained tables from the immutable checkout.

## Additional integration decision

| Interface | Assessment |
|---|---|
| Microsoft ACS | The portable decision engine and lifecycle hooks fit stateless decision interchange. A separate mapping would be required for qualified effect, evidence and adoption semantics. [Microsoft ACS package](https://github.com/microsoft/agent-governance-toolkit/blob/main/docs/packages/agent-control-specification.md) |
| AWS AgentCore and Dogwood | The managed gateway can enforce tool access using Cedar-compatible policy. Demonstrating deployed enforcement would require an enrolled gateway, exact scoped bindings and approved cloud access. [AgentCore Policy](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy.html), [Core concepts](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-core-concepts.html) |
| **OpenAI Agents SDK** | The pinned Python SDK exposes registered `FunctionTool` metadata, including runtime enablement and approval options. This is a small Observe integration that runs with real SDK objects offline. It departs from the existing LangGraph workflow and gives a Python adopter a second harness surface to compare. [Function tool API](https://openai.github.io/openai-agents-python/ref/tool/), [Pinned SDK release](https://pypi.org/project/openai-agents/0.26.2/) |
| Additional native harness frameworks | LangGraph's interrupts and checkpointer provide a reproducible local integration point and are already exercised in the repository. Adding another graph runtime would duplicate much of this initial onboarding exercise. [LangGraph interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts), [Native integrations](../../spec/provider-development.md) |

The SDK choice rests on interface fit, low integration effort, independent offline testing and anticipated adoption value. No participant trial established comparative demand. The observer uses explicitly supplied action and scope mappings, records fixed or conditional approval, and leaves callable or deferred visibility unresolved. The smoke test did not invoke a tool, callback, model or network service. The independent target remains responsible for admission and execution. [SDK catalog example](../../examples/brownfield-adoption/agents_catalog.py), [Observed catalog](../qualification/m11-agents-observation.json)

## Starter modules and onboarding

- **Cloud operations.** The SRE module demonstrates scoped remediation, a production constraint, shared disruption limits and verification after a restart. Review inventory, owners and the protected restart provider before use. [SRE starter](../../examples/agent-controls-as-code/modules/autonomous-sre.yaml)
- **Enterprise research.** The module grants read access to approved sources, restricts disclosure and forbids mutation. Establish who attributes observations and handles escalation for proposed changes. [Research starter](../../examples/agent-controls-as-code/modules/research-agent.yaml)
- **Resource allocation.** The module declares bounded actor authority, a shared capacity and an efficiency preference. An adopter must bind a provider that can reserve and reconcile verified releases for the declared allocation action. [Allocation starter](../../examples/agent-controls-as-code/modules/resource-allocation.yaml)

The design-partner exercise is prepared for independent participants. It measures time to useful assessment, compile and first protected effect, counts manual migration steps, and checks whether participants can distinguish authority, advisory preferences, deployment approval and effect evidence. Participation and anonymized evidence collection require authorization. [Onboarding protocol](../guides/design-partner-evaluation.md)

## Measurement limits

The scripted workstation task applied one withdrawal in separately maintained copies of the existing policy and tool catalog, then performed the same authorization withdrawal through one declarative source compiled to both planes. It edited two authored artifacts for the first workflow and one declaration for the compiled workflow. The result records command durations, observed mismatches and the post-update denial. These are fixture measurements. Independent developer completion time, migration effort, diagnostic usefulness and operational value remain unmeasured.
