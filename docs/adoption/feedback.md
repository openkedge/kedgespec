# Adoption feedback and integration priorities

For public reproducible feedback, use the repository's adoption or
specification issue template. Include the quickstart and command, product
and provider versions, OS and architecture, observed versus expected
results, and a public or redacted reproduction. For a suspected
vulnerability, use the [security process](../../SECURITY.md). Participant
feedback and private operational context should go through the previously
approved study channel.

Triage reproducible onboarding blockers before expanding provider coverage.
Classify installation, authoring, assessment, compatibility and operational
issues by observed evidence and impact. Record when the report was
reproduced, how it was resolved, the revision containing the fix, and
whether the supplied reproduction passed again. Preserve stable
requirement IDs and historical conformance vectors. Use the
[specification contribution process](../interoperability/standards-process.md)
for proposed requirements, profile and capability changes, new vectors,
interoperability defects or independent implementation reports.

## Integration demand matrix

Demand is unmeasured for these candidates. Maintenance and fit are
engineering estimates. Future selection needs observed developer demand,
reproducible fixtures and documented fit.

| Candidate | Demand | Semantic fit | Native access and reproducible test | Independent enforcement | Maintenance and existing coverage |
| --- | --- | --- | --- | --- | --- |
| Existing SDK and LangGraph tools | Unmeasured | Scoped tools, preference feedback and proposals | Current pinned public SDK interfaces; existing local fixtures | Cedar and protected local target remain independent | Low incremental work with the current pinned integrations |
| Additional Cedar or OPA policy fragments | Unmeasured | Potential fit if the native construct has an exact mapping | Public engines; requires mapped fixtures and negative coverage cases | Control-plane decisions; effect guarantees depend on target | Medium; existing coverage is bounded |
| Additional exact-action approval authority | Unmeasured | Typed requirements already exist; protected local coverage is missing | Requires enrolled provider interface and scoped, reproducible approval fixture | Must bind issuance, consumption and scope at the protected boundary | Medium to high; SDK workflow review covers a separate role |
| Other orchestration frameworks | Unmeasured | Potential fit for tool mapping and feedback | Needs a pinned native invocation path and model-free fixture | Depends on independent gateway and target | High; two framework integrations already exercise the reference composition |
| Remote protected targets | Unmeasured | Scope depends on the operation contract and failure domain | Requires access to disposable pinned infrastructure and isolated fault domains | Requires target-side mediation, evidence, coordination and recovery | High; local SQLite and the bounded historical SQL leaf cover narrower cases |

Market demand for untested categories remains a hypothesis. Use actual
study blockers or design-partner tasks to prioritize extensions.
