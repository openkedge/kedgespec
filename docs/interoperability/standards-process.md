# Proposed ACaC specification development process

ACaC is an open reference draft. The process below is a project proposal
for reviewing and qualifying interoperable implementations.

1. File a [public issue](https://github.com/openkedge/kedgespec/issues) for
   specification or implementation feedback. Include the exact draft
   version, profile, stable requirement IDs, and a minimal example.
   Use the [security reporting process](../../SECURITY.md) for suspected
   vulnerabilities and avoid posting confidential records.
2. Write extension proposals against the published semantics. Specify
   assumptions, observable behavior, unknown and exceptional outcomes,
   effects on prior profiles, security and disclosure considerations,
   and which independent components could implement the proposal.
3. Keep requirement IDs stable when clarifying their meaning. If a
   revision changes an observable contract, reserve new IDs and record
   supersession and migrations. Use independent version identifiers for
   reference drafts, transport, payload schemas, and conformance profiles.
   Use semantic versioning for released interfaces. The developer package
   remains a prerelease.
4. Review compatibility across modalities, data and digest domains,
   undefined features, evidence and trust, failure behavior, and existing
   vectors. Keep old suite inputs available. Add new profile versions
   for changed semantics and opt-in extensions for new optional claims.
5. Derive portable vectors from the proposed requirement with a written
   oracle. Obtain independent implementation evidence where practical
   and record disagreements, exclusions, and test scope. Record authorship
   so internally independent work and outside adoption are identifiable.
6. Accept a profile with a public decision, links to evidence, and
   explicit coverage boundaries. Report operational qualification only
   for an exact configuration with native enforcement and the claimed
   fault-domain tests. Re-check qualification when the protected profile,
   dependencies or deployment assumptions change.
