# Declarative governance lifecycle

KedgeSpec uses four related identities in a local workspace.

| State | Source of the state | Identity and scope |
| --- | --- | --- |
| Declared | Source file configured by the workspace | Governance unit, revision, canonical source digest, NIR semantic version, and declared owner |
| Compiled | Compiler's validated projections | Compiler and provider profiles, manifest digest, artifact byte digests, rule mappings, coverage, and assurance |
| Deployed | SQLite's last successfully verified activation | Generation, transaction and plan IDs, approved manifest, declaration, provider identities, and last verified observations |
| Observed | Fresh inspection of the active pointer and artifacts | Reported revision, measured artifact bytes, provider/runtime profile, and local load status |

Effective runtime governance is separate. Evidence expiry, authority changes, and shared budget consumption can change an individual decision without changing an active configuration. Runtime evaluation continues to derive authorization from validated evidence and local active policy. The local profile covers stateless policy evaluation.

## Workspace, plans and approval

`init` creates a POSIX local workspace with separate source and provider files, a declared owner, a governance unit and environment, target instances, and a state location. The unit and environment derive a stable workspace identity. Use a distinct pair for each independent workspace. The workspace configuration digest also covers ownership and deployment paths. Reinitialization with the same settings preserves existing files.

A workspace plan compares the desired declaration, the recorded deployment, freshly observed state, and a newly compiled manifest. Its deterministic ID covers the workspace configuration, source and provider identities, all generated artifact digests, expected generation and observations, findings, activation operations, and revalidation requirements. Journal times and release transaction IDs are assigned separately. The transition logic reuses source-to-source planning and adopts the last verified artifact identities as its deployment baseline. Unavailable prior source leaves semantic relationships `UNDETERMINED`.

`approve` requires the full plan ID as an explicit confirmation and records the action in the workspace SQLite journal. The saved plan describes the requirement for approval. The journal carries approval for that exact ID and compilation. Recomputing a digest after an edit establishes a different plan identity. Local filesystem permissions are the trust boundary. The operator label is attribution supplied under that trust model. An approval record conveys no enterprise identity authentication or cryptographic signature. An approval-verifier interface allows a later implementation to use a different trust model.

## Workspace plan v0.4

The development CLI writes a [versioned workspace plan](../schemas/governance-plan-v0.4.schema.json).
The workspace format, compiled profiles and lifecycle journal retain their
own versions. The plan compares the proposed compilation with the recorded
manifest. Only the source comparison uses an empty declaration on first
deployment. Missing prior source leaves authority unknown while the manifest
still supplies artifact and coverage differences. A comparison between two
files uses the same provider configuration for both and has no deployment
authority.

`--review` adds detail and can change the saved plan ID. It leaves the
compiled coverage, workspace blockers and disposition unchanged. Use
`plan --workspace DIR --review --finite --out plan.json --format text`
to see a summary and save the complete JSON. `show plan.json` verifies
the saved content and summarizes it offline. `show plan.json --format json`
prints the complete plan. These checks do not authenticate its author or
confirm current provider state. Review the complete plan before approving.

For a local deployment, `changes.review.baseline_inputs` records fingerprints
from the last verified manifest and its verification record. Gateway plans
record `baseline_inputs` from the previously verified journal release. A
missing prior record contributes no fingerprints. The comparison command
reports proposed differences separately from the deployed base. With
`--check-deployed-base` a different or unavailable predecessor prevents a
changing plan from passing the comparison. Generation zero has no recorded
predecessor. Clean plans still require the exact proposed inputs. Apply
revalidates the recorded fingerprints before a new deployment. Generate
fresh plans to use this check, since the new fields affect the plan ID.

| Disposition | With `--detailed-exitcode` | Next step |
| --- | --- | --- |
| `NO_CHANGES` | 0 | No approval. Apply rechecks observations and inputs under the lock and leaves the verified deployment unchanged. |
| `CREATE` | 2 | Review the first deployment and approve its exact ID. |
| `UPDATE` | 2 | Review changed declarations, inputs or compiled artifacts. |
| `REPAIR` | 2 | Inspect drift and any desired changes together. Approve the exact repair. |
| `BLOCKED` | 3 | Resolve the listed gaps and replan. Approval is refused. |
| `RECOVERY_REQUIRED` | 3 | Resolve the pending activation with its original approval and replan. |
| Invalid command or input | 1 | Fix the error. Do not use a previous output file. |

Default plan output is JSON and a successfully generated plan exits 0
regardless of disposition. Detailed exit codes and text planning apply to
workspace plans only. Use a fresh output path in CI. Plan creation appends
an audit record even when clean. Replaying an already deployed saved plan
retains the separate `ALREADY_APPLIED` result.

The verified deployment record binds workspace configuration, provider
configuration and dependency lock identities. A changed pin requires review
even when the generated bytes match. Current liabilities are checked again
at apply. Unchanged controls with compatible open duties or holds can be clean.
Before reporting a clean plan, the planner resolves the reviewed inputs
again after observing the active providers. A change during inspection
requires a new plan. Apply also resolves those inputs after inspection,
including when replaying a previously deployed plan.

**Upgrade.** Generate fresh plans for approval and apply. Saved v0.3 plans
cannot be silently converted to v0.4. Pending activations continue through
the existing recovery path using the original receipt. A verified deployment
without recorded input pins shows `UNRECORDED_INPUTS` and needs one reviewed
update to establish its baseline. Preserve existing state and release history.

## Prepare, activate, verify

A POSIX writer lock coordinates cooperating local commands. SQLite uses transactional compare-and-swap and durable operation intent. The writer revalidates the source digest, provider configuration, compiled manifest, generation, and relevant current observations against the approved plan. Any unresolved mandatory coverage prevents preparation. Verified inputs are retained as immutable-by-convention release directories.

The local provider lifecycle contract supports inspection, preparation, and verification of exact artifact identities. Cedar loads and validates the real native policy and schema. The harness validates and loads the actual governance bundle and exposes its SDK through the active consumer. Both providers form one activation group. The coordinator stages and synchronizes the complete release and atomically replaces one active-generation pointer. The coordinator owns activation and discards incomplete staging directories. Previously published releases are retained for diagnosis and history.

Verification resolves the new pointer and loads both provider artifacts. The verified deployment and its observations are then committed together. A caller pins one pointer for one authorization or harness load. The consumer checks that the pointer corresponds to the recorded verified deployment and checks the approved artifact contents. During an unresolved switch the consumer can fail closed. Previously started evaluations can finish against their pinned verified generation. This arrangement establishes local configuration coherence for the reference consumers. Independent process adoption, remote atomicity, target-side revocation and coordination of effects are outside this profile.

## Recovery

An interrupted or uncertain operation leaves durable intent. Inspect the state with `refresh` and the journal with `records`. Run `recover` with the workspace explicitly selected.

- If the pointer exactly matches the known prior observation, recovery records an aborted transition. The recorded deployed generation remains the last verified one.
- If the pointer refers to the approved intended generation, recovery reloads both providers and completes the recorded deployment only after successful verification.
- If the pointer is unfamiliar or verification still fails, recovery reports `RECOVERY_REQUIRED`. Investigate the recorded observations and artifact digests. Repair the already-approved intended generation from trusted exact artifacts and inspect again before recovery. Treat selection of a different policy as a separate reviewed transition.

Recovery only observes and records the pointer. It performs no automatic rollback. External state changes can invalidate the assumptions of an in-progress operation. Filesystem guarantees require a local POSIX filesystem with atomic same-directory replacement and usable synchronization.

## Refresh, drift, and proposal revision

`refresh` persists new observations and findings while retaining the last verified deployment. `drift` reports fresh observations and comparison without replacing the recorded deployment. Findings distinguish artifact byte changes, unexpected generations or revisions, missing artifacts, capability mismatches, unknown state, and supported structural normative changes. Each finding names a provider and includes available expected and observed grounds. A changed harness bundle can yield a structural normative finding if its own source still validates. Digest comparison alone cannot establish semantic equivalence or intent.

`authorize` evaluates against the independently loaded current Cedar generation. A historical planning revision is optional audit context. The result attributes the planning revision, current authoritative revision, evidence content, and native control-plane judgment separately. A historical proposal can be allowed when still permitted under the current revision. Current prohibition yields native denial. Unresolved applicable mandatory evidence yields execution rejection.

The v0.3 lifecycle records are separate from the versioned normative judgment schemas and can be explained independently or alongside them. Their dependencies tie preparation, verification, recovery, and revalidation to actual plan, artifact and evidence identities.

## Effect-aware activation and approval continuity

Workspaces initialized with `--execution` carry a separate v0.4 provider profile. Their plans bind the NEC and effect compilation manifest. The installed NEC participates in release integrity and verification. The durable policy epoch advances on enforcement projection changes. The executor shares the workspace writer guard with apply and recovery.

The v0.4 state records the original approval mechanism and exact lifecycle receipt ID before preparation. Recovery with an external approval verifier requires that same configured mechanism and exact verifiable receipt. A missing verifier or mismatched receipt keeps recovery pending even if a separate local approval exists. Older pending records may recover locally only where durable causal references reach their recorded local approval. The Python recovery interface accepts a replaceable verifier, while the standalone CLI uses the local mechanism. [Admission semantics](admission-semantics.md)
