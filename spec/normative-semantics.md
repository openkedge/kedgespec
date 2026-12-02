# Normative semantics v0.1

This document describes the evaluator semantics associated with the legacy `acac-portable/0.1` profile. The [0.8 reference draft](../SPEC.md) separately specifies SCC choice and distinguishes obligation fulfillment from evidence delivery. [Profile compatibility](../conformance/specification-version.json)

The governance revision defines `N = (H, M, T, O)`. `H` contains `MUST` constraints and `MUST_NOT` prohibitions. `M` contains `MAY` mandates. `T` contains `SHOULD` and `SHOULD_NOT` tenets. `O` contains event-triggered obligations. Rule IDs are unique across these sets. JSON array order contributes to artifact identity and presentation order. It supplies no rule priority.

## Lexicographic constrained choice

Let a trace contain proposed actions, committed effects, timestamped observations, and fulfillment evidence. In a fully known interpretation, a proposed step is admissible if some applicable mandate permits it, every applicable `MUST` holds, and no applicable `MUST_NOT` holds. Selectors match principal, action type, resource ID, and scope. A selector or guard outside the proposal's context confers no authority. A prohibition defeats any permission. Hard constraints are non-compensable.

For a fully observed state `s` and proposal `a`, let `grant_s(a)` be the disjunction of matching mandate guards. Let `breach_s(a)` be the disjunction of matching hard-rule breaches. A breach is the conjunction of the guard and either the condition for `MUST_NOT` or its negation for `MUST`. An empty disjunction is false. Then `admissible_s(a) = grant_s(a) ∧ ¬breach_s(a)`. A completed trace is admissible when its governed actions satisfy this predicate in their respective contexts and all triggered duties are fulfilled. In a live prefix, unfulfilled duties remain pending through their deadline and become violations once it passes.

For a live prefix, a committed effect may generate a future duty. A pending duty does not retroactively prohibit the triggering proposal. An overdue or final unfulfilled duty is a trace-level violation with a declared disposition. In this profile, a trace violation affects a later proposal only through an explicit mandatory rule over authoritative history facts supplied to evaluation. For completed traces, global admissibility also requires satisfaction of triggered duties. The reference evaluator reports proposal and duty judgments independently.

For each context, let `A` be the admissible alternatives in the candidate set under consideration. A second-stage choice procedure can use a resolved ordering over `A` when one is justified. The reference comparator supplies raw pairwise evidence. It establishes a directed edge `x → y` for an unopposed preference for `x` over `y`; it also reports pairwise conflicts, incomparability, and unresolved evidence. The directed graph need not be transitive and can contain cycles. Raw edges alone do not establish a preorder or an ordering. Undominated candidates can be meaningful under an acyclic supported relation, while a cyclic subset leaves deliberation unresolved. The harness SDK reports cycle members and leaves the agent free to exercise delegated judgment among admissible alternatives. Tenets can name undelegated alternatives for recommendation or escalation. Neither preferences nor unresolved ordering changes admissibility or mandatory requirements.

## Reference preflight

For a coherent snapshot, let `W` contain all compatible completions of its missing facts. The conservative envelope contains proposals admissible in every completion. The potentially feasible envelope contains proposals admissible in at least one completion. The evaluator uses strong Kleene evaluation and sound compositional bounds. It can return `UNDETERMINED` even when a solver exploiting correlations could decide membership in an envelope. It does not enumerate `W`.

| Verdict | Meaning |
| --- | --- |
| `FEASIBLE_AT_SNAPSHOT` | The known evidence establishes a mandate and establishes that no hard rule is violated. |
| `INFEASIBLE_AT_SNAPSHOT` | A hard violation is established, or every potential mandate is ruled out. |
| `UNDETERMINED` | There is insufficient evidence to derive either result. |
| `INVALID_EVIDENCE` | Supplied evidence fails the snapshot contract, so there is no coherent evaluation input. |

Default deny gives `NOT_AUTHORIZED` in the absence of a possible mandate. `AUTHORIZED_AT_SNAPSHOT` establishes declared delegated authority and the hard-rule result locally. Neither authorization nor feasibility is an execution admission or a reservation. Outstanding execution requirements are returned independently, including for infeasible or uncertain results. Hard-rule requirements are collected for matching guards that are true or unknown. Requirements from mandates are collected for matching guards that are true or unknown, conservatively including all potentially granting mandates. An executor may need to obtain an authoritative reservation, approval, fresh evidence, or a target-side precondition before committing. The reference evaluator never clears or carries out these requirements.

## Discretion and duties

Pairwise evaluation checks tenet applicability and exceptions against each alternative's proposal and snapshot. A `SHOULD` favors the alternative uniquely satisfying its `prefer` expression over an alternative satisfying its `over` expression, provided the guard holds and no exception holds on the `prefer` side. A `SHOULD_NOT` uses the same guard and patterns and reverses that preference. Opposing known directions yield `CONFLICT`, and missing evidence that could affect a direction yields `UNDETERMINED` unless conflict is already known. Pairs with no supported direction are `INCOMPARABLE`. Advisory prose may record delegated judgment and request an optional deviation rationale. Candidate generation and authoritative admission are external to pairwise evaluation.

Obligations match committed events using a typed selector. Each matching event creates a distinct duty. Its subject is the event principal or a declared principal. Its evidence is a referenced, attributed fulfillment record naming that trigger, the responsible subject, and required outcome. Evidence must fall in the inclusive interval from the event time through the deadline. At the deadline a live prefix can still receive timely evidence. A prefix beyond the deadline or a completed trace without timely evidence records a violation and returns the disposition. Proposals alone generate no duties. Explicit UTC trace times keep evaluation reproducible.

## Typed requirements in v0.2

Requirements are discriminated by kind. A fresh-evidence requirement names a fact, binds the proposed resource or principal, specifies maximum age in seconds, and can name an acceptable source profile. A reservation names its budget and unit, provides a positive signed-integer quantity expression, and binds the accounting scope to the resource or principal. An approval names its type and approving authority and binds the exact action. A target precondition uses a Boolean predicate bound to the action resource at the effect boundary. The reference returns these definitions as outstanding. Operational providers would have to resolve their inputs and establish satisfaction, including positive reservation quantity at evaluation time. A v0.1 description is kept for compatibility and has no executable payload.
