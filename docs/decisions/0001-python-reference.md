# ADR 0001 — Python for the v0.1 reference implementation

**Status:** Accepted for Milestone 1

Use Python 3.11+ with typed records, closed expression operators, and a small standard-library CLI. Use PyYAML for safe authoring input and JSON Schema Draft 2020-12 for structural validation. Keep semantic type checking and strong Kleene evaluation explicit in the implementation. Use `unittest` so that installing the reference package is sufficient to run conformance.

The reference evaluator emphasizes transparent, portable semantics and fast iteration on fixtures. Python's annotations document internal contracts, while schemas and semantic validation enforce the external ones. Python numeric semantics use arbitrary-precision integers and finite binary floating point. The canonical encoder fixes ordering and rendering conventions within this profile. Any language-independent canonicalization or decimal profile should have independent compatibility vectors and a versioned contract.

Use a flat `kedgespec` package with responsibility-specific modules at this size. Ship the schemas both in the repository's public schema directory and in the installed package from the same source files. Treat provider coverage as declaration analysis. Authoritative effect admission needs explicit deployment and provider interfaces in a later milestone.
