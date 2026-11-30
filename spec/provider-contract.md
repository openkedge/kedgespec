# Provider contract v0.1

A provider is an existing enforcement or reasoning technology connected through a versioned interface. A [v0.1 manifest](../schemas/provider-v0.1.schema.json) identifies the provider and implementation version and maps capability names to three explicit fields.

| Field | Meaning |
| --- | --- |
| `assumptions` | Preconditions that must hold for the provider's claimed behavior. |
| `dependencies` | Other named capabilities that must be covered in the configuration. |
| `limitations` | Boundaries on the supported semantics and operating conditions. |

| Capability | Intended scope |
| --- | --- |
| `stateless_authorization` | Evaluate scoped mandates, hard guards and constraints, and default denial over supplied facts. |
| `explicit_prohibition` | Give an applicable prohibition precedence over delegated permission. |
| `structured_preference` | Derive pairwise preference, conflict, and incomparability. |
| `temporal_constraints` | Preserve time bounds and deadline semantics. |
| `coordinated_additive_budgets` | Coordinate reservations and commits against an authoritative shared bound. |
| `durable_obligation_tracking` | Track event-triggered duties and deadline outcomes across failures. |
| `evidence_validation` | Check evidence admissibility under the applicable evidence profile. |
| `revocable_authority` | Enforce revocation within the stated temporal and consistency guarantees. |
| `target_side_effect_admission` | Check admission conditions at the effect boundary. |
| `structured_justification` | Return attributable judgments in a supported format. |

The Python `Provider` protocol exposes a manifest and `probe(capability, governance, case)`. A probe returns typed judgments for a conformance case or raises `UnsupportedCapability`. `MockProvider` uses injected handlers. The SRE example manifest describes a stateless mock, and the conformance suite binds it to the reference evaluator for a local probe.

`mandatory_capabilities` derives the initial vocabulary requirements from hard semantics and execution requirements. Reservations in this profile refer to coordinated additive budgets. Approvals and target preconditions require effect admission. Fresh evidence requires evidence validation. Obligation declarations require temporal constraints and durable tracking. Structured preference is optional for mandatory coverage. `check_coverage` reports required capabilities whose declarations and dependencies can or cannot be resolved. It takes the least fixed point over declared dependency edges, so an unsupported cycle supplies no coverage. The check has no basis for interpreting assumptions or limitations stated as prose.

Manifest coverage is an inventory result. A future compiler must resolve assumptions, check compatibility and enforcement placement, and reject configurations that cannot faithfully realize mandatory semantics. Future conformance suites must exercise behavior against reference cases and provider-specific failure models. This milestone's protocol defines a conformance surface for probes. Integration, compilation, provisioning, and provider composition at runtime remain future work.

## Configured adapters in v0.2

The [provider-config schema](../schemas/provider-config-v0.2.schema.json) selects built-in adapters with pinned versions, declared boundaries, and parameterized input binding profiles. Rule-level planning distinguishes governance guidance, freshness at admission, and approval at admission from general evidence checking and target-side effect admission. These capabilities extend the [provider manifest vocabulary](../schemas/provider-v0.2.schema.json). The original v0.1 inventory API remains available. A configured adapter is assessed against the compiler's known implementation profile, including scope and numeric domain, before receiving a rule assignment. [Compiler contract](compiler.md)
