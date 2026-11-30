# ADR 0002 — Native Cedar through pinned Python bindings

**Status:** Accepted for Milestone 2

Use `cedarpy==4.12.2`, which binds the Rust Cedar 4.12.0 engine and distributes native wheels for the CI matrix. This keeps installation and the independent conformance oracle in the existing Python package workflow. Use native Cedar schema validation and authorization. Validate request inputs separately and reject any engine diagnostic error because Cedar may skip an individual policy on error.

The compiler emits Cedar text, a JSON schema, and an explicit request and policy mapping. Cedar's `Long` domain motivates adding bounded `integer` types to v0.2. Cedar consumes complete input, while the reference evaluator keeps its uncertainty semantics. Complete-input agreement and fail-closed incomplete input are separate conformance properties.

Upstream interfaces and error semantics are documented by the binding and language maintainers. [Pinned package](https://pypi.org/project/cedarpy/4.12.2/) · [Cedar authorization](https://docs.cedarpolicy.com/auth/authorization.html)
