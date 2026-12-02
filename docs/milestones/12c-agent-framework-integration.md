# M12C | Governed agent framework invocation

The flagship uses one [governance declaration](../../examples/interoperable-agent-governance/governance.json)
for the LangGraph 1.2.24 state graph, OpenAI Agents SDK 0.26.2 registered
function tools, and the Cedar 4.12.2 authorization policy. The real SDK
`Runner` invokes the tool through its normal argument validation and
approval logic. The demonstration's deterministic `Model` implements
the SDK interface and selects a registered function call locally.

The host binds each candidate to its registered principal, workload,
resource incarnation, operation identity, and typed parameters. Current
harness guidance exposes applicable delegation, hard constraints, tenets,
evidence, required approvals, and durable follow-up for this
full-disclosure workspace. The model receives provider codes and scoped
requirement and rule references. A native Cedar decision over provider-
verified observations is recorded by the execution path. The protected
SQLite transaction validates the binding, evidence and reservation, updates
the resource, and commits the receipt and associated durable obligation.
Published reasoning records link the proposal, scoped planning judgments,
binding, authenticated evidence, native authorization, admission, effect
and obligation.

| Tested case | Observed outcome |
| --- | --- |
| Explicit mandatory prohibition | Both frameworks refused the reservation under current governance |
| Admissible preference deviation | Both committed the less-preferred restart with one effect and one durable duty |
| Capacity refusal and replan | A three-unit operation was refused and an independently evaluated one-unit candidate committed |
| Missing evidence | Protected provider rejected the operation with `EVIDENCE_MISSING` |
| Missing workflow approval | SDK suspended the tool call and produced no effect |
| Unsupported exact-action normative approval | Compilation blocked activation with an explicit coverage gap |
| Wrong tool argument | SDK parameter validation refused the call |
| Stale governance | Operation bound to the previous mandatory revision was refused |
| Duplicate invocation | Provider returned the original receipt and performed one effect |
| Lost commit acknowledgment | First reply was unknown, retry retrieved the historical receipt, and explicit reconciliation matched it |

The stronger mandatory approval mechanism remains unsupported by the
local execution profile. The native SDK approval gate is an additional
workflow control. The observation-only adapter and extra remain
available. The cross-framework fixture demonstrated shared mandatory
authority, requirements, and tenets within a single host using two
disposable workspaces. Run the [flagship](../../examples/interoperable-agent-governance/demo.py)
to regenerate scoped reasoning records or install the pinned framework
extras and run `test_governed_frameworks.py`.
