# Provider compatibility

Each entry is scoped to the pinned implementation profile and evidence
in the [inventory](integrations.json). A dash marks a phase outside the
component's role in this composition.

For the `0.9.0a2` developer prerelease, CPython 3.11–3.13 passed the installed
examples from both the wheel and source archive. The core install requires
PyYAML, jsonschema and native Cedar 4.12.2. The Assure framework fixture uses
the optional OpenAI Agents SDK 0.26.2 and LangGraph 1.2.24 extras. Telemetry is
also optional. OPA 1.23.0 requires an external executable for its restricted
snapshot profile. [Installation guide](../guides/adoption/README.md) · [Release qualification](../milestones/18a-public-release.md)

| Component | Observe | Compile | Authorize | Coordinate | Admit | Reconcile | Monitor obligations | Explain | Deploy and inspect adoption |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Cedar | — | Generated policy, schema, mappings | Native snapshot decision | — | — | — | — | Native decision references | Local staged lifecycle |
| OPA | — | Restricted Boolean Rego | Native Boolean snapshot decision | — | — | — | — | Snapshot diagnostics | — |
| LangGraph | Host candidate scope | Governed native state graph | — | — | — | — | Reads duty references | Advisory and provider-derived feedback | — |
| OpenAI Agents SDK | FunctionTool metadata | Governed native function registration | — | — | — | — | Reads duty references | Advisory and provider-derived feedback | — |
| Local execution | Enrolled target state | Local execution contract | Uses native Cedar | Scoped occupancy | SQLite transaction | Original-operation receipt | Durable trigger, deadline and verified recovery | Execution and duty records | Local staged lifecycle |
| Local atomic approval | Enrolled target state | Composition report and execution contract | Uses native Cedar | Scoped occupancy after approval | SQLite transaction with exact approval consumption | Original-operation receipt or terminal fence | Durable trigger, deadline and verified recovery | Approval, reservation, admission and receipt references | Local staged lifecycle |
| Registered configuration | Enrolled target state | Public extension contract and Cedar projection | Uses native Cedar | — | SQLite with exact scoped approval | Original-operation receipt | Durable commit-triggered duty | Native decision and receipt records | Observed local activation and approval workflow |
| KedgeFlow | Bounded native snapshots | PostgreSQL leaf projection | Native control for the registered leaf | One scoped reservation leaf | Fenced PostgreSQL mutation | Original-attempt outcome query | — | Verified linked native records | Read-only adoption observation and disposable fixture deployment |

The KedgeFlow evidence is pinned to the reviewed baseline and the
disposable CI job. M10 cross-host qualification is still
`BLOCKED_REMOTE_ENVIRONMENT`. See the
[external qualification plan](../qualification/external-execution-plan.md).

The `0.9.0a3` candidate includes the M19B adapter. Native qualification
covers the exact source pair documented by M19B. Hosted replay and
cross-host qualification remain open. [M20A replay status](../milestones/20a-reproducible-upstream-qualification.md)

## Requirement composition

| Profile or combination | Individual coverage | Common boundary | Qualification |
| --- | --- | --- | --- |
| Conventional local restart | Native authorization, authenticated health, target preconditions and receipt | Local restart SQLite transaction | Existing local reference for this set |
| NIR 0.6 local aggregate restart | Conventional restart plus coordinated occupancy and durable recovery duties | Local restart SQLite transaction | Existing aggregate reference for this set |
| Opt-in local atomic approval | Aggregate restart plus exact approval on a covered mandate | Local restart SQLite transaction | `QUALIFIED_ATOMIC_COMPOSITION` |
| Compatible composed declaration with native Cedar projection unavailable | Execution requirements fit the reference provider | Identified SQLite boundary | `JOINT_COMPATIBILITY` with analysis-only deployment status |
| Registered configuration action | Scoped approval, effect and duty under an exact registration pin | Separate SQLite configuration transaction | `INDIVIDUAL_COMPATIBILITY` for its requirements. Coordinated capacity is unsupported |
| Registered atomic allocation | Exact approval, fresh resource evidence, delegated occupancy and a commit-triggered duty | Reviewed provider-owned SQLite writer | `QUALIFIED_ATOMIC_COMPOSITION` for the enrolled M21 fixture only |
| Registered configuration approval plus aggregate restart capacity | Individual mechanisms in two different providers | No shared commit or atomic recovery contract | `UNSUPPORTED_OR_UNRESOLVED` |
| Exact restart approval outside the opted-in local profile, advanced approval binding, or approved mandate without matching reservation and duty coverage | Individual coverage depends on the declaration | Unresolved for the requested set | `UNSUPPORTED_OR_UNRESOLVED` |
| KedgeFlow PostgreSQL reservation leaf plus KedgeSpec approval and duty | Pinned leaf supports fenced SQL mutation and original-attempt lookup | Different owners and stores | Unqualified for this set. No profile claims `QUALIFIED_SPLIT_STORE_COMPOSITION` |

The [composition contract](compositional-execution.md) defines issuer, time,
consumption, failure and recovery semantics. Qualification identifies the
declared reference boundary. Actual operator enrollment, target state, internal
accounting and current authority are checked at runtime.
