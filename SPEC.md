# Agent Controls as Code — Reference Specification v0.1

This independently implementable draft defines a reference convention for governing autonomous agents. KedgeSpec supplies one implementation. The conformance exchange supports other compilers, gateways, execution targets, and reasoning systems.

## Terminology

| Term | Meaning in this specification |
|---|---|
| Governed autonomy | Delegated choice within independently enforceable constraints, with accountable effects and follow-up. |
| Normative specification | Versioned declaration `N = (H, M, T, O)` of hard policies, mandates, tenets, and obligations. |
| Mandate | Delegated permission scoped by principal, action, resource, and context. |
| Hard policy | Applicable mandatory condition or explicit prohibition with precedence over a mandate. |
| Tenet | Contextual discretionary guidance about alternatives and their relative desirability. |
| Obligation | Duty created by a matching event, with a responsible subject, deadline, fulfillment evidence and disposition. |
| Normative judgment | Typed proposition and verdict with provenance, temporal scope, dependencies and public supporting grounds. |
| Normative fragmentation | Duplicated or independently evolving representations of an intended declaration across planes. |
| Authority drift | Difference between effective mandatory authorization and the intended applicable authority. |
| Discretion loss | Mandatory exclusion of an admissible alternative under aligned scope, facts and authority. Candidate omission is a separate observation. |
| Modality confusion | Substitution of one normative category for another, such as a preference supplying authority. |
| Semantic drift | Difference in meaning relative to a reference under the same inputs and assumptions. |
| Revision divergence | Planes describe or use differing revisions. Semantically equivalent projections can diverge in revision. |
| Justification fragmentation | Relevant grounds are scattered across components without shared identities or dependency links. |
| Protected effect | State transition inside a declared writer and trust boundary that independently validates admission. |
| Capability-aware projection | Translation to a plane under explicit coverage, input bindings and provider conditions. |
| Semantic coverage | Evidence that a source requirement has a meaning-preserving projection within a stated domain and boundary. |
| Governance reconciliation | Comparison of declared, approved, recorded and observed state followed by recorded resolution or an explicit unresolved outcome. |

These conventions scope established terms such as mandate, authorization, drift, and obligation to this architecture.

## Normative language

Bold **MUST**, **MUST NOT**, **SHOULD**, and **MAY** express requirements, recommendations and permissions for an implementation. Code-formatted operators belong to a governance declaration.

| Operator | Meaning |
|---|---|
| `MAY` | Delegates authority within a selector and guard. |
| `MUST` | Supplies a hard condition when its rule applies. |
| `MUST NOT` | Supplies a hard prohibition when its rule and prohibited condition apply. |
| `SHOULD`, `SHOULD NOT` | Define contextual preferences among alternatives. Deviations remain discretionary. |
| Event-triggered obligation | Defines a duty over a trace when its declared trigger occurs. |

## CORE

A candidate action identifies a principal, action type, resource, parameters and scope. An operation associates a stable request identity with a canonical action plus its workload, target incarnation/version and relevant preconditions. Governance context includes a declaration revision, time, evidence, delegated identity and relevant history.

In a complete world `w`, let `G(w,a)` be the disjunction of matching mandate guards. Let `B(w,a)` be the disjunction of matching hard breaches. A breach is the rule guard conjoined with the negation of a `MUST` condition or with the truth of a `MUST NOT` condition. An empty disjunction is false. The mandatory predicate is `A(w,a) = G(w,a) ∧ ¬B(w,a)`. Authority proof, exact preconditions, or other requirements can still be outstanding before admission.

- **CORE-001** — A caller without a potentially applicable mandate **MUST** receive a negative mandatory verdict.
- **CORE-002** — A known hard breach **MUST** defeat every matching mandate. Tenet-only changes **MUST** preserve mandatory verdicts and requirements. Preferences **MUST NOT** supply missing authority.
- **CORE-003** — An implementation **MUST** distinguish coherent uncertainty from invalid evidence and report outstanding applicable requirements independently of the snapshot verdict.
- **CORE-004** — Pairwise preference **MUST** expose supported directions, incomparability, conflict and uncertainty. Cycles **MAY** remain unresolved. An extension that resolves cycles **MUST** disclose its rule and preserve admissibility.

Let `W` be the nonempty set of completions consistent with coherent evidence. The exact guaranteed-admissible and possibly-admissible sets quantify `A(w,a)` over all and some completions, respectively. A computable approximation may return a subset of the guaranteed set and a superset of the possible set. Strong Kleene composition is one conservative method and can miss implications that require reasoning over correlated facts. An uncertain or invalid input cannot authorize a protected effect. An arbitrary preference graph need not be transitive. SCC condensation is an optional choice procedure with its own tie and ordering rules.

## Logical planes

```mermaid
flowchart LR
    D[Versioned declaration] --> P[Capability-aware projection]
    P --> A[Agent deliberation and proposal]
    P --> C[Independent control and accounting]
    P --> E[Protected enforcement]
    A -->|operation and evidence references| C
    C -->|verified decisions and requirements| E
    E -->|observed effect or uncertainty| R[Reconciliation and typed judgments]
    R -->|scoped observations and explanations| A
```

The agent plane discovers evidence, evaluates snapshot feasibility and tenets, and constructs proposals. Control independently evaluates mandatory authority, approval, requirements and shared accounting. Enforcement binds the operation, verifies protected preconditions, observes effects and reconciles outcomes. Deployment may colocate responsibilities under the specified trust boundary. Deliberation, control authorization and protected effect evidence are different judgments.

## PROJECTION

- **PROJECTION-001** — A mandatory coverage claim **MUST** identify the source requirement, expression and action domain, identity and input bindings, provider capability and protection boundary, assumptions, dependencies, compatibility and assurance. Missing mandatory coverage or unresolved required assumptions **MUST** prevent a claim of deployment readiness.
- **PROJECTION-002** — A projection **MUST** preserve covered semantics under the stated assumptions and report unsupported, analysis-only, statically compatible or operationally qualified status separately. Agent preferences **MUST NOT** become mandatory gateway constraints.

A capability name is a declaration whose semantic coverage must be demonstrated. Validation of provider identity and operational behavior depends on the provider profile.

## LIFECYCLE

Declared governance is authored source. Compiled governance is the identified set of projections and coverage claims. Approved governance binds an approval to a plan. Recorded deployment is the coordinator's durable history. Observed deployment comes from providers or boundaries. Effective governance is the policy actually governing the operation, which can be unknown.

- **LIFECYCLE-001** — Approval **MUST** bind the exact revision, projection identities, affected providers and relevant preconditions through plan identity. Changed plans require a new binding.
- **LIFECYCLE-002** — Implementations **MUST** distinguish recorded deployment, observed adoption and effective policy. When required adoption cannot be verified, the result **MUST** express uncertainty. Drift and reconciliation **MUST** retain old evidence and require observation or revalidation before asserting new status.
- **LIFECYCLE-003** — An obsolete proposal **MUST NOT** select the authority applied at the protected boundary. Compatibility and typed dependencies can permit scoped reuse of unaffected judgments.

## EFFECT

A Normative Execution Contract describes conditions under which an exact operation may produce a protected effect. This declaration is separate from credentials, execution grants, individual authorization judgments, reservations and receipts. Qualification binds a contract to actual provider behavior and writer topology.

- **EFFECT-001** — Protected admission **MUST** bind the exact operation and current authority, verify applicable evidence, revocation and target preconditions and establish required coordination inside the stated boundary. An isolated authorization judgment **MUST NOT** be accepted as proof of effect.
- **EFFECT-002** — A protected implementation **MUST** distinguish commit, definitive rejection and outcome unknown. Reconciliation **MUST** query authoritative evidence for the same operation. Retry and replay **MUST** respect operation identity and **MUST NOT** create an extra effect. A historical receipt records the original transition.

## AGGREGATE

- **AGGREGATE-001** — Concurrent additive accounting **MUST** declare the accounting scope, unit, parent limit `B`, and exact positive reservation quantities. Each authoritative transition **MUST** conserve `C + R ≤ B` for committed occupancy `C` and outstanding liability `R`. A bounded delegated ceiling also applies this constraint to its principal's committed and reserved amounts.
- **AGGREGATE-002** — An unspent hold may expire under its declared terms. A provider **MUST** retain liability for an uncertain effect until authoritative resolution proves a release safe. Recovery and release require declared evidence. Budget updates **MUST** account for outstanding exposure and be rejected or staged if an immediate reduction would violate the invariant.

This profile covers concurrent occupancy. Cumulative consumption and rolling-window consumption require separate admission and release conventions. Distributed writers require qualified coordination, trust and failure guarantees beyond the local examples.

## OBLIGATION

- **OBLIGATION-001** — Each matching authoritative trigger **MUST** create its own attributable duty. A proposal alone **MUST NOT** trigger a duty defined over committed effects.
- **OBLIGATION-002** — A duty **MUST** have a declared owner, due window, qualifying fulfillment evidence and overdue or terminal disposition. Live prefixes report outstanding duties without retroactively changing the trigger. Completed traces require timely fulfillment for trace-level compliance. Evidence matching the trigger, owner and outcome is timely from trigger through the inclusive deadline. Durable implementations retain the trigger and historical verdict after late fulfillment.

## REASONING

A judgment states a proposition, modality, verdict, rule and evidence references, grounds, issuer, assurance, temporal scope and dependencies. Observations, authenticated evidence, derivations, preferences, independent authorizations, reservations, admissions and effect receipts retain their distinct types. A logical ledger may be physically decentralized.

- **REASONING-001** — Reuse **MUST** check claim type, scope, tenant, principal or share boundary, assurance, time and dependence on current state. A preference **MUST NOT** convey execution authority. Disclosure **MUST** respect audience and trust scope.
- **REASONING-002** — Support consists of conjunctive atoms in each environment and disjunctive alternative environments when declared. Revalidation **MUST** identify affected dependency classes and account for missing or incomplete coverage. Evidence expiry, contradiction and authority revocation have distinguishable effects. A surviving sufficient alternative can preserve support.
- **REASONING-003** — Historical records of committed effects **MUST** remain attributable even when supporting conditions change. Retrospective explanations describe public evidence and decisions. Conformance does not require access to private model reasoning.

## Profiles and versioning

| Profile | Required dependencies |
|---|---|
| CORE | None |
| PROJECTION | CORE |
| LIFECYCLE | PROJECTION |
| EFFECT | CORE |
| AGGREGATE | EFFECT |
| OBLIGATION | EFFECT |
| REASONING | CORE |

Identifiers are permanent within the draft series. Assign a new identifier when changing a requirement's meaning. Optional profiles may be composed through their dependency closure. Unsupported mandatory requirements prevent successful deployment-coverage claims even when the user elects a narrower profile. The [portable suite](conformance/README.md) checks declared observations on bounded vectors. See the [implementation mapping](conformance/traceability.md) for existing evidence and limits.
