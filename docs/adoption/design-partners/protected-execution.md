# Protected execution design-partner evaluation

**Intended integration.** Assess target-side admission for a registered
graceful restart with durable local accounting, outcome and obligation
records.

**Access and setup.** Use a disposable workspace under operator control.
Use the [Assure quickstart](../../guides/adoption/assure.md) and the
[protected restart example](../../../examples/governed-execution/README.md).
Agree on the principal, resource, enrollment, evidence, target boundary and
failure model before using any partner-owned staging resource.

**Semantics.** The fixture uses scoped SQLite restart admission, explicit
evidence, reservations, target state, original-operation reconciliation
and durable follow-up. Cross-host clock evidence, independent failure
domains, all-writer mediation across services and arbitrary targets
require separate qualification.

**Tasks and evidence.** Reproduce one admitted protected effect and a
refused attempt, then query the exact original operation following the
fixture's lost acknowledgment. Record authority identity, target
incarnation, evidence source, receipt and duty IDs, and repeat the scoped
assertions after restarting the local reader. Report the actual topology
and failure modes tested.

**Boundaries and exit.** Use only enrolled disposable targets and
approved operations. Keep live credentials and real infrastructure outside
the default fixture. Exit when evidenced admission, outcome and duty
continuity match the declared single-host scope, or record the unresolved
qualification requirement.
