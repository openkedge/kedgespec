# ADR 0004 — Fixed provider profiles and whole-policy coverage

**Status:** Accepted for Milestone 2

Validate a configured provider's adapter, version, input bindings, and boundary against a restricted profile before assigning capabilities. Keep every mandatory Cedar rule in one policy set so that prohibits, permits, and default deny combine under one authorizer. Record which requirements and obligations remain unsupported. Capabilities represent implementation coverage only after separate validation. Provider self-declarations remain inventory inputs.

Use one deterministic provider per plane. Fail the readiness check if a mandatory operation is only descriptive or if operational assumptions need a stronger capability than the adapter supplies. Preserve valid partial artifacts for analysis, label them explicitly, and deny execution through an analysis-only package. Exact digest comparisons verify projection reproducibility. Structural policy diffs and individual witnesses report a stricter, narrower kind of semantic result than general equivalence.
