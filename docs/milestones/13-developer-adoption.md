# M13 | Developer adoption and design-partner readiness

**READY_FOR_EXTERNAL_ADOPTION_EVALUATION**

M13 builds on the M12 release candidate at
`d34995dfc70b61b5154c02cbb52acc0bf8cdbd4e`. Start with
[Observe for governance reviewers, Compile for platform engineers, or
Assure for agent developers](../guides/adoption/README.md).

## Engineering changes

- The installation diagnostic checks the bundled editor schema, base
  dependencies and selected framework or OPA versions. The console
  entry point reports unsupported Python and failures loading mandatory
  dependencies. The bundled authoring schema is discoverable from the CLI.
- The YAML authoring front end locates unknown facts, invalid module input
  and repeated rule identities. Compile reports unsupported requirements
  with their source location when available.
- Observe consolidates artifact identities, mapped scope, finite witnesses,
  potential drift or discretion loss, unresolved mappings and visibility,
  revision discrepancies, missing provenance and next steps. The existing
  assurance classification and individual findings remain available.
- `plan --review` adds normalized rule and requirement changes, affected
  files, concrete witness inputs, authority uncertainty, revalidation
  candidates and the distinction between a preference-only change and a
  mandatory change. Source comparisons use the requested execution profile.
  The workspace path keeps approval bound to the exact saved plan.
- The [repository workflow example](../../examples/developer-adoption/README.md)
  compiles native projections, compares their content with reviewed
  fingerprints, runs portable conformance and reports authority expansion
  under read-only CI permissions. Repository owners can require code-owner
  review before separately managed deployment.

## Maintainer-run walkthroughs

Three new Python 3.13.9 virtual environments on macOS arm64 ran the
published instructions against a clean source snapshot. Package cache use
was disabled. A clock recorded completed shell checkpoints. Installation
time includes environment creation, package installation and the core
diagnostic. The first-result checkpoint starts after base installation.
It includes the Assure extras and its verification commands. These are
elapsed command times, with documentation reading and human interpretation
outside the clock.

| Task | Installation | First verified result after base install | End-to-end | Documentation pages | Assistance / unresolved errors |
| --- | ---: | ---: | ---: | ---: | ---: |
| Observe | 5.91 s | 0.43 s | 6.36 s | 2 | 0 / 0 |
| Compile | 5.53 s | 0.36 s to compatible projections | 6.10 s including change review | 2 | 0 / 0 |
| Assure | 5.40 s | 19.10 s including 14.33 s for extras and their check | 24.52 s | 2 | 0 / 0 |

Observe compared six cases and surfaced three potential authority drift
witnesses, one potential discretion loss, one reported revision mismatch,
and one unattributable decision. Compile returned
`READY_FOR_EFFECT_ADMISSION` and witnessed a contraction for
`protect-console`. Assure reproduced the refusal and the independently
admitted preference deviation in each native framework, then explained the
commit and inspected the resulting pending duty.

Before these walkthroughs, the source-to-source plan command passed
`--execution` to source resolution only. Compiling the transition with
the requested profile fixed the misleading coverage result. Direct use
with normalized NIR also needs an explicit governance unit, now supported
by the plan CLI. Additional verified friction included opaque errors for
misspelled facts and unknown module inputs, optional runtime discovery,
and the need to know where to find the installed schema. The new
diagnostics and instructions address those paths. The walkthroughs
completed without manual corrections. The final staged-source repeat
completed in 5.94 s, 5.72 s, and 23.22 s respectively. All 186 product
tests and five portable runner tests passed. The example CI's shell
steps passed locally and detected a changed generated policy fingerprint.
An independent source distribution build included the workflow, hashes
and adoption guides. Diagnostics returned actionable errors for missing
optional runtimes and the unsupported Python 3.9.6 on the test host.
This exercise measured fixture completion and elapsed commands. Participant comprehension and perceived
usefulness remain unmeasured.

## Design partners and next gate

The [participant packet](../adoption/participant-packet.md),
[study protocol](../adoption/onboarding-study.md) and
[design-partner packages](../adoption/design-partners/README.md) are ready.
No external participant session was conducted. The study requires
authorized recruitment, consent and the agreed data-handling process.
The [feedback workflow](../adoption/feedback.md) and
[adoption scorecard](../adoption/scorecard.md) record evidence and keep
unmeasured demand explicit.

1. Run the authorized independent walkthroughs and prioritize reproduced
   installation, documentation and mapping blockers.
2. Use reported platform failures to choose the next installation-matrix
   or integration work. The walkthroughs here covered macOS arm64.
3. Use design-partner evidence to review uncovered provider semantics.
   Exact-action normative approval and remote protected qualification
   remain separate from SDK workflow review and the local SQLite fixture.
   M10 cross-host qualification remains `BLOCKED_REMOTE_ENVIRONMENT`.

The M13 commit has no changes to the reference specification or frozen research artifacts. See [M12 qualification](12d-developer-release.md)
for the bounded external baseline.
