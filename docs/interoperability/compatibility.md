# Provider compatibility

Each entry is scoped to the pinned implementation profile and evidence
in the [inventory](integrations.json). A dash marks a phase outside the
component's role in this composition.

| Component | Observe | Compile | Authorize | Coordinate | Admit | Reconcile | Monitor obligations | Explain | Deploy and inspect adoption |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Cedar | — | Generated policy, schema, mappings | Native snapshot decision | — | — | — | — | Native decision references | Local staged lifecycle |
| OPA | — | Restricted Boolean Rego | Native Boolean snapshot decision | — | — | — | — | Snapshot diagnostics | — |
| LangGraph | Host candidate scope | Governed native state graph | — | — | — | — | Reads duty references | Advisory and provider-derived feedback | — |
| OpenAI Agents SDK | FunctionTool metadata | Governed native function registration | — | — | — | — | Reads duty references | Advisory and provider-derived feedback | — |
| Local execution | Enrolled target state | Local execution contract | Uses native Cedar | Scoped occupancy | SQLite transaction | Original-operation receipt | Durable trigger, deadline and verified recovery | Execution and duty records | Local staged lifecycle |
| Registered configuration | Enrolled target state | Public extension contract and Cedar projection | Uses native Cedar | — | SQLite with exact scoped approval | Original-operation receipt | Durable commit-triggered duty | Native decision and receipt records | Observed local activation and approval workflow |
| KedgeFlow | Bounded native snapshots | PostgreSQL leaf projection | Native control for the registered leaf | One scoped reservation leaf | Fenced PostgreSQL mutation | Original-attempt outcome query | — | Verified linked native records | Read-only adoption observation and disposable fixture deployment |

The KedgeFlow evidence is pinned to the reviewed baseline and the
disposable CI job. M10 cross-host qualification is still
`BLOCKED_REMOTE_ENVIRONMENT`. See the
[external qualification plan](../qualification/external-execution-plan.md).
