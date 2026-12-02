# Security review | KedgeSpec 0.9 developer candidate

This maintainer review covers the isolated host and its selected
workspace, provider package, and state stores.

| Boundary | Control and exercised evidence | Remaining limits |
| --- | --- | --- |
| Authoring and module resolution | Closed YAML/JSON handling, local locked modules and explicit parameter and capability checks. Existing authoring regressions exercise scoped resolution. | The trusted author and operator still review semantic intent. |
| Provider installation and descriptor | Operator pins select exact artifact bytes, descriptor, parameter types, scope, evidence and qualification. The code never loads executable names from governance. Registry tests reject unapproved, stale, conflicting and changed registrations. | Local pins attest operator selection. Dependency supply-chain and privileged-host integrity need separate controls. |
| Credential custody and local scope | Provider enrollment distinguishes workload and approval credentials. CLI reads owner-only credential files and scopes evidence to the enrolled principal, workload and operation. | The disposable deployment shares a host account. A compromised process with equivalent filesystem privileges belongs to the trusted boundary. |
| Exact proposal and approval | Canonical binding covers action, version, resource, incarnation, parameters, authority, audience and mandatory identity. Scoped operator approval uses SQLite custody and local credential verification. Tests cover expiry, revocation, mismatched scope and rollback. | Arbitrary signing contexts and remotely consumable grants require a separately qualified verifier. |
| Independent authorization and effect | Cedar evaluates current mandatory rules over target-owned observations. The target transaction checks bound state and consumes approval with the effect, receipt and duty. An approved forbidden operation remains denied. | Direct privileged database writers are excluded. Other target effects require their own profile and fault tests. |
| Aggregate liability and recovery | Native holds retain unknown liability. A marked unresolved operation cannot release by ordinary lease expiry. Local reconciliation fences it before releasing an uncommitted hold. Verified recovery credits a committed hold once. | The registered configuration provider and restart aggregate coordination use separate stores. Combined approval and aggregate admission is unqualified. |
| Interchange and explanations | Advisory exchange and record structure carry no native authority. Scoped operation explanation exposes issuer, rule and evidence references and removes raw evidence payloads. Optional publishing failures cannot erase receipts or reclassify a committed effect as refused. | Remote disclosure, transport authentication and retention are deployment responsibilities. |
| Durable history and duties | Receipts and duties persist in the writer transaction. Local inspection and redelivery use native record identities. Fault runs covered lost acknowledgments, interrupted activation, missing artifacts and failed delivery. | Shared cross-store delivery, multi-writer serialization and external recovery need fault-domain evidence. |

Two callback failures originally escaped after a committed restart. The
regression demonstrates degraded publication and duty visibility while
preserving the actual target state and historical receipt. A separate
evidence callback failure retains the native hold. The operator can
inspect those states in the one-host fixture. The formal models and
operational checks cover different assurance scopes. Independent security
review and external acceptance remain pending.
