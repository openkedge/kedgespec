# Upgrade to the 0.9 developer candidate

`0.9.0a2` is the successor to the `0.9.0a1` developer candidate. It adds
an opt-in local composition for exact approval and aggregate restart. Use
the existing NIR modalities and pinned SDK extras.

| Existing use | Upgrade |
| --- | --- |
| Observe and Compile | Install the new wheel and run `kedgespec doctor`. Reuse declarations and mappings. Inspect the existing coverage gaps. |
| Protected restart | Back up the workspace while writers are stopped. The local provider creates additive approval tables on initialization. Existing receipts and operation references retain their native identities. |
| Composed restart | Reconcile outstanding work, configure `requirement_composition: local_atomic_approval`, add typed approval to the selected mandate, and review the composition report. Approve and apply the new plan before enrolling the scoped operator and preparing new operations. The mandatory configuration change invalidates earlier pending bindings. |
| Older restart bindings | Supply the original operation JSON with `operations explain` or `operations reconcile --operation-file`. Scope metadata for a prior binding may be unavailable to list views. |
| Budget contraction | The default remains reject mode. Opt into `capacity_contraction: drain` in the local execution configuration, regenerate the plan, and approve it. Liability and mandatory contract identity remain observable. |
| Registered providers | Create an operator-approved manifest and qualification pin. Install tooling independently from user declarations. Review and activate the resulting exact plan. |
| SDK and LangGraph | Continue using the pinned extras. Governed restart returns additive `invocation` and `reporting` fields. A degraded explanation result can accompany a committed effect. |

Do not run old and new writer implementations against the same live
workspace. Perform ownership review, reconcile outstanding operations and
backup consistency checks before switching. Use the
[local deployment guide](../../examples/operational-governance/README.md)
for a disposable exercise. The optional OpenTelemetry and framework
dependencies remain separate from the core install.

For the opt-in scope and operator APIs, see
[atomic composition](../interoperability/compositional-execution.md).
