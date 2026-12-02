# Agent Controls as Code (ACaC) — Companion Reference Specification

- **Document Identifier:** `acac-spec/0.8-draft`
- **Version:** `0.8-draft` (Revision 7 companion, M9D publication freeze candidate)
- **Status:** Proposed implementation-independent reference specification (not an adopted industry standard).
- **Normative Convention:** Within Sections 1–9, capitalized **MUST** / **MUST NOT** denote mandatory conformance requirements; **SHOULD** / **SHOULD NOT** denote strong recommendations; **MAY** denotes optional capabilities. Object-language operators are written in monospace (`MAY`, `MUST`, `MUST NOT`, `SHOULD`, `SHOULD NOT`, `AFTER ... MUST`).
- **Implementation Independence:** Normative sections define required semantic and operational contracts without mandating any programming language, storage engine, RPC transport, cryptographic primitive, or policy engine syntax. Reference-implementation mappings appear exclusively in the non-normative Appendix.
- **Conformance compatibility:** P1–P6 describe capabilities of this draft. The stable `acac-conformance/1` exchange and its vectors exercise the earlier `acac-portable/0.1` semantic profile. A result against that suite establishes only the recorded v0.1 behavior. [Profile metadata](conformance/specification-version.json), [Requirement-level evidence](conformance/requirements.json)

---

## 1. Normative Vocabulary, Primitives, Conventions, and Principles

A declarative normative specification is a four-tuple $N = (H, M, T, O)$ canonicalized into a **Normative Intermediate Representation (NIR)**:

| Primitive | Object-Language Operator | Semantic Role | Normative Conflict & Failure Semantics |
|---|---|---|---|
| **Mandate ($M$)** | `MAY` | Scoped delegated authority | Disjunctive union of matching active grants; overridden by any triggered `MUST NOT` or failed `MUST`. Absence of matching `MAY` yields default deny. |
| **Hard Policy ($H$)** | `MUST NOT` | Non-compensable prohibition | Overrides all mandates and tenets; yields mandatory inadmissibility. |
| **Hard Policy ($H$)** | `MUST` | Mandatory condition, transition guard, post-state invariant, or execution requirement | Conjunctive over all applicable rules; non-compensable; may induce execution requirements $R_N(a, z)$. |
| **Tenet ($T$)** | `SHOULD` / `SHOULD NOT` | Defeasible contextual preference / aversion | Strictly advisory over finite admissible set $\mathcal{A}_N(z)$; conflicts/cycles resolved via source-SCC choice or delegated judgment; deviation is auditable, never a mandatory violation. |
| **Obligation ($O$)** | `AFTER e MUST φ WITHIN d` | Event-triggered temporal duty | Cumulative duties anchored to triggering effect commitment time $t_{\mathrm{commit}}$; creates no execution authority (fulfillment requires an explicit supporting mandate). |

### Ten Mandatory Semantic Conventions (Normative)
Conforming evaluators **MUST** enforce:
1. Default deny without a satisfied `MAY`.
2. Explicit `MUST NOT` precedence over `MAY`.
3. Non-compensability of mandatory constraints ($H$).
4. Defeasibility of tenets ($T$); deviation from $T$ is never a mandatory violation.
5. Tenets never create or withdraw execution authority.
6. Obligations never silently create fulfillment authority (compilers **MUST** diagnose missing fulfillment mandates).
7. Agent intent is not permission.
8. Observed evidence is not normative instruction.
9. Preference is not authorization.
10. Authorization is not effect admission.

### Seven Foundational Principles (Informative)
1. **Single Authoritative Normative Source** (compile from one canonical NIR).
2. **Modality Separation** (never silently harden `SHOULD` into `MUST NOT` or soften `MUST` into advisory guidance).
3. **Dual Correctness** (preserve both mandatory safety and legitimate delegated autonomy).
4. **Capability-Aware Projection** (compile only to qualified providers and fail closed when mandatory clauses lack coverage).
5. **Boundary-Faithful Enforcement** (preserve clause meaning through the boundary at which it must hold).
6. **Evidence-Grounded Epistemics** (distinguish absence of evidence from confirmed falsity or nonfulfillment).
7. **Justification Continuity** (preserve attributable, typed, support-linked normative judgments across planes).

### Tenet Profiles & Semantic Tenet Contract (Normative)
Implementations **MAY** distinguish **structured** (deterministic typed predicates), **semantic** (natural-language guidance), and **hybrid** tenets. Any preference evaluation **MUST** emit a typed comparison record `(applicable_tenet, compared_alternatives, context, reported_grounds, verdict, uncertainty, assurance_class)`. Uncertain semantic interpretation **MUST NOT** expand authority.

---

## 2. Composite Mandatory Semantic Identity & Governance Versioning

Conforming lifecycle and witness-validation systems **MUST** distinguish eight governance identities:
1. **Source revision** (canonical NIR content digest);
2. **Canonical normative semantic identity** (normalized $(H, M, T, O)$ semantic hash);
3. **Composite Mandatory Semantic Identity ($\mathrm{msid}$)** — binding all mandatory governance semantics relevant to an operation:
   - Delegated authority ($M$),
   - Admission constraints ($H_{\mathrm{admit}}$),
   - Transition constraints ($H_{\mathrm{trans}}$),
   - Post-state invariants ($H_{\mathrm{post}}$),
   - Execution requirements ($R_N$ and NEC discharge requirements), and
   - Mandatory obligation-registration requirements (triggers, outcomes, deadlines, and evidence-delivery requirements of $O$);
4. **Mandatory authorization identity** (hash of $(H_{\mathrm{admit}}, M)$);
5. **Obligation semantic identity** (hash of $O$);
6. **Provider artifact identity** (compiled target bytes);
7. **Deployment generation** (monotonic rollout sequence);
8. **Authority epoch** (monotonic delegation/revocation generation within an authority domain).

**Normative Requirements:**
- Tenet-only edits ($T \to T'$) that leave all six components of $\mathrm{msid}$ unchanged **MUST** preserve $\mathrm{msid}$.
- Obligation edits altering mandatory obligation-registration or execution requirements **MUST** update $\mathrm{msid}$ even when $(H, M)$ are unchanged.
- Digest matching or non-matching of $\mathrm{msid}$ **MUST NOT** be claimed as universal semantic equivalence over arbitrary specifications; it is canonical structural identity under deterministic normalization.
- Active-policy caches used on protected admission paths **MUST** bind evaluation to the exact content-verified artifact bytes (read-once loading without post-hash re-reads), **MUST** reject generation or policy-epoch rollback, and **MUST** clearly distinguish cooperating-writer serialization from OS-level non-bypassable immutability.

---

## 3. Typed Judgment Semantics, Partial Observability & Metric Separation

Under complete state $z = (\sigma, h, \alpha_{\mathrm{auth}}, \sigma_{\mathrm{coord}}, \sigma_{\mathrm{gov}}, \Omega, t)$:
- **Immediate mandatory admissibility:** $\operatorname{Adm}_N(a, z) \triangleq M(a, z) \wedge H_{\mathrm{admit}}(a, z)$.
- **Effect eligibility:** $\operatorname{Eligible}_N(a, z, e) \triangleq \operatorname{Adm}_N(a, z) \wedge \operatorname{Discharged}(R_N(a, z), e)$.
- **Candidate plans:** Sequential or partially ordered plans **MUST** be evaluated along state-transition traces rather than reusing initial state $z_0$.

Under evidence bundle $x$ with consistent world set $W(x)$:
- $W(x) = \emptyset \implies \texttt{INVALID\_EVIDENCE}$ (vacuous admission **MUST NOT** occur).
- Typed projections partition candidate universe $\mathcal{U}(z) = \widehat{\mathcal{P}}_i(x) \sqcup \widehat{\mathcal{D}}_i(x) \sqcup \mathcal{I}_i(x) \sqcup \mathcal{V}_i(x)$, separating:
  1. **Authority Drift** against complete authoritative ground truth: $\mathrm{AD}_i(x, z) = \widehat{\mathcal{P}}_i(x) \setminus \mathcal{A}_N(z)$;
  2. **Unsupported definitive permissions under incomplete evidence:** candidates in $\widehat{\mathcal{P}}_i(x)$ whose partial-evidence classification is `INDETERMINATE`;
  3. **Semantic Discretion Loss ($\mathrm{DL}$):** $\mathrm{DL}_i(x, z) = \mathcal{A}_N(z) \cap \widehat{\mathcal{D}}_i(x)$ (governance-induced definitive exclusion of an admissible alternative);
  4. **Epistemic Indeterminacy:** $\mathcal{I}_i(x)$ (and $\mathcal{I}_i^{\mathrm{adm}} = \mathcal{A}_N(z) \cap \mathcal{I}_i(x)$);
  5. **Fail-Closed Operational Autonomy Loss ($\mathrm{OAL}$):** $\mathrm{OAL}_i(x, z) = \mathcal{A}_N(z) \cap \widehat{\mathcal{R}}_i^{\mathrm{op}}(x)$;
  6. **Behavioral Autonomy Loss ($\mathrm{BAL}$):** Agent-side unnecessary escalation or self-blocking despite an available admissible alternative (empirical agent behavior, **MUST NOT** be conflated with formal semantic $\mathrm{DL}$).

### Structured Preference Graph & SCC Choice (Normative)
Over finite $D = \mathcal{A}_N(z)$, pairwise evaluation over $T$ constructs strict domination graph $G_{T,z} = (D, E_{T,z})$ in $O(|D|^2 |T|)$ time, after which strongly connected component condensation computes $\operatorname{Cond}(G_{T,z})$ in $O(|D| + |E_{T,z}|)$ time. Unknown applicability of an opposing tenet with precedence $\ge \max V(u,v)$ **MUST** suppress strict edge emission into $\mathcal{U}^{\mathrm{pref}}$. Source components of $\operatorname{Cond}(G_{T,z})$ form $\operatorname{Choice}_N(z)$, and every source SCC with $|C| > 1$ **MUST** be flagged as an unresolved preference cycle.

---

## 4. Concrete Transition Semantics, Preservation Classes & Coverage Procedures

### 4.1 Static vs. Concrete Transition Invalidation (Normative)
Specifications and verifiers **MUST** distinguish:
1. **Static potentially-invalidating transition class** (for compile-time dependency analysis):
   $$\mathrm{Inv}_{\mathrm{cls}}(\phi_k) \triangleq \{\mathrm{tr} : \exists z, z',\; z \xrightarrow{\mathrm{tr}} z' \wedge \phi_k(\hat{a}, z) \wedge \neg \phi_k(\hat{a}, z')\}.$$
2. **Concrete invalidating transition edge** (for trace-level suffix correctness proofs):
   $$\mathrm{Invalidates}_{\phi_k}(z_{j-1}, \mathrm{tr}_j, z_j) \iff \phi_k(\hat{a}, z_{j-1}) \wedge \neg \phi_k(\hat{a}, z_j).$$

A transition label in $\mathrm{Inv}_{\mathrm{cls}}(\phi_k)$ (e.g., `ClockAdvance`) **MAY** be non-invalidating on a concrete edge $(z_{j-1}, \mathrm{tr}_j, z_j)$ when the operational preservation premise excludes predicate falsification on that edge (e.g., $t(z_j) \le t_k^{\mathrm{exp}} - \delta_{\mathrm{skew}}$).

### 4.2 Operational Preservation-Class Contracts (Normative)
Every preservation class $\mu_k \in \{1..7\}$ **MUST** restrict its supported predicate form, exact dependencies, authoritative state, preservation mechanism, invalidating events, required validation boundary, and trust assumptions:

| Class | Supported Predicate Form | Authoritative State & Dependencies | Preservation Mechanism & Required Premise | Excluded / Invalidating Events |
|---|---|---|---|---|
| **1. Immutable operation binding** | Pure predicate $\phi_k(\hat{a})$ over immutable operation fields only | Bound immutable operation $\hat{a}$; AST/dependency verification required (empty self-declaration alone is insufficient) | Value invariance across all state transitions | None once AST purity verified |
| **2. Monotonic historical evidence** | Positive existential claim $\exists e \in h.\, P_{\mathrm{immut}}(e, \hat{a})$ over past committed events | Authenticated append-only history log $h$ ($h_{j-1} \subseteq h_j$). **MUST NOT** establish current trust, active authority, freshness, or consumable usability | Append-only history monotonicity | History truncation/erasure (excluded by $\Theta_k$) |
| **3. Non-revocable lease** | Bounded-duration leased validity within declared authority scope | Leased entry, trusted monotonic clocks within non-negative skew bound $\delta_{\mathrm{skew}} \ge 0$, validity interval $[t_k^{\mathrm{eval}}, t_k^{\mathrm{exp}}]$ | $t_{\mathrm{eff}} \le t_k^{\mathrm{exp}} - \delta_{\mathrm{skew}}$ plus explicit non-revocable contractual guarantee. **MUST** reject $\delta_{\mathrm{skew}} < 0$ and **MUST NOT** be used when immediate revocation is required | Early lease revocation (barred by contract); clock advance past $t_k^{\mathrm{exp}} - \delta_{\mathrm{skew}}$ |
| **4. Revocable authority** | Current delegated authorization $\phi_k(\hat{a}, \alpha_{\mathrm{auth}}, \mathrm{msid}^\star)$ in exact domain $\mathrm{dom}_k$ | Authoritative domain epoch $\alpha_{\mathrm{auth}}(\mathrm{dom}_k)$ and active $\mathrm{msid}^\star$ | **MUST** establish $\alpha_{\mathrm{validated}} = \alpha_{\mathrm{fence}} = \alpha_{\mathrm{commit}}$ (where $\alpha_{\mathrm{validated}}$ is cryptographically bound to the favorable evaluation itself), monotonic non-reused epochs, no unauthorized rollback, every relevant authority mutation advances/invalidates epoch, and $\alpha_{\mathrm{commit}}$ authoritative at $\mathcal{B}$; **OR** fresh favorable authoritative revalidation at $z_n$ ($\ell_k = n$). Attaching a newer fence to an obsolete evaluation **MUST** fail | Authority mutation advancing epoch without revalidation; epoch rollback; stale local cache |
| **5. Coordinated reservation** | Exact additive-capacity accounting claim bound to `(op_id, resv_id, budget_id, acct_epoch, q_resv, q_req, r, inc, msid*)` and declared consumption/release semantics | Serialized coordinator liability set $\mathcal{L}$ | Active hold bound to exact governed operation identity, budget identity, accounting epoch, resource incarnation, $\mathrm{msid}^\star$, and $q_{\mathrm{resv}} \ge q_{\mathrm{req}}$, under declared consumption ($q^{\mathrm{comm}} \le q_{\mathrm{resv}}$), `OutcomeUnknown` liability retention, terminal non-commit fencing, and exact recovery credit. If $q_{\mathrm{req}}$ or accounting semantics change incompatibly after last favorable validation, the original hold is insufficient absent authoritative revalidation; an active hold **MUST NOT** establish unrelated mandatory predicates | Hold release, expiry, post-validation increase in $q_{\mathrm{req}}$, accounting-epoch or mandatory-semantic change |
| **6. Admission-time revalidation** | Boundary-specific mandatory predicate $\phi_k(\hat{a}, z_n)$ | Authoritative state inside consistency boundary $\mathcal{B}$ | Favorable authoritative evaluation inside $\mathcal{B}$ at commitment point $z_n$ ($\ell_k = n$, empty suffix). Nearby timestamp outside $\mathcal{B}$ **MUST NOT** qualify | Incomplete/failed revalidation; evaluation outside $\mathcal{B}$ |
| **7. Atomic target predicate** | Target precondition over exact `(r, inc, ver)` involved in mutation | Protected target state $\sigma(r, \mathrm{inc}, \mathrm{ver})$ | Evaluated atomically with $\sigma \to \sigma'$ inside $\mathcal{B}$ ($\ell_k = n$, empty suffix). Racing check-then-write **MUST NOT** qualify | Concurrent target version/incarnation mutation |

### 4.3 Compile-Time Static Coverage Analysis: `CheckStaticCoverage(N, C)` (Normative)
`CheckStaticCoverage(N, C)` **MUST** verify for every mandatory clause: (1) provider/composition exists; (2) exact semantic fragment supported; (3) sufficient local soundness qualification evidence (**self-declared feature lists MUST NOT qualify as `COMPATIBLE_AND_QUALIFIED`**); (4) preservation class matches dependencies and predicate kind (rejecting mutable dependencies on Class 1, leases under immediate-revocation requirements, and admission-only checks for continuous invariants); (5) required boundaries supported; (6) cross-provider trust assumptions mutually compatible; and (7) required coordination and verification mechanisms present. It **MUST** return one of five outcomes (`COMPATIBLE_AND_QUALIFIED`, `STATICALLY_COMPATIBLE_UNQUALIFIED`, `UNSUPPORTED`, `INCOMPATIBLE`, `UNRESOLVED`), downgrading any non-qualified mandatory result to `ANALYSIS_ONLY`.

### 4.4 Three-Layer Witness Trust Boundary & Runtime Admission (Normative)
Conforming execution boundaries **MUST** enforce an explicit three-layer trust boundary:
1. **Untrusted Witness Representation:** External serialized record carrying claimed fields. **MUST NOT** rely on self-asserted authenticity booleans supplied by the untrusted record.
2. **Trusted Witness Verification:** Trusted component performing canonical serialization, cryptographic signature/MAC verification against a configured trusted issuer policy, favorable verdict verification, and closed-enum validation, emitting an authenticated/sealed verified witness.
3. **Protected Runtime Admission (`ValidateRuntimeWitnesses`):**
   - **Fail-Closed Qualified Profile:** Missing trusted issuer policy, missing qualified provider registry, unverified/stale authority source, missing clause-to-rule mapping, missing single-use store (when single-use evidence is present), conflicting duplicate witnesses for the same clause (no silent dictionary overwrite), or unknown enum values for `preservation_class`, `predicate_kind`, `evidence_reusability`, or `revalidation_state` **MUST** reject admission. Any permissive structural analysis mode **MUST** be separated cleanly and **MUST NOT** emit a favorable protected-admission decision.
   - **Full Identity Binding (C1):** **MUST** verify exact action descriptor ID and version, operation-content digest, unique governed-operation ID, idempotency scope, principal, delegated authority identity, authority domain, resource ID and incarnation, source clause ID, expected source rule ID, composite mandatory semantic identity $\mathrm{msid}^\star$, qualified provider ID and version, validated authority epoch, evidence ID, and consistency boundary.
   - **Local Clause Soundness (C2) & Suffix Preservation (C3):** **MUST** verify authenticated favorable evaluation at last-validation index $\ell_k \le n$ with $t_{\mathrm{eval}} \le t_{\mathrm{eff}}$, discharge the declared preservation class per Section 4.2, reject incomplete/failed revalidations, and reject temporarily violated continuous invariants even if restored at $z_n$.
   - **Joint Consistency Boundary (C4) & Idempotent Replay Binding:** Stateful clauses ($\mu_k \in \{3..7\}$) **MUST** hold over mutually compatible boundaries at $z_n$. Runtime witness validation establishes commitment-boundary validity only; post-state invariants additionally require a qualified transition contract. Protected admission **MUST** recompute or verify the canonical operation-content digest from concrete executed operation fields rather than trusting an unchecked caller-supplied digest string. Idempotent replay checks for an already-committed operation ID **MUST** verify full identity correspondence across `(unique_operation_id, principal, action_descriptor, canonical_operation_content_digest, resource_id, resource_incarnation, quantity, idempotency_scope)`, **MUST** reject conflicting parameter reuse, and **MUST** classify historical receipt retrieval separately from admitting a new protected mutation.

---

## 5. Single-Use Consumable Authority Lifecycle (Normative)

Conforming systems **MUST** distinguish reusable evidence from single-use consumable authority (and **MUST** reject historical receipts tagged as single-use consumable authority), and **MUST** declare their exact durability scope among three non-interchangeable profiles:
1. **In-Process Single-Use Protection (`IN_PROCESS_ONLY`):** Thread-safe memory only; lost on restart; **MUST NOT** be claimed across process restarts or multiple OS processes.
2. **Durable Single-Host Single-Use Protection (`DURABLE_SINGLE_HOST`):** Crash-safe durable storage serialized across OS threads and OS processes on a single host.
3. **Cross-Host / Distributed Single-Use Protection (`DISTRIBUTED` — Proposed):** Consensus or distributed transactional coordination across hosts.

**Lifecycle State Machine & Consumption-vs.-Commitment Separation:** Single-use evidence **MUST** follow `AVAILABLE -> RESERVED_FOR_OPERATION(op_id) -> CONSUMED(op_id)` (with optional safe release `RESERVED_FOR_OPERATION(op_id) -> AVAILABLE` only upon terminal non-commit cancellation; `CONSUMED` tokens **MUST NOT** be released). Implementations **MUST** distinguish five separate properties: (a) atomic multi-approval consumption within the single-use store, (b) at-most-once consumption, (c) at-most-once protected effect, (d) recoverable operation completion, and (e) atomic consumption-and-effect commitment. Operations requiring multiple single-use approvals **SHOULD** use all-or-nothing transactional acquisition; if single-use consumption and protected target mutation reside in independent stores, implementations **MUST NOT** claim cross-store transactional atomicity and **MUST** specify crash-window recovery semantics (a fail-closed conservative rejection requiring fresh authority upon post-crash retry satisfies at-most-once consumption and at-most-once effect).

---

## 6. Protected-Effect Scope, Cross-Process Revocation & Commitment Ordering (Normative)

**Transition Partition & Protected-Effect Preservation Scope:** In a composite state-transition system whose transition relation partitions as $T = T_{\mathrm{effect}} \cup T_{\mathrm{environment}} \cup T_{\mathrm{governance}}$ (protected effects, environmental/recovery transitions, and administrative/governance transitions such as authority revocation, governance activation, and capacity updates), protected-effect safety guarantees that every admitted protected-effect transition in $T_{\mathrm{effect}}$ originating from a qualifying state preserves its applicable transition and post-state invariants. Protected-effect preservation alone **MUST NOT** be claimed to establish global reachability invariance under arbitrary administrative or environmental transitions (for example, an authorized capacity contraction from $B = 5$ to $B' = 3$ while active disruptions are $L = 5$ causes the ordinary normal-operation bound $L \le B$ to fail without any new protected effect and requires an explicitly declared transitional mode such as draining).

**Cross-Process Revocation Lifecycle:** Decoupled cross-process deployments **MUST** distinguish: (1) revocation requested, (2) revocation accepted by control with a durable revocation identity, (3) authoritative epoch advanced, (4) revocation delivered to target, (5) target fence durably installed, (6) **effective revocation**, (7) effective-revocation caller acknowledgment, and (8) outcome of incomplete-barrier reconciliation. Implementations **MUST** declare which supported consistency protocol defines effective revocation:
- **Option A — Acknowledged Revocation Barrier:** Revocation becomes effective only after every applicable protected target durably installs the monotonic epoch fence (anti-rollback, persistent across restart) and acknowledges the barrier. Control **MUST NOT** report revocation as effective if a required target is unavailable or fails to acknowledge. Incomplete barriers (`BARRIER_PENDING` / `BARRIER_INCOMPLETE`) recovered after control-service crashes **MUST** reconcile using the original durable revocation identity (without rolling back epochs or silently treating a newer epoch revocation as equivalent to resolving the original barrier). On target synchronization, implementations **MUST** distinguish (i) older epoch (ignored/rejected without rollback), (ii) exact authenticated duplicate of an already-installed fence bound to `(authority_domain, principal, revocation_id, revoked_epoch, new_epoch)` (idempotently acknowledged from durable fence state), (iii) conflicting equal-epoch update (rejected), and (iv) valid newer epoch (durably installed). Operations committing before durable target fence installation linearize prior to effective revocation; after durable fence installation, the target **MUST** reject new effects based on the revoked epoch. Current authority can support new admissions, and exact historical replay remains subject to its separate identity checks.
- **Option B — Serialized Authority Admission:** Authority mutation and protected admission share a common serialized ordering domain.
- **Option C — Qualified Lease:** Bounded non-revocable interval under explicit skew assumptions (not immediate revocation).
- **Option D — Qualified Transactional Coordination:** Authority, reservation, and target commit execute within one formally specified transaction.

**Observation Provenance & Provider Trust Assumptions:** Cryptographic authentication of an authorization or coverage witness establishes issuer provenance, integrity, and sound normative evaluation over supplied inputs; it does **NOT** independently establish the factual truth of supplied observations, their current applicability, or production telemetry authenticity unless an explicitly qualified evidence-acquisition contract is declared. Evaluations or deployments that treat workload-supplied observations as trusted fixtures **MUST** disclose that trust assumption explicitly.

---

## 7. Event-Driven Obligation Timing & Effect-to-Obligation Continuity (Normative)

Obligation monitors **MUST** retain six timestamps ($t_{\mathrm{commit}}, t_{\mathrm{occ}}, t_{\mathrm{issue}}, t_{\mathrm{ingest}}, t_{\mathrm{deadline}} = t_{\mathrm{commit}} + d, t_{\mathrm{assess}}$), derive $t_{\mathrm{deadline}}$ strictly from authoritative triggering occurrence $t_{\mathrm{commit}}$ (never eventual ingestion $t_{\mathrm{ingest}}$), and maintain separated **Fulfillment** (`UNKNOWN`, `TIMELY_FULFILLED`, `LATE_FULFILLED`, `CONFIRMED_NONFULFILLMENT`) and **Evidence-Delivery** (`AWAITING_EVIDENCE`, `DELIVERED_ON_TIME`, `DELIVERED_LATE`, `DELIVERY_VIOLATED`) assessments plus five-category trace compliance (`ESTABLISHED_COMPLIANT_PREFIX`, `OVERDUE_UNRESOLVED`, `ESTABLISHED_NONCOMPLIANT_PREFIX`, `COMPLETED_COMPLIANT_TRACE`, `INCONCLUSIVE_TRACE`).

**Normative Rules:**
- Clock ticks past $t_{\mathrm{deadline}}$ **MAY** record `OVERDUE_UNVERIFIED` but **MUST NOT** fabricate `CONFIRMED_NONFULFILLMENT` without authoritative nonfulfillment observation or an explicitly qualified completeness assumption.
- Late-arriving timely evidence ($t_{\mathrm{occ}} \le t_{\mathrm{deadline}}$) **MUST** append `TIMELY_FULFILLED` while preserving historical overdue alerts; late actual fulfillment ($t_{\mathrm{occ}} > t_{\mathrm{deadline}}$) and `DISCHARGED`/`SUPERSEDED` closures **MUST NOT** erase established violations.
- **Crash-Safe Effect-to-Obligation Continuity:** To qualify crash-safe obligation registration across decoupled processes, targets **MUST** persist the committed effect and triggering receipt outbox atomically, retry receipt delivery after target or monitor crashes, and monitors **MUST** persist duties durably with idempotent deduplication keyed by `(trigger_effect_id, rule_id)` (establishing exactly-once logical duty creation via durable deduplication without claiming exactly-once network delivery). Implementations lacking atomic outbox persistence **MUST** be classified as event-delivery integration rather than crash-safe obligation registration.

---

## 8. Aggregate Accounting & Dynamic-Capacity Draining Model (Normative)

Protected additive capacity accounting maintains a six-state automaton (`RESERVED`, `EFFECT_PENDING`, `OUTCOME_UNKNOWN`, `COMMITTED`, `RELEASED`, `RECONCILED`) with complete operation and accounting identity guards `(resv_id, op_id, content_digest, (principal, auth_epoch), (resource_id, incarnation), budget_id, quantity > 0, accounting_epoch, authority_domain, mandatory_semantic_id)`.
- **Strictly Positive Integral Quantities:** Additive profiles **MUST** enforce strictly positive integral quantities ($q_j \in \mathbb{Z}_{>0}$ within declared non-overflowing bounds) as an input-domain precondition prior to canonical digest construction, capacity arithmetic, hold insertion, witness issuance, target admission, committed-effect receipts, and recovery credit. Zero, negative, fractional, boolean, null, malformed, out-of-range, or overflowing values **MUST** be rejected without mutating active liability or issuing favorable witnesses.
- **Duplicate & Terminal Reservation Semantics:** Implementations **MUST** distinguish: (i) *active hold retry* (`RESERVED`, `EFFECT_PENDING`, `OUTCOME_UNKNOWN`), which **MAY** return the existing reservation identity and a compatible witness only when all operation, budget, domain, accounting-epoch, and compatible mandatory-governance bindings match (never silently relabeling an existing hold under an incompatible epoch, budget, or mandatory semantics); (ii) *committed operation lookup* (`COMMITTED`), which **MAY** return historical status or receipts without conferring new execution authority; (iii) *terminal reservation retry* (`RELEASED`, `RECONCILED`), which **MUST NOT** issue a favorable active-reservation witness; and (iv) *conflicting operation-ID reuse*, which **MUST** be rejected.
- **Commit, Fencing, and Exact Recovery-Credit Correspondence:** `Commit` **MUST** require a qualified receipt establishing $0 < q_j^{\mathrm{comm}} \le q_j$; post-dispatch TTL **MUST NOT** release `EFFECT_PENDING` or `OUTCOME_UNKNOWN`; releasing `OUTCOME_UNKNOWN` **MUST** require durable target-side terminal non-commit fencing bound to `(op_id, resource_id, incarnation)` checked atomically against commit (never misclassifying or erasing an already-committed operation). `Recover` **MUST** release the exact accounted liability of a committed hold at most once (duplicate recoveries release zero additional capacity) and preserve physical occupancy correspondence either by verifying operation-bound recovery evidence issued after authoritative recovery is durably established, or under an explicitly declared trusted recovery-ordering contract that excludes unverified recovery acquisition from its fault model. Cryptographic authentication of a target-issued recovery receipt verifies target-modeled recovery semantics, not independent physical-world verification beyond the trusted target.
- **Substantive Dynamic-Capacity & Excess-Liability Properties (Proposition 3):** Let $L_t = \sum_{j \in \mathcal{L}_t} q_j$, dynamic capacity $B_t \ge 0$, excess liability $X_t = \max(0, L_t - B_t)$, and draining mode $\mathrm{drain}_t \iff (L_t > B_t)$. The transitional watermark $W_t = \max(B_t, L_t) = B_t + X_t$ serves solely as an operational representation of transitional permitted liability; the substantive safety contract **MUST** establish all five non-definitional properties over all modeled transitions (`Reserve`, `BeginEffect`, `Commit`, `OutcomeUnknown`, `Release`, `ExpireUnused`, `ReleaseUnknown` [terminal reconciliation], `Recover`, capacity contraction, capacity expansion, duplicate replay, and rejected operation):
  1. **New-admission safety:** Every successful new `Reserve` of quantity $q > 0$ **MUST** originate from $\mathrm{drain}_t = \mathrm{false}$ and satisfy $L_t + q \le B_t$.
  2. **Non-expansion outside capacity changes:** Every modeled transition other than an authorized capacity update **MUST** satisfy $X_{t+1} \le X_t$.
  3. **Continuous fixed-capacity draining non-expansion:** Over any continuous draining interval $[t_0, t_1]$ such that $\mathrm{drain}_{t_0} = \mathrm{true}$, capacity remains fixed ($B_t = B_{t_0}$ for all $t \in [t_0, t_1]$), and draining does not terminate prior to $t_1$ ($\mathrm{drain}_t = \mathrm{true}$ for all $t \in [t_0, t_1)$), every $t \in [t_0, t_1]$ (including the completing endpoint $t_1$ if the transition into $t_1$ exits draining) satisfies $L_t \le L_{t_0}$ and $X_t \le X_{t_0}$ monotonically.
  4. **No new liability during draining:** No operation **MAY** acquire additional positive liability while $\mathrm{drain}_t = \mathrm{true}$; previously reserved operations **MAY** progress across active liability states (`Reserved -> EffectPending -> OutcomeUnknown -> Committed`) without increasing $L_t$.
  5. **Normal-operation safety:** Whenever $\mathrm{drain}_t = \mathrm{false}$, $L_t \le B_t$ ($X_t = 0$).
  - Capacity updates explicitly govern contractions (reject mode leaving state unchanged vs. drain mode setting $B_{t+1}=B', X_{t+1}=\max(0, L_t - B'), \mathrm{drain}_{t+1}=(L_t > B'), W_{t+1}=\max(B', L_t)$) and expansions ($B' > B_t$, reducing $X_t$ and exiting draining iff $L_t \le B'$). Valid positive `Release` / `ExpireUnused` / `ReleaseUnknown` / verified `Recover` of $q_j > 0$ yields $L_{t+1} = L_t - q_j$, $X_{t+1} = \max(0, X_t - q_j)$, and $W_{t+1} = \max(B_t, L_{t+1})$ (decreasing $W_t$ by $\min(X_t, q_j) \le q_j$, e.g. $B=3, L=5, q=4 \implies L'=1, X'=0, W'=3$).
- **Conditional Draining Liveness & Unresolved-Liability Distinction:**
  - *General conditional progress:* Draining termination requires sufficient aggregate liability reduction or an applicable capacity expansion.
  - *Fixed-capacity draining:* If $B_t = B_{t_0}$ remains fixed for $t \ge t_0$ and sufficient active holds in $\mathcal{L}_{t_0}$ (totaling $\ge X_{t_0}$) eventually exit via `Release`/`ExpireUnused`/`ReleaseUnknown`/`Recover`, then $\exists t \ge t_0$ with $L_t \le B_{t_0}$ ($\mathrm{drain}_t = \mathrm{false}$).
  - *Dynamic-capacity draining:* Under dynamic capacity updates, draining termination establishes $\exists t \ge t_0$ with $L_t \le B_t$ (not necessarily $L_t \le B_{t_0}$: e.g., $B_{t_0}=3, L_{t_0}=5$ followed by expansion to $B_{t_1}=6$ terminates draining with $L_{t_1}=5 > B_{t_0}$), conditional on contractions ceasing and progress/expansion overcoming remaining excess. Arbitrarily repeated contractions can prevent convergence.
  - *Designated unresolved liabilities:* Let $L_{\mathrm{stuck}}$ denote the total quantity of designated permanently unresolved liabilities (such as permanently unresolved `OUTCOME_UNKNOWN` holds). Under fixed capacity $B$ and the progress assumption that all other active liabilities eventually release or recover, $L_{\mathrm{stuck}} \le B$ permits draining termination after sufficiently many other releases (e.g., $B=3$, unresolved $q=1$, other $q=4$ recovers $\implies L'=1 \le 3$), whereas $L_{\mathrm{stuck}} > B$ prevents termination without reducing those unresolved liabilities or increasing $B$. Without that progress assumption on other holds, non-termination can also occur without any `OUTCOME_UNKNOWN` reservation (e.g., if committed or reserved liabilities fail to recover or release indefinitely).

---

## 9. Shared Normative Reasoning & Modular Conformance Profiles

A normative judgment $J = (q, v, E, K, D, I, V)$ separates issued record, issue-time validity, immutable historical receipt existence, current support validity (over overlapping alternative sufficient support sets under precedence `HISTORICAL -> EXPIRED -> SUPPORTED -> UNRESOLVED -> INVALID`), and nine-condition scoped reuse eligibility (excluding agent-reported rationales from verified factual/authorization reuse and historical receipts from permission reuse).

| Profile | Deps | Granular Required Capabilities | Independent Vectors |
|---|---|---|---|
| **P1 — Semantic Core** | None | $N=(H,M,T,O)$, K3 envelopes, pairwise/SCC choice, separated fulfillment/delivery obligation automaton | `CV1–CV3`, `CV10` |
| **P2 — Cross-Plane Compilation** | P1 | `CheckStaticCoverage(N,C)` (5 outcomes), deterministic control lowering, `ANALYSIS_ONLY` downgrade | `CV4–CV6` |
| **P3 — Governance Lifecycle** | P2 | Deterministic `plan`, exact-ID `approve`, verified `apply`, independent `refresh`/`drift`, cache rollback/tamper guards | Lifecycle & cache TOCTOU vectors |
| **P4 — Execution Assurance** | P2 | Explicitly separates: (a) structural witness checking, (b) cryptographic trusted verification, (c) fail-closed runtime admission (`ValidateRuntimeWitnesses`, C1–C4 + Lemma 1 7-class concrete discharge), (d) recomputed canonical digest + full-identity replay binding, (e) declared single-use profile (`IN_PROCESS_ONLY` vs `DURABLE_SINGLE_HOST`) & consumption-vs.-commit crash semantics, (f) declared cross-process ordering protocol (Option A–D, barrier recovery, equal-epoch idempotent ACK) & terminal fencing | `CV7`, `CV9`, `CE1–CE6`, 28 negative witness cases, 10 Thm. 1 vectors |
| **P5 — Aggregate Governance** | P4 | Explicitly separates: (a) 8-field 6-state serialized accounting, (b) receipt quantity correspondence, (c) substantive dynamic-capacity transition safety & conditional liveness (Prop. 3), (d) external physical-occupancy correspondence assumptions, (e) crash-safe durable effect-to-obligation continuity | `CV8–CV10`, Prop. 3 12-transition bounded model check + 4 defective mutants |
| **P6 — Normative Reasoning** | P1 | Explicitly separates: (a) historical record persistence, (b) typed dependency invalidation, (c) overlapping alternative support sets, (d) current support validity, (e) 9-condition context-scoped reuse, (f) disclosure controls, (g) verified provenance vs. model-reported rationale | `CV11`, 5-way E4 ablation |

### 9.1 Portable Conformance Requirement IDs (Normative)

The following stable requirement identifiers denote requirements of the historical `acac-portable/0.1` profile and retain their original vector bindings. The normative P1–P6 requirements above have separate evidence in the [traceability register](conformance/requirements.json). In particular, AGGREGATE-001's fixed ceiling applies in normal operation of the §8 model. An authorized draft contraction can instead enter draining under §8's transition rules.

- **CORE-001** — A caller without a potentially applicable mandate **MUST** receive a negative mandatory verdict.
- **CORE-002** — A known hard breach **MUST** defeat every matching mandate. Tenet-only changes **MUST** preserve mandatory verdicts and requirements. Preferences **MUST NOT** supply missing authority.
- **CORE-003** — An implementation **MUST** distinguish coherent uncertainty from invalid evidence and report outstanding applicable requirements independently of the snapshot verdict.
- **CORE-004** — Pairwise preference **MUST** expose supported directions, incomparability, conflict and uncertainty. Cycles **MAY** remain unresolved. An extension that resolves cycles **MUST** disclose its rule and preserve admissibility.
- **PROJECTION-001** — A mandatory coverage claim **MUST** identify the source requirement, expression and action domain, identity and input bindings, provider capability and protection boundary, assumptions, dependencies, compatibility and assurance. Missing mandatory coverage or unresolved required assumptions **MUST** prevent a claim of deployment readiness.
- **PROJECTION-002** — A projection **MUST** preserve covered semantics under the stated assumptions and report unsupported, analysis-only, statically compatible or operationally qualified status separately. Agent preferences **MUST NOT** become mandatory gateway constraints.
- **LIFECYCLE-001** — Approval **MUST** bind the exact revision, projection identities, affected providers and relevant preconditions through plan identity. Changed plans require a new binding.
- **LIFECYCLE-002** — Implementations **MUST** distinguish recorded deployment, observed adoption and effective policy. When required adoption cannot be verified, the result **MUST** express uncertainty. Drift and reconciliation **MUST** retain old evidence and require observation or revalidation before asserting new status.
- **LIFECYCLE-003** — An obsolete proposal **MUST NOT** select the authority applied at the protected boundary. Compatibility and typed dependencies can permit scoped reuse of unaffected judgments.
- **EFFECT-001** — Protected admission **MUST** bind the exact operation and current authority, verify applicable evidence, revocation and target preconditions and establish required coordination inside the stated boundary. An isolated authorization judgment **MUST NOT** be accepted as proof of effect.
- **EFFECT-002** — A protected implementation **MUST** distinguish commit, definitive rejection and outcome unknown. Reconciliation **MUST** query authoritative evidence for the same operation. Retry and replay **MUST** respect operation identity and **MUST NOT** create an extra effect. A historical receipt records the original transition.
- **AGGREGATE-001** — Concurrent additive accounting **MUST** declare the accounting scope, unit, parent limit `B`, and exact positive reservation quantities. Each authoritative transition **MUST** conserve `C + R ≤ B` for committed occupancy `C` and outstanding liability `R`. A bounded delegated ceiling also applies this constraint to its principal's committed and reserved amounts.
- **AGGREGATE-002** — An unspent hold may expire under its declared terms. A provider **MUST** retain liability for an uncertain effect until authoritative resolution proves a release safe. Recovery and release require declared evidence. Budget updates **MUST** account for outstanding exposure and be rejected or staged if an immediate reduction would violate the invariant.
- **OBLIGATION-001** — Each matching authoritative trigger **MUST** create its own attributable duty. A proposal alone **MUST NOT** trigger a duty defined over committed effects.
- **OBLIGATION-002** — A duty **MUST** have a declared owner, due window, qualifying fulfillment evidence and overdue or terminal disposition. Live prefixes report outstanding duties without retroactively changing the trigger. Completed traces require timely fulfillment for trace-level compliance. Evidence matching the trigger, owner and outcome is timely from trigger through the inclusive deadline. Durable implementations retain the trigger and historical verdict after late fulfillment.
- **REASONING-001** — Reuse **MUST** check claim type, scope, tenant, principal or share boundary, assurance, time and dependence on current state. A preference **MUST NOT** convey execution authority. Disclosure **MUST** respect audience and trust scope.
- **REASONING-002** — Support consists of conjunctive atoms in each environment and disjunctive alternative environments when declared. Revalidation **MUST** identify affected dependency classes and account for missing or incomplete coverage. Evidence expiry, contradiction and authority revocation have distinguishable effects. A surviving sufficient alternative can preserve support.
- **REASONING-003** — Historical records of committed effects **MUST** remain attributable even when supporting conditions change. Retrospective explanations describe public evidence and decisions. Conformance does not require access to private model reasoning.

---

## Appendix A (Informative, Non-Normative): Reference Implementation & Evaluation Profile Mapping

The open-source reference implementation **KedgeSpec** (`https://github.com/openkedge/kedgespec`, Apache-2.0) and its pinned evaluation profiles instantiate bounded subsets of this specification with explicit capability boundaries:
- **Native KedgeSpec Package (`v0.8.0a4`, public commit `93329cad`):** Native Tarjan SCC choice (`preferences.py`), five-outcome `check_static_coverage` (`compiler/coverage.py`), Cedar/harness compilation, three-layer `UntrustedWitnessClaim` / `TrustedWitnessVerifier` / `admit_verified_witnesses` / `SQLiteSingleUseEvidenceStore` (`execution/witnesses.py`), read-once content-validated policy caching with rollback & pre-commit checks (`execution/admission.py`), separated `ObligationAutomaton` (`obligations.py`), single-host serialized SQLite coordination (E3), and SQLite `ReasoningLedger` (E4).
- **Experimental E6 Reference Evaluation Profile (Revision 7.1 evaluation harness, distinct from native package `93329cad`):** Bounded process-separated qualification (**Classification 2**) across four isolated OS subprocesses over loopback HTTP/JSON-RPC using trusted experimental workload observations under Option A Acknowledged Revocation Barrier (`F1`–`F8`), adding Control barrier recovery, equal-epoch idempotent ACK, operation-bound target recovery receipts (modeled target recovery semantics), strict positive integral quantities, terminal-hold non-reuse with 9-field duplicate binding, fail-closed single-use crash rejection, 7-field replay binding, isolated reset domains, deterministic logical clocks, atomic outbox, and durable Monitor deduplication on top of pinned `93329cad` verification primitives.
- **Historical Live LLM Replay (`v0.8.0a3`, public commit `97ecd67b`):** 720 retained live episodes across three model families (E5 core + E5b exploratory hard suite) preserved unaltered and replayed directly from raw JSON artifacts (`eval/results/e5*.json`, hash-verified in `eval/historical_llm_manifest.json`, Level B replay reproducibility).
- **Explicitly Deferred Beyond KedgeSpec and E6:** Adversarial telemetry/observation acquisition, independent physical-world recovery verification outside modeled target semantics, geo-distributed multi-writer consensus, cross-host distributed single-use stores, cross-database atomic single-use-and-effect commitment, real-world cross-host clock-skew qualification, OS-kernel non-bypassable mediation, nonlinear aggregate risk, and unbounded multi-engine compiler verification.
