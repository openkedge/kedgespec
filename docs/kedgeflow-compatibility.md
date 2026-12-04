# KedgeFlow integration compatibility

Reviewed upstream commit `abfe6a403f6bad56c49637b71c64d4ef64d6b69c` from a detached checkout. Qualification status is **UNQUALIFIED** for a protected restart. This assessment distinguishes implemented interfaces from qualification claims.

| Boundary | Reviewed implementation | KedgeSpec mapping and qualification |
| --- | --- | --- |
| Proposal and registration | Signed proposal, action descriptor, baseline state, and installed policy/ownership pins | Map the governed restart to an unsigned proposal for a separately pinned descriptor. The inspected runtime has no qualified restart descriptor and protected adapter. |
| Evidence | The admission loader verifies registered provider keys, question and result schemas, resource/proposal bindings, freshness and server-selected predicates | Map one Boolean fact to a registered question and result predicate. The KedgeSpec HMAC observation and local trust data are distinct from the upstream Ed25519 witness and registration. |
| Cedar admission | Native Cedar uses `KedgeFlow::Action::"admit"`, derived subject/resource identities, authority-constructed context and discharged obligation IDs | The KedgeSpec `Action::"proposal"` artifact and raw health fact ABI cannot be installed unchanged. Qualification needs a validated upstream policy and authoritative evidence registration for the selected fragment. |
| Certificate and issuance | Authenticated admit/issue endpoints independently validate signed inputs and authority-side constraints. Issuance produces a bounded signed grant | Map only outbound request framing and proposal identity. No KedgeSpec snapshot judgment or local binding is a certificate or grant. |
| Installation and revocation | Installed control uses ledger checks and policy and ownership epochs. The gateway checks lineage and claims authority | No epoch equivalence is inferred from local deployment state. Qualification needs actual registered policy, separate signer roles, ledger and authenticated caller. |
| Target fencing and outcome | The selected PostgreSQL target binds conditional reservation, incarnation, expected version and fence at commit and retains outcomes | PostgreSQL reservation and restart have different effect contracts. Managed drain similarly has its own controller boundary. Neither substitutes for a restart. |
| Historical lineage | Native lineage verifies retained signed inputs, certificate, grant and original-attempt outcomes | Preserve externally returned records as distinct evidence only after a real provider has verified them. The local SQLite receipt stays in its own identity domain. |

The pinned checkout provides source, schemas, fixtures and tests. This environment has no enrolled restart target, authorized evidence provider, tenant control/issuer credentials, or configured protected gateway and ledger for that action. The upstream protective SQL pilot also expects a co-located PostgreSQL Unix socket and independently configured service identities. The offline mapping cannot establish deployment readiness. The pinned Rust toolchain and service stack were unavailable during this audit. The adapter exercises the declared wire format and canonical identities without generating, forging or dispatching privileged records.

Primary implementation references at the reviewed revision are [admission](https://github.com/openkedge/kedgeflow/blob/abfe6a403f6bad56c49637b71c64d4ef64d6b69c/crates/kedgeflow/src/admission.rs), [issuance](https://github.com/openkedge/kedgeflow/blob/abfe6a403f6bad56c49637b71c64d4ef64d6b69c/crates/kedgeflow/src/issuance.rs), [control wire](https://github.com/openkedge/kedgeflow/blob/abfe6a403f6bad56c49637b71c64d4ef64d6b69c/crates/kedgeflow/src/control.rs), [Cedar ABI](https://github.com/openkedge/kedgeflow/blob/abfe6a403f6bad56c49637b71c64d4ef64d6b69c/docs/rfcs/0005-cedar-leaf-admission.md), [installed control](https://github.com/openkedge/kedgeflow/blob/abfe6a403f6bad56c49637b71c64d4ef64d6b69c/crates/kedgeflow/src/governance_ledger.rs), [gateway](https://github.com/openkedge/kedgeflow/blob/abfe6a403f6bad56c49637b71c64d4ef64d6b69c/crates/kedgeflow/src/gateway.rs), [SQL pilot](https://github.com/openkedge/kedgeflow/blob/abfe6a403f6bad56c49637b71c64d4ef64d6b69c/docs/SQL_PILOT_RELEASE.md), and [lineage verification](https://github.com/openkedge/kedgeflow/blob/abfe6a403f6bad56c49637b71c64d4ef64d6b69c/crates/kedgeflow/src/lineage.rs).

## Remaining composition requirements after M19B

| Capability | State | Required owner |
| --- | --- | --- |
| Terminal non-commit fencing and safe original-operation reissue | Unsupported | KedgeFlow writer and issuance, then KedgeSpec recovery adapter |
| Operation-bound shared consumable witnesses, exact approval and atomic all-or-none consumption | Unsupported | KedgeFlow authority and effect boundary, then KedgeSpec requirement binding |
| Shared additive occupancy, physical recovery credit, capacity contraction and draining | Unsupported | KedgeFlow accounting and protected writer, then KedgeSpec budget mapping |
| Effect-bound freshness | Admission-time freshness only | KedgeFlow writer and enrolled observation issuers |
| External obligation fulfillment and escalation delivery | Durable event-to-duty trigger only | Enrolled consumer and provider completion/delivery owners |
| Cross-host clocks and fault boundaries | `BLOCKED_REMOTE_ENVIRONMENT` | Authorized environment operators and independent acceptance authority |

[Upstream capability proposal and deployment handoff](qualification/22-upstream-composition-proposal.md)
