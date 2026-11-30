# Cross-plane compiler v0.2

One validated NIR drives two projections. The harness bundle carries typed declarations and advisory guidance for the agent. Its SDK uses reference evaluation for preflight, pairwise comparison, and execution requirements. The control-plane adapter binds a separately supplied proposal and snapshot to native Cedar policy and evaluates it independently.

## Compilation contract

1. Decode and validate the source and provider configuration. Construct the typed NIR and canonical source digest.
2. Analyze guards, predicates, selectors, fact types, execution requirements, and obligations. Determine each rule's required capabilities.
3. Match configured provider versions, input-binding profiles, and deployment boundaries against the built-in adapter profiles. Select the first compatible provider per adapter in ascending provider-ID order. One Cedar provider receives the entire supported mandatory fragment.
4. Assign capabilities per source rule and requirement. Record input bindings, assumptions, limits, and any unresolved gap.
5. Generate Cedar policy, schema, and bindings, plus the harness bundle and deterministic advisory guidance. Invoke Cedar's native validator on the generated policy and schema. Validate the harness bundle and manifest against their versioned formats.
6. Write a manifest binding the source revision and digest, compiler and provider versions, artifact byte digests, source-rule mappings, coverage and assurance. Artifacts have deterministic bytes. Readers verify hashes and rebuild the projections before using the original artifact bytes.

A successful `compile` exits 0 and records `READY_FOR_STATELESS_PROFILE`. This means both configured projections exist and the declared mandatory semantics fit the configured stateless profile. It assumes attributable, complete, correctly typed input at decision time. It establishes a statically compatible compilation. Actual deployment remains `UNDEPLOYED`.

If any configured profile, rule, execution requirement, obligation, or disclosure constraint prevents full coverage, `compile` writes `ANALYSIS_ONLY` and exits 3. Generated analysis artifacts are marked as such, and the Cedar adapter rejects execution requests addressed to that bundle. Invalid source and configuration documents exit 2. Output directories may contain older files from earlier runs. Only artifacts named and hashed by the current manifest are part of a compilation.

An inventory of claimed capabilities is useful for discovery. The compiler uses built-in adapter compatibility rules, not custom capability claims, for readiness. Static validation, behavior tested by a differential suite, and a deployed enforcement boundary are distinct forms of assurance.

## Native Cedar fragment

| Feature | Lowering |
| --- | --- |
| Scoped mandate | Emit `permit` with the selector and guard. |
| Explicit prohibition | Emit `forbid` with the selector, guard, and prohibiting condition. |
| Conditional `MUST` | Emit `forbid` with the selector, guard, and negated required condition. |
| Selectors | Map principal and resource to Cedar entity UIDs, action type and scope to request context. Supports exact values, finite sets, and a sole wildcard per dimension. |
| Expressions | Boolean connectives, typed equality and inequality, integral comparisons, and typed set membership. Action and resource references are bound from the same validated proposal. |
| Types | Booleans, signed 64-bit integers, strings, nominal action and resource identifiers, and corresponding sets. |
| Rule identity | Attach a stable annotation derived from the source rule ID. Preserve annotation-to-source and input-slot mappings in a separate artifact. |

A single Cedar action schema describes the proposal evaluation envelope. String representations are injective UTF-8 hex at the Cedar boundary. This applies to both request values and policy constants so that matching never depends on Cedar source-literal escaping. Tenets project to the harness only. Cedar has no permits or forbids derived from them.

The reference evaluator retains its v0.1 `number` domain. The compiler rejects its arbitrary-size integer and floating-point domain, including `number_set`, wherever mandatory rules use it. The v0.2 `integer` and `integer_set` types explicitly authorize the signed 64-bit domain. Empty set facts are supported. Empty set literals are outside the initial lowering profile. The Cedar adapter gives no guarantees about authenticated identities, trusted clocks, the provenance or truth of facts, durable obligations, real approvals, coordinated reservations, revocation, or target-side fencing.

The adapter uses the full validated program with complete inputs. With partial inputs it can remove Cedar policies whose verified principal, action, resource or scope selectors cannot match. It rebuilds the typed request schema for only the retained policies and invokes the native engine. Missing facts in any retained policy still cause rejection, including when a guard would make the fact unnecessary. No default values are supplied. Invalid, future, conflicting, or mismatched-scope evidence is rejected before authorization. It rejects malformed action mappings and native engine errors separately from semantic denial. Cedar can skip individual policies that error, so the adapter rejects the entire request when the engine reports any policy error, even if the native top-line result is Allow. The adapter never accepts a harness judgment as an input to authorization. It issues a local control-plane decision and leaves the atomic effect boundary to the caller.

Native determining policies are mapped back to source rule IDs. Additional referenced rules are those whose selectors statically match the proposal. A determining-policy diagnostic means Cedar returned that annotation as a reason. The absence of a determining diagnostic signifies only that Cedar did not return that rule as a determining policy.

## Artifact and plan identity

`source.nir.json` is the canonical source. `cedar.policies.cedar`, `cedar.schema.json`, and `cedar.bindings.json` identify the enforcement-relevant projection independently of source or harness revision. `harness.bundle.json` carries the disclosed source and an internal content digest. `harness.guidance.txt` communicates the same boundaries to readers or models as advisory guidance. A restricted disclosure setting produces a redacted harness artifact and prevents a full cross-plane compilation. Keep the control-plane files, source and manifest within the intended audience.

`plan` reports structural changes in rules, requirements, capabilities and artifacts, alongside unresolved coverage. It establishes the same immediate reference authorization when fact declarations, mandates, and hard policies used by the decision procedure are structurally unchanged. A supplied decision witness can demonstrate one expansion or contraction when both reference verdicts are definitive. Other semantic relationships remain undetermined. Identical artifact bytes are a reproducibility property. General semantic equivalence requires additional analysis.

## Effect profile extension in v0.4

An optional effect-provider configuration derives a versioned NEC and rule-level execution capability diagnostics. Only statically compatible local restart contracts receive `READY_FOR_EFFECT_ADMISSION`. Unsupported mandatory clauses or an unqualified external provider receive `ANALYSIS_ONLY`. The stateless compiler and its v0.2 artifacts remain available. [Execution contract](execution-contract.md)
