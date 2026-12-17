# Can a team manage agent controls with KedgeSpec?

**Self-review and proposed improvement plan · December 12, 2026**

Reviewed KedgeSpec `5f7cc00` and the adjacent KedgeFlow M22 checkout `9d43ef3`. The recommendations below are proposals. The [roadmap](../ROADMAP.md) tracks implemented milestones.

[Findings](#reproduced-findings) · [Delivery plan](#delivery-plan) · [Pilot measures](#how-to-decide-whether-to-expand) · [Reproduction](#verification-and-reproduction)

## Implementation status

The review and findings below describe the original checkout at `5f7cc00`.
The implementation now spans the local `0.9.0a5` candidate and the
`0.9.0a6.dev0` development series. The public quickstart remains at a2. [Local evidence](../qualification/m22d/results/agent-control-local.json)
identifies both wheel hashes, provider commits, test results and trial scope.

| Phase | Implementation and evidence | Remaining boundary |
| --- | --- | --- |
| A · `2f70fdb` | [Local plans](../spec/governance-lifecycle.md#workspace-plan-v04) and [20 cycles per profile](../tests/lifecycle/test_convergence.py). The [walkthrough](../examples/agent-controls-as-code/README.md) verifies reviewed repair. | Local filesystem trust. |
| B · `da5299a` | [Review and test](guides/review-and-test.md), reproducible [candidate](releases/0.9.0a5.md), 246 installed-wheel tests with no skips. | Hosted replay, protected runner and publication require external configuration. |
| C · `15627e2` | [One binding](guides/gateway-lifecycle.md). The CLI reached generation 2 after a lost response. It observed the real PostgreSQL authority and sent one install to a simulated gateway. | The separate [signed native replay](../qualification/m22d/README.md#native-control-replay) also adopted and recovered a reinstallation at a fixed authority epoch. Automated writer publication and retirement are unsupported. |
| D · `2ef7de0` | [Team operation](guides/team-operation.md). Two processes raced on PostgreSQL against the [signed native gateway](../qualification/m22d/README.md#shared-journal-with-the-signed-gateway). One installed and died. The survivor recovered with one query. A read-only role verified the restored journal. | One binding on one host. The native race uses empty inventory. A separate [restore](../qualification/m22d/README.md#restore-with-a-retained-hold-and-pending-duty) verifies a live PostgreSQL hold and pending consumer duty with a simulated gateway. Monitoring is opt-in. |
| E · `2d7492a` | [Operation adapters, package pins and external duties](guides/provider-portability.md). The original development wheel passed 254 tests without skips. The allocation package passed eight scenarios and five maintainer replays. Delayed and repeated proof preserved one historical escalation. | Zero independent participants. No authorized cross-host topology or independently authored new tool. |

The December 15 follow-up at `ed6b40a` passed 257 installed-wheel tests
without skips and reproduced all distribution artifacts. Gateway plans now
support offline display and comparison with PR review. Team cutover checks
all input pins and targets. Recovery rejects a historical deployment key
even when re-enrolled under a different name. In a separate promotion test,
two disposable environments used different journals and gateway doubles.
The destination rejected the source approval and a destination signature
for the source plan, applied its own approved revision once and converged.

The development wheel from `53bba31` passed 263 installed tests with
zero skips. The [brownfield workflow](guides/brownfield-adoption.md#adopt-an-existing-reservation-gateway)
can bind a finite assessment to an adoption-only plan. Missing or mismatched
installations block that plan. The [monitor](guides/team-operation.md#read-only-monitoring)
reports a pending operation even when the gateway has acknowledged it.
Operators can resolve private evidence references against the exact retained
inventory. Changes to the deployment journal during a check require a new
observation.

The development wheel from `03b8b2d` passed 265 installed tests with
zero skips. Two clean builds reproduced all distribution artifacts.
The [standalone provider kit](guides/provider-portability.md#review-an-offline-wheel)
now includes the Observe, Compile and Assure fixtures. Building its allocation
wheel twice with the source commit timestamp produced identical bytes.
The [maintainer test](../tools/smoke_provider_kit.py) ran all eight installed
scenarios and checked the registration pin. Altered evidence invalidated
an approved plan at generation zero. Restoring the original report allowed
one deployment and the next plan returned `NO_CHANGES`. Alternate lockfiles
retain their own reviewed package sets on refresh. The signed gateway race
again recorded one native installation and one recovery query.

The development wheel from `cb7d1fb` passed 272 installed tests with
zero skips. Seven regression tests cover changes during observation and
approval. [Local planning](../tests/lifecycle/test_lifecycle.py) rechecks
provider inputs before reporting a clean result. [Gateway planning](../tests/integration/test_binding_lifecycle.py)
rejects a changed journal or workspace and a sealed SQLite origin.
The [monitor](../tests/lifecycle/test_monitor.py) suppresses outdated recovery
instructions when another runner advances the journal. Two builds reproduced
the distribution and allocation wheel. The signed two-runner replay recovered
generation 2 with one installation, one recovery query and a fenced prior writer.

On December 16, all 20 jobs across nine GitHub push workflows passed at
`b5f72e6`. The [shared journal](https://github.com/openkedge/kedgespec/actions/runs/49658430717)
and [package preview](https://github.com/openkedge/kedgespec/actions/runs/49658430852)
ran there. The [disposable SQL workflow](https://github.com/openkedge/kedgespec/actions/runs/49658430731)
used the public KedgeFlow baseline `abfe6a4`. The separate M22 replay used
privately restored source on one host. The [local handoff](../qualification/m22d/local-handoff.md)
includes both source histories and the reproducible `b5f72e6` distribution.
Its [verification record](../qualification/m22d/results/local-handoff.json)
separates the GitHub runs from the local signed replay. Hosted M22 remains
unrun while the ten unpublished provider commits stay local.

The separate [M23 participant archive](milestones/23-independent-adoption.md#prepare-a-separate-participant-archive)
for `b5f72e6` reproduced with SHA-256
`2c880529f6d9804c73b477ae70cde12f36e4390b4a573e5f23d27e9d6b10b27d`.
Maintainer checks verified a witnessed expansion, a preference-only edit
and an unsupported approval against the same baseline. The archive omits
the private Git bundles. No participant results have been collected.

At `9995092`, [consumer enrollment](guides/provider-portability.md#settle-a-historical-external-duty)
binds each journal to its environment and protected trust file. The
[installed replay](../qualification/m22d/results/settlement-handoff.json)
passed 272 tests without skips, four additional settlement tests and 23 SQL
regressions. A valid proof for a different environment left the duty open.
The signed race again recovered generation 2 with one native installation
and one recovery query. The new private source archive has SHA-256
`cd069860b4465217990e0a6feef44183182e5c269dd8a4802f585d664fe73614`.
The separate participant packet reproduced twice with SHA-256
`ec766eb5de3b0fa2a09efd7184aa715d3651be6e73335de17c035fcaa183ace5`.
The push workflow results above apply only to `b5f72e6`.

The [framework replay](../qualification/m22d/results/framework-handoff.json)
at `d557972` passed 277 installed tests without skips. LangGraph rejects
caller-supplied outcomes and passes the original provider inspection to
the writer. Both helpers recheck parameters after inspection and return
an unknown outcome on a lost reply. Allocation provider 1.1.1 passed nine
installed scenarios, including response loss after commit and recovery by
original receipt in both frameworks. The signed PostgreSQL replay recovered
generation 2 with one native install and one recovery query. The separate
participant archive reproduced twice with SHA-256
`10fe68891ad64e6affc68edddf37e120780ce87787e64f8f28b473933e6ad9d7`.
These results cover disposable maintainer fixtures.

At `1d9f220`, [protected review](guides/review-and-test.md#review-both-input-sets)
compares both ends of a proposed change. A preference-only PR against
a stricter installation produced a witnessed expansion. The local
[workflow rehearsal](../qualification/m22d/results/review-handoff.json)
stopped before approval on that mismatch and on a wrong plan ID. With
the correct base and exact ID, the update reached generation 2 and the
clean rerun stayed there. Two builds reproduced the distribution. The wheel
passed 281 tests without skips, nine provider scenarios, 23 SQL regressions
and the signed two-runner recovery. The separate participant archive has
SHA-256 `b604d6387aeb2fb4d5b413f1f4ff3f790db930126b0bf1b3903221c4ee08d26f`.

The next external evidence is a consented [three-persona evaluation](milestones/23-independent-adoption.md)
and a completed [M22 operator handoff](../qualification/remote/README.md#m22-operator-handoff).
Use separate control, consumer and protected target hosts. Keep the peer service
and PostgreSQL co-located. Record the exact binaries, authorized interruptions,
revocation, delayed delivery, restore, observer results and operator acceptance.
Do not infer any of these outcomes from the disposable campaigns.

## Decision at the original review

**Make the next release earn trust in the plan.** A team should be able to review a change in an agent's authority, apply it once, verify what each target adopted, and get a clean second plan. Today the same configuration can produce contradictory coverage reports. A fresh plan can request approval and create a new generation for unchanged controls. Both issues appear before a team needs a remote backend.

The strongest reason to adopt KedgeSpec is already visible in the local examples. A reviewer can distinguish a preferred action from a permitted one, see which evidence and capacity it requires, and recover the original receipt and duty after a lost reply. Preserve that distinction as the product grows. The largest remaining engineering gap is connecting that behavior to installations a team can own and operate outside the examples.

**First audience** — A platform engineer and an agent developer responsible for one consequential tool. Start with the existing local SRE example for learning and one enrolled KedgeFlow PostgreSQL reservation for external deployment. The latter already has native evidence for difficult failure cases. Use independent trials to decide which second integration deserves investment.

**Success test** — A new team installs a pinned release, imports one existing control, reviews who gains authority, promotes it to a second environment, verifies a denial and a protected action, resolves a lost response, detects an out-of-band change, and repairs it through review. A second operator can explain every step from durable records. Neither operator edits a fixture or a database by hand.

## What the Terraform comparison means

Terraform gives reviewers a [saved plan and machine-readable change outcome](https://developer.hashicorp.com/terraform/cli/commands/plan), tracks [bindings to real objects](https://developer.hashicorp.com/terraform/language/state), and uses [locking on supporting backends](https://developer.hashicorp.com/terraform/language/state/locking). Its [provider lifecycle](https://developer.hashicorp.com/terraform/plugin/framework/resources), [import workflow](https://developer.hashicorp.com/terraform/language/import), [package checksums](https://developer.hashicorp.com/terraform/language/files/dependency-lock), and [user-authored tests](https://developer.hashicorp.com/terraform/language/tests) make those guarantees reusable. These are the comparison criteria for this review.

For agent control, the managed object should be **an installed control binding**. For example, a policy governing a particular tool at a particular gateway has a durable identity and a desired revision. A restart or a reservation is a separate runtime operation. Repairing drift must never repeat it. An action still needs current authorization, evidence and any operation-specific approval after the deployment plan has been approved.

| Operator question | What works here | Gap and consequence |
| --- | --- | --- |
| What changes for the agent? | [Typed declarations and modules](../spec/module-composition.md), native Cedar, guidance, rule mappings and [authority witnesses](../src/kedgespec/compiler/planning.py) | Review detail is optional. Bounded enumeration stops above 256 cases or outside its Boolean fragment. A reviewer needs explicit unknowns and a way to supply cases. |
| Will the plan converge? | [Saved plans](../src/kedgespec/lifecycle/plan.py), exact approval, generation checks, drift and interrupted activation recovery | Plain and reviewed coverage disagree. A fresh empty diff can cause a new deployment. See findings 1–3. |
| What is actually enforcing this rule? | The [local lifecycle](../spec/governance-lifecycle.md) loads Cedar and the harness together. [External adoption](../src/kedgespec/lifecycle/external.py) has signed records, inspection and recovery. | The workspace cannot manage the external profile. A local consumer load, a remote acknowledgement and proof at the writer answer different questions. |
| Can another operator take over? | [SQLite journal and compare-and-swap](../src/kedgespec/lifecycle/state.py), POSIX writer lock, [replaceable approval verifier](../src/kedgespec/lifecycle/approval.py) | Filesystem trust and an operator label suffice locally. Two independent runners lack shared deployment state, authenticated review and coordinated recovery. |
| Can we adopt and retire existing controls? | [Brownfield analysis](../spec/brownfield.md) retains native witnesses, source provenance and unresolved mappings. | Import produces review candidates. It does not establish exclusive ownership of a remote installation or handle moves, handoff and retirement with live obligations. |
| Can our own tool participate? | [Provider kit](../src/kedgespec/provider_kit.py), [registered allocation](../examples/independent-provider-trial/README.md), local module locks and external capability tiers | [OpenAI Agents](../src/kedgespec/adapters/openai_agents.py) and [LangGraph](../src/kedgespec/adapters/langgraph.py) governed helpers use `LocalRestart`. The independent developer still has to connect registration, invocation and lifecycle. |
| Can we prove what happened later? | [Local atomic composition](../examples/compositional-governance/README.md), [reasoning records](../spec/shared-reasoning.md), scoped operator commands and native recovery | External receipt-to-duty creation is demonstrated. External fulfillment and escalation, cross-host recovery and independently operated adoption remain open. |

## Reproduced findings

### 1. Coverage depends on a reporting flag · P0

I ran the same compositional restart workspace with and without `--review`. Both plans had the same compilation digest and activation status. Both the checksummed `0.9.0a2` and `0.9.0a5.dev0` wheels showed this discrepancy.

| Output | Plain plan | With `--review` |
| --- | --- | --- |
| `manifest.deployment_status` | `READY_FOR_EFFECT_ADMISSION` | `READY_FOR_EFFECT_ADMISSION` |
| `activation.status` | `READY` | `READY` |
| `changes.coverage.after` | `ANALYSIS_ONLY` | `READY_FOR_EFFECT_ADMISSION` |
| `changes.coverage.unresolved` | 7 entries | 0 entries |

[Workspace planning](../src/kedgespec/lifecycle/plan.py#L156) supplies the execution configuration and unit to the comparison only when review is requested. The manifest always uses the actual configuration. The [comparison](../src/kedgespec/compiler/planning.py) also compiles both revisions with the proposed provider inputs. Provider-only changes therefore need an explicit historical baseline. A CI check reading the nested coverage can disagree with an operator reading activation.

### 2. An unchanged workspace can deploy again · P0

Reapplying the original saved plan on the development wheel returned `ALREADY_APPLIED` at generation 1. Creating a **new** plan after a verified apply produced zero artifact changes, zero drift, four activation operations and another approval request. Approving and applying it returned `DEPLOYED` at generation 2. I reproduced the extra generation with the composed restart workspace on both wheels and the empty starter on the development wheel.

The [planner](../src/kedgespec/lifecycle/plan.py#L238) schedules activation whenever there are no gaps. The [apply replay check](../src/kedgespec/lifecycle/apply.py#L334) recognizes the previous plan ID. A fresh plan binds the new generation and observation, so its ID differs. This creates approval fatigue and obscures real changes. The test redeployed control artifacts. It did not repeat a restart.

### 3. A blocked plan can collect approval · P0

The [README declaration](../README.md#example-spec) validates. Its unit is `production-sre`, while plain `init` creates `sre`. After matching the unit, a stateless workspace correctly reported `UNSUPPORTED_OBLIGATION`. On the development wheel, `plan` exited 0, `approve` emitted `PLAN_APPROVED`, and `apply` rejected it with `UNSUPPORTED` at generation 0. **Enforcement held.** The risk is incorrect automation or human interpretation of the earlier steps.

Adding `--execution` alone still left three gaps. The bundled profile expects a restart-only mandate, trusted health evidence and a reservation. The quickstart should distinguish the concise syntax example from an executable example and take the latter through a real denial, a successful change and a clean second plan.

### 4. The external provider has its own lifecycle · P1

I passed the [M22D fixture](../qualification/m22d/run.py) inputs for `m22d-alpha` to the compiler. It reported `READY_FOR_EXTERNAL_STATIC_PROFILE` and deployment qualification `UNQUALIFIED`. Planning with the same execution document in a local workspace failed with `$.version: '0.4' was expected`. [Compilation](../src/kedgespec/compiler/pipeline.py) accepts external v0.5, while [workspace loading](../src/kedgespec/lifecycle/workspace.py) validates v0.4 and the [workspace schema](../schemas/workspace-v0.4.schema.json) fixes two targets and a local pointer.

That rejection protects a real boundary. Accepting the schema alone would leave the wrong activation protocol in charge. Reuse the existing external adoption journal and native proofs behind a target-specific lifecycle.

### 5. Release and qualification evidence have diverged · P0 for distribution

The [README](../README.md#quickstart) points to the published `0.9.0a2` baseline. The [release workflow](../.github/workflows/public-prerelease.yml) accepts a2/a3. The [package](../pyproject.toml) identifies `0.9.0a5.dev0`. The [distributed workflow](../.github/workflows/distributed-composition.yml) pins an earlier provider commit. The [M22D evidence](../qualification/m22d/results/manifest.json) separately identifies implementation `80be19d` and delivery `9d43ef3`. A reader cannot infer which of the newer capabilities they can install from the headline.

The [M22D report](milestones/22d-external-composition.md) supports a narrow same-host result. The [M23 report](milestones/23-independent-adoption.md) records five prepared maintainer runs. Those timings measure fixture execution. Human time to first value, integration effort and independent recovery success are still unmeasured.

## Delivery plan

The sequence assumes two engineers, one on lifecycle and one on integrations, with part-time release and operator review. Weeks are planning estimates. External access and independent participants are separate dependencies. Start the [M23 evaluation](milestones/23-independent-adoption.md) as soon as authorized, using an identified build. Record a baseline before guiding users through any new workflow.

| Order | Proposed outcome | Lead | Window | Depends on |
| --- | --- | --- | --- | --- |
| A | Trustworthy local plans and one complete walkthrough | Lifecycle + developer experience | Weeks 1–2 | Current fixtures |
| B | Reviewable tests and a reproducible candidate | Integrations + release | Weeks 2–4 | A for release |
| C | One addressable external binding, with recovery | Lifecycle + KedgeFlow | Weeks 3–7 | A, exact provider evidence from B |
| D | Two operators safely promote and recover one binding | Platform + operator | Weeks 6–10 | C state and identity contract |
| E | Independent tool integration and operational proof | Integrations + design partners | Weeks 8–12 and beyond | B for trials, C and D for deployed proof |

### A. Fix the planner first

Ship these as small pull requests in order. Each starts with a failing characterization test.

1. **Unify coverage.** Pass the resolved desired compilation into the comparison. Take prior artifact, capability and coverage facts from the last verified manifest. Compare source semantics separately. Label a synthetic empty first deployment and an unavailable baseline explicitly. A source-to-source comparison should label any shared provider assumptions. Test both flags, execution-only edits, provider-only edits and unavailable prior source in [lifecycle tests](../tests/lifecycle/test_lifecycle.py) and [review tests](../tests/test_developer_adoption.py). Pass when reporting flags change only explanatory detail, with identical deployment facts and blockers.
2. **Classify the intended operation.** Add a versioned plan disposition and persist the verified configuration and dependency lock identities needed for comparison. Evaluate blocked or pending recovery first, then missing installation, drift, changed desired state and verified equality. A clean result requires matching identities, current verified observations and no unresolved impact. An identical artifact list alone is insufficient. Apply rechecks under the writer lock. A stale clean plan cannot suppress newly detected drift.
3. **Make CI and approvals use the same disposition.** Version the [plan schema](../schemas/governance-plan-v0.3.schema.json) and CLI contract together. Preserve current JSON and exit behavior by default during migration. Add opt-in detailed exit codes, a concise summary and a command to render the saved plan without recomputing it. Refuse deployment approval for blocked and empty plans. Keep review acknowledgements separate. Honor existing exact receipts for recovery, require a fresh plan when changing schema, and never silently translate an approved digest.
4. **Join the quickstart paths.** Keep the compact README example for validation. Ship a complete, locked local starter derived from the [flagship](../examples/agent-controls-as-code/README.md). Include matching unit, sample cases, enrolled disposable target, expected output and cleanup. Run the walkthrough in CI from the wheel and extracted examples outside the repository. The user should see the denied action, rule ID, approved deployment, one committed operation, receipt, pending duty, clean plan, drift and reviewed repair.

Proposed contract for workspace plans with `--detailed-exitcode`. Source-only comparisons remain speculative and cannot be applied.

| Disposition | Exit | Approval and effect on deployment |
| --- | --- | --- |
| `NO_CHANGES` | 0 | No approval or activation. Preserve generation, release, policy epoch and operational records. Allow an audit entry. |
| `CREATE`, `UPDATE`, `REPAIR` | 2 | Show exact target changes and require approval. A repair must cite observed drift. |
| `BLOCKED`, `RECOVERY_REQUIRED` | 3 | No approval or activation. Show the rule, target, cause and next safe step. |
| Invalid input or command failure | 1 | Do not emit an actionable plan. |

**Exit test.** Repeat plan and apply 20 times on the empty, stateless, modular and composed workspaces. Each stays at generation 1 after initial deployment. Replaying the original plan still works. Alter the active artifact, change a dependency pin, interrupt activation and change a budget with outstanding holds in separate runs. None may report clean. Restore through the reviewed path and require convergence again.

### B. Give reviewers a useful change report and a release they can reproduce

- **Plan review.** Show each affected principal, action, resource and scope, the rule and source location, approval or evidence changes, budget impact, pending duties and adoption status. Group authority expansion, contraction, preference-only changes and unresolved comparisons separately. Include the replayable case and analysis bounds. A tenet edit may change guidance while keeping mandatory authorization intact.
- **User tests.** Add a proposed `kedgespec test` over the existing case format and evaluator. Support expected authorization, preferred alternatives, missing evidence, capacity refusal and post-commit duty assertions. Default to offline evaluation. Require an explicit disposable profile for native effects. Include examples where unknown evidence and unsupported coverage must remain visible.
- **Repository automation.** Generalize the [read-only PR example](../.github/workflows/governance-review-example.yml) to take a workspace and the base and proposed source, lock and provider inputs. Test a PR that changes only a provider. Publish a redacted summary. A protected deployment job must produce a fresh environment-bound plan, disclose any difference from PR review, and require its own exact approval before applying.
- **Distribution.** Generate the release matrix, CLI catalog and compatibility page from a reviewed record keyed by package hash, source, provider commit, profile and evidence scope. Keep the public baseline, development candidate and research artifact distinct. Prepare a new immutable candidate with a matching workflow, checksums, install commands and upgrade notes. Add a dedicated hosted M22 replay that checks both upstream pins and fails explicitly when unavailable.

I removed `protect-primary` from a scratch copy of the README declaration. The development wheel's `plan --finite --review` produced one expansion witness and one coverage gap. The proposed PR summary would render those results as follows.

> **Blocked · Authority expands**
>
> With `instance_unhealthy=true`, `sre-agent` can now restart `instance-primary` in production under the snapshot rules. Removing `protect-primary` changed the decision from denied to allowed.
>
> The stateless target cannot track the five-minute `verify-recovery` duty. Deployment remains blocked.
>
> The restart preference is unchanged. No operation has been approved or executed.

**Exit test.** A clean runner installs the candidate, reproduces the four local scenarios from A, catches an intentionally broadened mandate, and reports an unenumerated comparison as unknown. The release job checks the pinned optional integrations with zero unexpected skips. Hosted M22, independent use and cross-host status each require separate evidence. A local-only release can ship with the other rows visibly unqualified.

### C. Manage one external installation end to end

**C1 — Establish ownership before writes.** Extend deployment configuration outside the normative language. Start with one binding, for example `prod/reservations/gateway-a`. Persist its logical address, immutable provider installation identity, tenant and conflict domain, owner, artifact and configuration digests, generation, last verified observation, pending operation and evidence references. Enforce one owner per native installation within a backend. Preserve the existing Cedar and harness activation group. Add a read-only state listing and a per-binding inspection view.

**C2 — Add adoption and safe removal.** Extend [brownfield assessment](../docs/guides/brownfield-adoption.md) with a reviewed binding step. Read the native identity and authority, show differences and unresolved rules, then record ownership without changing the remote target. Prove the next plan is empty when equivalent. A move preserves identity and history. Removal requires explicit handoff or revocation, a review of lost protections, and a disposition for holds, receipts and duties. Block unsupported retirement. A deleted YAML entry must never silently remove a guard.

**C3 — Connect provider lifecycle operations.** Introduce a versioned interface for observation, proposed changes, preparation, activation, verification and query-only recovery. Implement it first for the local group, then for [KedgeFlow adoption](../src/kedgespec/lifecycle/external.py). Use the [M22 enrollment](../src/kedgespec/adapters/kedgeflow/m22.py) and [native client](../src/kedgespec/adapters/kedgeflow/native.py). Bind the reviewed external subplan and prior installation digest to the parent plan. Keep credential material out of both. A trusted operator supplies the signed native records. Revalidate their scope and the observed head before writing.

**C4 — Make partial adoption explicit.** Persist intent before invoking a provider. Report desired, installed, acknowledged and independently verified status per binding. A gateway acknowledgement only establishes its stated coverage. Require separate writer evidence for protected execution. For changes spanning targets, verify enforcement before expanding tool visibility. For contractions, close the authority path and revalidate outstanding grants. If a provider lacks a safe ordering or fence, block that rollout. Preserve partial progress and query the original operation after interruption. Returning to an earlier policy requires a new reviewed plan.

**Exit test.** In the pinned disposable topology, adopt an existing installation, reject a second owner, change policy, lose the response after install, restart the CLI and recover the exact installation. Simulate a stale acknowledgement and a changed provider head. Both must prevent verified success. Exercise a real denial and one authorized reservation independently of rollout. Confirm one original receipt and one duty through redelivery, retained capacity on unknown outcome, and no second business mutation during reconciliation. Keep the unsupported native lease deadline and split-store consumption cases blocked.

### D. Support team operation without weakening the local profile

1. Extract a backend contract from [StateStore](../src/kedgespec/lifecycle/state.py). Keep local SQLite as default. Pilot a shared PostgreSQL **deployment journal** with workspace lineage, transactional generation checks, a fenced writer, immutable release references and an append-only event history. Leave target receipts, approval consumption and capacity under their existing authoritative writers. A shared journal alone does not make a local filesystem pointer remotely deployable.
2. Implement an authenticated verifier behind `ApprovalVerifier`. Bind reviewer identity, role, environment, exact plan, expiry and revocation to the receipt. Separate author, reviewer, deployer and recovery privileges where required. Keep plan approval independent of the grant to execute one runtime operation. Preserve the original verifier and approval evidence across interruption.
3. Promote the same pinned inputs from staging to production. Reobserve, replan and approve separately in each environment. Add a dry-run migration from verified local state with a backup, identity checks and one cutover owner. Refuse migration of unresolved deployments. Restore to an isolated backend, reconcile native heads and liabilities, then explicitly enable writes.
4. Expose scheduled read-only drift checks for deployment state, provider capability and runtime adoption. Route stale acknowledgement, unknown outcome age, outstanding capacity, duty backlog and missed deadlines to named operators. Link each diagnostic to scoped evidence and a recovery command. Keep automated repair disabled in the first release.

**Exit test.** Two independent runners race from one generation. Only one publishes. Kill the winner after a native write and let the other recover by observation. A stale writer, expired approval, wrong environment and restored older journal cannot authorize a new write. Verify the audit trail from a separate reader. Exercise backup and restore with a pending duty and a retained hold.

### E. Prove portability and independent adoption

- **Provider author.** Replace the restart-specific adapter dependency with a narrow governed-operation interface. Keep type and parameter checks, current admission, original-operation identity and receipt lookup provider-owned. Use the existing allocation action as the second implementation in both framework helpers. Then ask an independent developer to integrate one previously unseen tool without editing KedgeSpec core.
- **Package author.** Extend the existing local lock with an operator-approved provider package digest, compatibility range and test evidence. Support an offline mirror and explicit upgrades. Run conformance against installed packages. Missing cases leave the profile unqualified. Delay a public registry until independent authors demonstrate reuse.
- **Operator.** Extend the external duty consumer through authenticated fulfillment, deadline handling, deduplicated escalation and restart recovery. A delivery acknowledgement cannot discharge a duty. Test duplicate, delayed and out-of-order delivery against historical receipts.
- **Independent qualification.** Run the three existing M23 personas with consent and sanitized outputs. Separately complete the [remote handoff](../qualification/remote/m22-environment.example.json) with authorized hosts, identity owners, clocks, writer inventory, observers and permitted faults. Keep the PostgreSQL target and peer-authenticated service co-located. Separate the control and consumer hosts. Exercise interruption, revocation, delayed delivery and restore with independent target observations.

**Exit test.** All three participants record an outcome, including failures and assistance. An independently written adapter passes its declared scenarios and refuses one unsupported combination. The cross-host result names the exact topology, binaries, fault cases, observations and accepting operator. An absent participant or environment stays explicitly pending.

## How to decide whether to expand

These are proposed pilot thresholds. Report raw counts for small samples. The existing fixture timings are unsuitable as human baselines.

| Measure | How to collect | Decision |
| --- | --- | --- |
| Plan reliability | Run A's repeated cycles plus changed-state controls on every candidate | Require zero false clean results, contradictory readiness reports and needless deployments. |
| First useful result | Time from receiving the artifact to correctly explaining a real allow/deny discrepancy | Target 15 minutes without maintainer intervention for the application developer. If missed, address the observed blocker before adding another framework. |
| Review comprehension | Give each M23 participant an expansion, preference edit and unsupported requirement | Require all three to identify what is enforceable and what remains unknown. Record help and retest misses. |
| Provider effort | Track elapsed time, application changes, core patches and recovery steps | Target one working external tool in one engineer-day with zero core edits. Otherwise simplify the SDK first. |
| Operational recovery | Record each injected fault, terminal proof, physical effect count, held capacity and duty count | Require zero duplicate effects, premature releases or lost duties. Unknown outcomes must stay visible until resolved. |
| Continued use | Ask pilot teams to make a second real policy change and have another operator review it | Seek two independent teams completing the cycle twice before expanding the provider catalog. |

**Defer** a new language, a hosted dashboard, a general registry and automatic remediation. The [existing YAML decision](decisions/0011-yaml-authoring-and-installed-providers.md) and provider model are sufficient to test the core proposition. Revisit these investments when an independent team identifies a concrete bottleneck.

## Verification and reproduction

I checked the local wheel hashes against the a2 release checksum file and the [M22D manifest](../qualification/m22d/results/manifest.json), then loaded each package from a separate temporary directory with CPython 3.13.9 and Cedar 4.12.2. The workspace's pre-existing CLI reported `0.4.0` and source-path metadata reported `0.8.0a5`. The findings above use the identified wheels. KedgeSpec product source and schemas matched the recorded development implementation `bf5468c`. I used the tests at `5f7cc00`.

- The development wheel ran 231 discovered tests. **225 passed, 6 skipped, 0 failed.** The skipped tests require OPA, LangGraph or the OpenAI Agents SDK.
- The lifecycle, compositional governance and modular flagship demos passed locally. The M22D consumer model explored nine states and detected both expected faulty variants. I verified all 17 retained KedgeFlow evidence checksums and the implementation tree.
- This review did not rerun the native PostgreSQL and signed issuer campaigns, check live hosted workflow status, deploy across hosts or conduct user sessions. Native claims refer to the recorded evidence. I did not modify the frozen research artifacts.

### Reproduce findings 1 and 2

From the repository root with a reviewed wheel installed, run the following in a POSIX shell with `jq`. The example uses a disposable local directory. It does not invoke a business action.

```sh
set -eu
run=$(mktemp -d)
ws="$run/workspace"
kedgespec --version
kedgespec init --workspace "$ws" --execution
cp examples/compositional-governance/governance.json "$ws/governance.yaml"
cp examples/compositional-governance/provider.json "$ws/execution.yaml"

kedgespec plan --workspace "$ws" --out "$run/plain.json" > /dev/null
kedgespec plan --workspace "$ws" --review --out "$run/review.json" > /dev/null
jq '{compilation, activation: .activation.status, manifest: .manifest.deployment_status,
     comparison: .changes.coverage.after, gaps: (.changes.coverage.unresolved | length)}' \
   "$run/plain.json" "$run/review.json"

for pass in first second
do
  plan="$run/$pass.json"
  kedgespec plan --workspace "$ws" --review --out "$plan" > /dev/null
  jq '{expected_generation, drift, artifacts: .changes.changes.artifacts,
       operations: .activation.operations}' "$plan"
  kedgespec approve --workspace "$ws" "$plan" --plan-id "$(jq -r .id "$plan")" > /dev/null
  kedgespec apply --workspace "$ws" "$plan" > "$run/$pass-result.json"
  jq '{status, generation}' "$run/$pass-result.json"
done
```

After A, change the second pass to assert `NO_CHANGES` and skip approval. Assert the original generation remains active. Keep a separate regression for replaying the first saved plan.
