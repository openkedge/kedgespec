# Roadmap

## Milestone 1 — Reference semantics

The v0.1 profile defined mandates, hard policies, tenets, and obligations. Deliverables included the NIR and case schemas, canonical identity, typed reference judgments, the SRE example, and executable conformance checks.

## Milestone 2 — Cross-plane compiler

The v0.2 profile generates agent governance and a stateless native Cedar policy from one source. It supplies rule-level compatibility and artifact manifests, planning with structural diffs and decision witnesses, typed execution requirements, and content-bound cross-plane judgments. The reference and differential suites exercise the supported fragment.

## Recommended Milestone 3 — Authoritative admission and freshness

Integrate one target-side admission boundary with governed action binding and authenticated, time-bounded evidence. Verify one `fresh_evidence` requirement end to end, including deployment diagnostics and failure cases for stale or revoked input. Compare admission behavior with reference and provider judgments and make the assumptions explicit in provider manifests.

Then specify shared-budget reservation ownership and idempotency, and an obligation monitor with durable event identity and replay semantics. Distributed enforcement should follow a documented consistency and failure model.
