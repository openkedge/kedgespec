# Upgrade to the 0.9 developer candidate

`0.9.0a1` is a prerelease for qualified provider registration and the
local operational reference. Existing NIR modalities, pinned SDK extras,
advisory interchange and frozen publication references remain supported.

| Existing use | Upgrade |
| --- | --- |
| Observe and Compile | Install the new wheel and run `kedgespec doctor`. Reuse declarations and mappings. Inspect the existing coverage gaps. |
| Protected restart | Back up the workspace while writers are stopped. The local provider adds its invocation table at initialization. Existing receipts and operations keep their native identities. |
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
