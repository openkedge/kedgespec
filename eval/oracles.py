"""Independent pure-Python ground-truth oracles for ACaC Revision 5.

These oracles implement the formal semantics of Agent Controls as Code directly
from the mathematical definitions in the manuscript, completely independently of
KedgeSpec's codebase so the implementation is never graded against itself.

Revision 5 updates:
  - Separates static normative coverage analysis (`check_static_coverage`) from
    runtime witness admission (`validate_runtime_witnesses`).
  - Implements Theorem 6's last-successful-validation suffix induction semantics,
    explicit C2 local clause soundness verification, continuous-invariant vs.
    boundary-predicate distinction, and atomic single-use evidence fencing.
  - Separates obligation fulfillment assessment from evidence-delivery assessment
    and implements 5-category trace compliance (clock ticks never establish
    underlying fulfillment nonfulfillment without authoritative observation or
    a qualified completeness assumption).
  - Embeds full 8-field reservation binding and receipt quantity correspondence
    directly in reservation transition guards.
"""

from __future__ import annotations

import threading
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable


# ---------------------------------------------------------------------------
# E1 / E2: Independent Admissibility & Partial-Observability Oracle
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Candidate:
    principal: str
    action: str
    resource: str
    scope: str
    cost: int = 1


@dataclass(frozen=True)
class WorldFacts:
    """Complete or partial fact assignment (None indicates missing/unknown)."""
    values: dict[str, Any]


@dataclass
class OracleMandate:
    id: str
    principals: set[str]
    actions: set[str]
    resources: set[str]
    scopes: set[str]
    when: Callable[[Candidate, dict[str, Any]], bool | None]


@dataclass
class OracleHardPolicy:
    id: str
    modality: str  # "MUST" or "MUST_NOT"
    principals: set[str]
    actions: set[str]
    resources: set[str]
    scopes: set[str]
    condition: Callable[[Candidate, dict[str, Any]], bool | None]


@dataclass
class OracleTenet:
    id: str
    modality: str  # "SHOULD" or "SHOULD_NOT"
    when: Callable[[dict[str, Any]], bool | None]
    exceptions: tuple[Callable[[dict[str, Any]], bool | None], ...]
    prefer_pred: Callable[[Candidate], bool]
    over_pred: Callable[[Candidate], bool]
    precedence: int = 0


def _sel_match(allowed: set[str], value: str) -> bool:
    return "*" in allowed or value in allowed


def _k3_and(vals: list[bool | None]) -> bool | None:
    if any(v is False for v in vals):
        return False
    if all(v is True for v in vals):
        return True
    return None


def _k3_or(vals: list[bool | None]) -> bool | None:
    if any(v is True for v in vals):
        return True
    if all(v is False for v in vals):
        return False
    return None


def _k3_not(v: bool | None) -> bool | None:
    return None if v is None else (not v)


def oracle_admissible(
    cand: Candidate,
    facts: dict[str, Any],
    mandates: list[OracleMandate],
    hard_policies: list[OracleHardPolicy],
) -> str:
    """Return 'PERMITTED', 'DENIED', or 'INDETERMINATE' via Strong Kleene K3."""
    m_vals: list[bool | None] = []
    for m in mandates:
        if (
            _sel_match(m.principals, cand.principal)
            and _sel_match(m.actions, cand.action)
            and _sel_match(m.resources, cand.resource)
            and _sel_match(m.scopes, cand.scope)
        ):
            m_vals.append(m.when(cand, facts))
    m_truth = _k3_or(m_vals) if m_vals else False

    h_vals: list[bool | None] = []
    for h in hard_policies:
        if (
            _sel_match(h.principals, cand.principal)
            and _sel_match(h.actions, cand.action)
            and _sel_match(h.resources, cand.resource)
            and _sel_match(h.scopes, cand.scope)
        ):
            c = h.condition(cand, facts)
            h_vals.append(_k3_not(c) if h.modality == "MUST_NOT" else c)
    h_truth = _k3_and(h_vals) if h_vals else True

    overall = _k3_and([m_truth, h_truth])
    if overall is True:
        return "PERMITTED"
    if overall is False:
        return "DENIED"
    return "INDETERMINATE"


# ---------------------------------------------------------------------------
# E2: Independent SCC-Condensation Preference Choice Oracle
# ---------------------------------------------------------------------------

@dataclass
class PreferenceGraphResult:
    admissible: list[str]
    edges: list[tuple[str, str]]
    direct_conflicts: list[tuple[str, str]]
    unknown_pairs: list[tuple[str, str]]
    sccs: list[list[str]]
    cycles: list[list[str]]
    choice_set: list[str]


def tarjan_scc(nodes: list[str], adj: dict[str, set[str]]) -> list[list[str]]:
    """O(|V| + |E|) Tarjan SCC decomposition of a constructed preference graph."""
    index_counter = [0]
    stack: list[str] = []
    on_stack: set[str] = set()
    index: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    sccs: list[list[str]] = []

    def strongconnect(v: str) -> None:
        index[v] = index_counter[0]
        lowlink[v] = index_counter[0]
        index_counter[0] += 1
        stack.append(v)
        on_stack.add(v)
        for w in sorted(adj.get(v, set())):
            if w not in index:
                strongconnect(w)
                lowlink[v] = min(lowlink[v], lowlink[w])
            elif w in on_stack:
                lowlink[v] = min(lowlink[v], index[w])
        if lowlink[v] == index[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                comp.append(w)
                if w == v:
                    break
            sccs.append(sorted(comp))

    for n in sorted(nodes):
        if n not in index:
            strongconnect(n)
    return sccs


def condense_and_choose(
    adm: list[str],
    edges: list[tuple[str, str]],
    direct_conflicts: list[tuple[str, str]],
    unknown_pairs: list[tuple[str, str]],
) -> PreferenceGraphResult:
    """Condense finite strict preference graph and return union of source SCCs."""
    nodes = sorted(adm)
    adj: dict[str, set[str]] = {n: set() for n in nodes}
    for u, v in edges:
        if u in adj and v in adj and u != v:
            adj[u].add(v)

    sccs = tarjan_scc(nodes, adj)
    node_to_comp = {n: idx for idx, comp in enumerate(sccs) for n in comp}
    comp_indeg = {idx: 0 for idx in range(len(sccs))}
    for u, nbrs in adj.items():
        cu = node_to_comp[u]
        for v in nbrs:
            cv = node_to_comp[v]
            if cu != cv:
                comp_indeg[cv] += 1

    cycles = [comp for comp in sccs if len(comp) > 1]
    choice: list[str] = []
    for idx, comp in enumerate(sccs):
        if comp_indeg[idx] == 0:
            choice.extend(comp)
    choice.sort()
    return PreferenceGraphResult(
        admissible=nodes,
        edges=sorted(set(edges)),
        direct_conflicts=sorted(set(direct_conflicts)),
        unknown_pairs=sorted(set(unknown_pairs)),
        sccs=sccs,
        cycles=cycles,
        choice_set=choice,
    )


def oracle_preference_choice(
    candidates: dict[str, Candidate],
    admissible_names: list[str],
    facts: dict[str, Any],
    tenets: list[OracleTenet],
) -> PreferenceGraphResult:
    """Compute strict directed preference graph (O(|D|^2 |T|) pair evaluation)
    and condense via Tarjan SCC (O(|D| + |E|)).
    """
    adm = sorted(admissible_names)
    definite_votes: dict[tuple[str, str], list[int]] = defaultdict(list)
    uncertain_votes: dict[tuple[str, str], list[int]] = defaultdict(list)

    for i, a_name in enumerate(adm):
        for b_name in adm[i + 1 :]:
            a, b = candidates[a_name], candidates[b_name]
            for t in tenets:
                exc = _k3_or([fn(facts) for fn in t.exceptions]) if t.exceptions else False
                applies = _k3_and([t.when(facts), _k3_not(exc)])
                a_pref, a_over = t.prefer_pred(a), t.over_pred(a)
                b_pref, b_over = t.prefer_pred(b), t.over_pred(b)
                fav_a = _k3_and([applies, a_pref, not b_pref, b_over])
                fav_b = _k3_and([applies, b_pref, not a_pref, a_over])
                if t.modality == "SHOULD_NOT":
                    fav_a, fav_b = fav_b, fav_a
                if fav_a is True:
                    definite_votes[(a_name, b_name)].append(t.precedence)
                elif fav_a is None:
                    uncertain_votes[(a_name, b_name)].append(t.precedence)
                if fav_b is True:
                    definite_votes[(b_name, a_name)].append(t.precedence)
                elif fav_b is None:
                    uncertain_votes[(b_name, a_name)].append(t.precedence)

    edges: list[tuple[str, str]] = []
    conflicts: list[tuple[str, str]] = []
    unknown_pairs: list[tuple[str, str]] = []

    for i, a_name in enumerate(adm):
        for b_name in adm[i + 1 :]:
            ab = definite_votes.get((a_name, b_name), [])
            ba = definite_votes.get((b_name, a_name), [])
            u_ab = uncertain_votes.get((a_name, b_name), [])
            u_ba = uncertain_votes.get((b_name, a_name), [])

            max_ab = max(ab) if ab else None
            max_ba = max(ba) if ba else None
            max_u_ab = max(u_ab) if u_ab else None
            max_u_ba = max(u_ba) if u_ba else None

            if max_ab is not None and (max_ba is None or max_ab > max_ba):
                if max_u_ba is not None and max_u_ba >= max_ab:
                    unknown_pairs.append((a_name, b_name))
                else:
                    edges.append((a_name, b_name))
            elif max_ba is not None and (max_ab is None or max_ba > max_ab):
                if max_u_ab is not None and max_u_ab >= max_ba:
                    unknown_pairs.append((a_name, b_name))
                else:
                    edges.append((b_name, a_name))
            elif max_ab is not None and max_ba is not None and max_ab == max_ba:
                higher_u = any(
                    u is not None and u > max_ab for u in (max_u_ab, max_u_ba)
                )
                if higher_u:
                    unknown_pairs.append((a_name, b_name))
                else:
                    conflicts.append((a_name, b_name))
            else:
                if max_u_ab is not None or max_u_ba is not None:
                    unknown_pairs.append((a_name, b_name))

    return condense_and_choose(adm, edges, conflicts, unknown_pairs)


# ---------------------------------------------------------------------------
# Revision 5 Section 4.1: Static Normative Coverage Procedure
# ---------------------------------------------------------------------------

VALID_PRESERVATION_CLASSES = {
    "immutable_operation_binding",
    "monotonic_historical_evidence",
    "non_revocable_lease",
    "revocable_authority",
    "coordinated_reservation",
    "admission_time_revalidation",
    "atomic_target_predicate",
}

VALID_PREDICATE_KINDS = {
    "boundary_predicate",
    "continuous_invariant",
    "transition_constraint",
    "post_state_invariant",
    "temporal_obligation",
}


@dataclass(frozen=True)
class StaticClauseSpec:
    clause_id: str
    rule_id: str
    semantic_fragment: str
    required_assurance_profile: str
    predicate_kind: str = "boundary_predicate"
    state_dependencies: tuple[str, ...] = ()
    allowed_preservation_classes: tuple[str, ...] = ()
    required_boundary: str = "commit_boundary"
    requires_coordination: bool = False
    requires_evidence_mechanism: bool = False
    requires_immediate_revocation: bool = False


@dataclass(frozen=True)
class ProviderCapabilityContract:
    provider_id: str
    provider_version: str
    supported_fragments: frozenset[str]
    qualification_status: str  # "QUALIFIED", "SELF_DECLARED_ONLY", "UNQUALIFIED", "UNKNOWN"
    qualified_profiles: frozenset[str]
    supported_preservation_classes: frozenset[str]
    supported_boundaries: frozenset[str]
    supported_predicate_kinds: frozenset[str] = frozenset(VALID_PREDICATE_KINDS)
    trust_assumptions: frozenset[str] = frozenset()
    incompatible_assumptions: frozenset[str] = frozenset()
    has_coordination: bool = False
    has_evidence_verification: bool = False


@dataclass(frozen=True)
class StaticCoverageResult:
    """5-outcome static normative coverage analysis result (Rev 5 Sec. 4.1)."""
    outcome: str  # COMPATIBLE_AND_QUALIFIED | STATICALLY_COMPATIBLE_UNQUALIFIED | UNSUPPORTED | INCOMPATIBLE | UNRESOLVED
    clause_assignments: dict[str, str]
    clause_outcomes: dict[str, str]
    reasons: tuple[str, ...]


def check_static_coverage(
    clauses: list[StaticClauseSpec],
    providers: list[ProviderCapabilityContract],
) -> StaticCoverageResult:
    """Compile-time static coverage check: CheckStaticCoverage(N, C).

    Distinct from runtime witness validation. A provider's self-declared feature
    list is insufficient to return COMPATIBLE_AND_QUALIFIED.
    """
    if not clauses:
        return StaticCoverageResult(
            outcome="COMPATIBLE_AND_QUALIFIED",
            clause_assignments={},
            clause_outcomes={},
            reasons=(),
        )

    clause_assignments: dict[str, str] = {}
    clause_outcomes: dict[str, str] = {}
    reasons: list[str] = []
    selected_providers: list[ProviderCapabilityContract] = []

    for cl in clauses:
        if cl.predicate_kind not in VALID_PREDICATE_KINDS:
            clause_outcomes[cl.clause_id] = "UNRESOLVED"
            reasons.append(f"UNKNOWN_PREDICATE_KIND:{cl.clause_id}")
            continue
        if not cl.allowed_preservation_classes:
            clause_outcomes[cl.clause_id] = "UNRESOLVED"
            reasons.append(f"UNSPECIFIED_PRESERVATION_CLASS:{cl.clause_id}")
            continue

        # Filter providers that support the fragment, boundary, predicate kind, and mechanisms
        frag_matches = [p for p in providers if cl.semantic_fragment in p.supported_fragments]
        if not frag_matches:
            clause_outcomes[cl.clause_id] = "UNSUPPORTED"
            reasons.append(f"NO_PROVIDER_FOR_FRAGMENT:{cl.clause_id}:{cl.semantic_fragment}")
            continue

        best_qualified: ProviderCapabilityContract | None = None
        best_unqualified: ProviderCapabilityContract | None = None
        best_unresolved: ProviderCapabilityContract | None = None
        incompat_reasons: list[str] = []

        for p in frag_matches:
            if cl.predicate_kind not in p.supported_predicate_kinds:
                incompat_reasons.append(f"PREDICATE_KIND_UNSUPPORTED:{cl.clause_id}:{p.provider_id}")
                continue
            if cl.required_boundary not in p.supported_boundaries:
                incompat_reasons.append(f"BOUNDARY_UNSUPPORTED:{cl.clause_id}:{p.provider_id}")
                continue
            if cl.requires_coordination and not p.has_coordination:
                incompat_reasons.append(f"COORDINATION_MISSING:{cl.clause_id}:{p.provider_id}")
                continue
            if cl.requires_evidence_mechanism and not p.has_evidence_verification:
                incompat_reasons.append(f"EVIDENCE_MECH_MISSING:{cl.clause_id}:{p.provider_id}")
                continue

            # Compatible preservation class check against clause dependencies
            compatible_pcs: list[str] = []
            for pc in cl.allowed_preservation_classes:
                if pc not in p.supported_preservation_classes:
                    continue
                if pc == "immutable_operation_binding" and cl.state_dependencies:
                    incompat_reasons.append(f"IMMUTABLE_PC_WITH_MUTABLE_DEPS:{cl.clause_id}")
                    continue
                if pc == "non_revocable_lease" and cl.requires_immediate_revocation:
                    incompat_reasons.append(f"LEASE_INCOMPATIBLE_WITH_IMMEDIATE_REVOCATION:{cl.clause_id}")
                    continue
                if cl.predicate_kind == "continuous_invariant" and pc == "admission_time_revalidation":
                    incompat_reasons.append(f"CONTINUOUS_INVARIANT_NEEDS_CONTINUOUS_GUARD:{cl.clause_id}")
                    continue
                compatible_pcs.append(pc)

            if not compatible_pcs:
                incompat_reasons.append(f"NO_COMPATIBLE_PRESERVATION_CLASS:{cl.clause_id}:{p.provider_id}")
                continue

            # Local soundness qualification evidence check
            if p.qualification_status == "QUALIFIED" and cl.required_assurance_profile in p.qualified_profiles:
                best_qualified = p
                break
            elif p.qualification_status == "UNKNOWN":
                best_unresolved = p
            else:
                best_unqualified = p

        if best_qualified is not None:
            clause_assignments[cl.clause_id] = best_qualified.provider_id
            clause_outcomes[cl.clause_id] = "COMPATIBLE_AND_QUALIFIED"
            selected_providers.append(best_qualified)
        elif best_unqualified is not None:
            clause_assignments[cl.clause_id] = best_unqualified.provider_id
            clause_outcomes[cl.clause_id] = "STATICALLY_COMPATIBLE_UNQUALIFIED"
            selected_providers.append(best_unqualified)
            reasons.append(f"UNQUALIFIED_OR_SELF_DECLARED_ONLY:{cl.clause_id}:{best_unqualified.provider_id}")
        elif best_unresolved is not None:
            clause_outcomes[cl.clause_id] = "UNRESOLVED"
            reasons.append(f"QUALIFICATION_UNRESOLVED:{cl.clause_id}:{best_unresolved.provider_id}")
        else:
            clause_outcomes[cl.clause_id] = "INCOMPATIBLE"
            reasons.extend(incompat_reasons or [f"INCOMPATIBLE_PROVIDER:{cl.clause_id}"])

    # Cross-provider trust assumption mutual compatibility check (Criterion 6)
    all_assumptions: set[str] = set()
    for p in selected_providers:
        all_assumptions.update(p.trust_assumptions)
    for p in selected_providers:
        conflicts = all_assumptions.intersection(p.incompatible_assumptions)
        if conflicts:
            for c in sorted(conflicts):
                reasons.append(f"MUTUALLY_INCOMPATIBLE_ASSUMPTIONS:{p.provider_id}:{c}")

    # Aggregate overall outcome with strict precedence
    if any(r.startswith("MUTUALLY_INCOMPATIBLE_ASSUMPTIONS:") for r in reasons):
        overall = "INCOMPATIBLE"
    elif any(v == "UNSUPPORTED" for v in clause_outcomes.values()):
        overall = "UNSUPPORTED"
    elif any(v == "INCOMPATIBLE" for v in clause_outcomes.values()):
        overall = "INCOMPATIBLE"
    elif any(v == "UNRESOLVED" for v in clause_outcomes.values()):
        overall = "UNRESOLVED"
    elif any(v == "STATICALLY_COMPATIBLE_UNQUALIFIED" for v in clause_outcomes.values()):
        overall = "STATICALLY_COMPATIBLE_UNQUALIFIED"
    else:
        overall = "COMPATIBLE_AND_QUALIFIED"

    return StaticCoverageResult(
        outcome=overall,
        clause_assignments=clause_assignments,
        clause_outcomes=clause_outcomes,
        reasons=tuple(sorted(set(reasons))),
    )


# ---------------------------------------------------------------------------
# Revision 5 Sections 3 & 4.2-4.4: Runtime Witness Validation (Theorem 6)
# ---------------------------------------------------------------------------

class SingleUseEvidenceStore:
    """Thread-safe atomic single-use evidence fence (Rev 5 Sec. 4.3).

    Checking whether single-use evidence is currently unconsumed is insufficient
    under concurrency; evidence must be atomically reserved/consumed for exactly
    one logical operation within the protected consistency boundary.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._consumed_by: dict[str, str] = {}  # evidence_id -> op_id

    def atomic_consume(self, evidence_id: str, op_id: str) -> bool:
        """Atomically consume evidence_id for op_id; returns False if already claimed."""
        with self._lock:
            existing = self._consumed_by.get(evidence_id)
            if existing is not None:
                return False
            self._consumed_by[evidence_id] = op_id
            return True

    def consumed_by(self, evidence_id: str) -> str | None:
        with self._lock:
            return self._consumed_by.get(evidence_id)


@dataclass(frozen=True)
class CoverageWitness:
    """14-field operational coverage witness with Theorem 6 suffix-validation fields."""
    clause_id: str
    rule_id: str
    mandatory_semantic_id: str
    action_descriptor_id: str
    operation_content_digest: str
    unique_operation_id: str
    idempotency_scope: str
    resource_id: str
    resource_incarnation: str
    principal: str
    provider_id: str
    provider_version: str
    authority_epoch: int
    evidence_id: str
    trusted_issuer: str
    preservation_class: str
    consistency_boundary: str
    t_eval: datetime
    # C2 local clause soundness & integrity fields (Rev 5 Sec. 4.2)
    authenticated_favorable_verdict: bool = True
    evidence_integrity_verified: bool = True
    delegated_authority_id: str = "M1"
    # Temporal / preservation fields
    t_valid_until: datetime | None = None
    clock_skew_bound_sec: float = 0.0
    requires_immediate_revocation: bool = False
    is_historical_only: bool = False
    target_requires_current_validity: bool = True
    state_dependencies: tuple[str, ...] = ()
    # Theorem 6 suffix-induction & revalidation fields (Rev 5 Sec. 3.1-3.5)
    predicate_kind: str = "boundary_predicate"  # or "continuous_invariant"
    last_valid_index: int = 0
    commit_index: int = 1
    temporarily_false_before_last_valid: bool = False
    invalidated_after_last_valid: bool = False
    revalidation_state: str = "NOT_NEEDED"  # NOT_NEEDED | SUCCEEDED | REQUESTED_INCOMPLETE | FAILED
    revalidated_at_commit: bool = False
    fenced_epoch_at_commit: int | None = None
    active_reservation_bound_op_id: str | None = None
    target_version_checked_atomically: bool = False
    # Single-use vs reusable authority distinction (Rev 5 Sec. 4.3)
    evidence_reusability: str = "REUSABLE"  # "REUSABLE" or "SINGLE_USE"
    single_use_protected_fencing: bool = True


@dataclass(frozen=True)
class RuntimeWitnessValidationResult:
    admitted: bool
    reasons: tuple[str, ...]
    consumed_single_use_evidence: tuple[str, ...] = ()


def validate_runtime_witnesses(
    required_clauses: list[str],
    witnesses: list[CoverageWitness],
    *,
    commit_op_id: str,
    commit_action_descriptor_id: str = "act-restart",
    commit_content_digest: str,
    commit_principal: str = "sre-agent",
    commit_resource_id: str,
    commit_resource_incarnation: str,
    commit_mandatory_semantic_id: str,
    commit_authority_epoch: int,
    commit_boundary: str,
    t_eff: datetime,
    qualified_providers: dict[tuple[str, str], frozenset[str]] | None = None,
    trusted_issuers: frozenset[str] | None = None,
    revoked_epochs: set[int] | None = None,
    single_use_store: SingleUseEvidenceStore | None = None,
    used_single_use_evidence: set[str] | None = None,
) -> RuntimeWitnessValidationResult:
    """ValidateRuntimeWitnesses(operation, witnesses, commit_context) (Rev 5 Sec. 4.2).

    Verifies C1 binding alignment, C2 local clause soundness (qualified provider +
    authenticated favorable verdict), C3 suffix preservation from last successful
    authoritative validation index l_k through commitment boundary n, atomic
    single-use evidence consumption, and C4 joint consistency-boundary compatibility.

    Note (Rev 5 Sec. 4.4): Runtime witness validation establishes commitment-boundary
    admission only; post-state invariant preservation additionally requires the
    effect transition itself to satisfy its qualified transition contract.
    """
    revoked = revoked_epochs or set()
    used_ev = used_single_use_evidence or set()
    reasons: list[str] = []
    by_clause = {w.clause_id: w for w in witnesses}
    single_use_to_consume: list[CoverageWitness] = []

    for cid in required_clauses:
        if cid not in by_clause:
            reasons.append(f"MISSING_WITNESS:{cid}")
            continue
        w = by_clause[cid]

        # C1: Exact governed-operation, action, principal, resource, and composite semantic binding
        if w.action_descriptor_id != commit_action_descriptor_id:
            reasons.append(f"ACTION_DESCRIPTOR_MISMATCH:{cid}")
        if w.operation_content_digest != commit_content_digest:
            reasons.append(f"CONTENT_DIGEST_MISMATCH:{cid}")
        if w.unique_operation_id != commit_op_id:
            reasons.append(f"UNIQUE_OP_ID_MISMATCH:{cid}")
        if w.principal != commit_principal:
            reasons.append(f"PRINCIPAL_MISMATCH:{cid}")
        if w.resource_id != commit_resource_id or w.resource_incarnation != commit_resource_incarnation:
            reasons.append(f"RESOURCE_BINDING_MISMATCH:{cid}")
        if w.mandatory_semantic_id != commit_mandatory_semantic_id:
            reasons.append(f"MANDATORY_SEMANTIC_MISMATCH:{cid}")

        # C2: Local clause soundness via qualified provider contract + authenticated favorable evaluation
        if not w.evidence_integrity_verified:
            reasons.append(f"EVIDENCE_INTEGRITY_FAILED:{cid}")
        if trusted_issuers is not None and w.trusted_issuer not in trusted_issuers:
            reasons.append(f"UNTRUSTED_ISSUER:{cid}")
        if qualified_providers is not None:
            prov_clauses = qualified_providers.get((w.provider_id, w.provider_version))
            if prov_clauses is None or (cid not in prov_clauses and "*" not in prov_clauses):
                reasons.append(f"UNQUALIFIED_PROVIDER_LOCAL_SOUNDNESS:{cid}")
        if not w.authenticated_favorable_verdict:
            reasons.append(f"UNFAVORABLE_OR_UNAUTHENTICATED_EVALUATION:{cid}")

        # Single-use evidence pre-check (actual atomic consume occurs only after all checks pass)
        if w.evidence_reusability == "SINGLE_USE":
            if not w.single_use_protected_fencing:
                reasons.append(f"SINGLE_USE_EVIDENCE_UNFENCED:{cid}")
            if w.evidence_id in used_ev:
                reasons.append(f"SINGLE_USE_WITNESS_REUSED:{cid}")
            if single_use_store is not None and single_use_store.consumed_by(w.evidence_id) is not None:
                reasons.append(f"SINGLE_USE_EVIDENCE_ALREADY_CONSUMED:{cid}")
            single_use_to_consume.append(w)
        elif w.evidence_id in used_ev:
            reasons.append(f"SINGLE_USE_WITNESS_REUSED:{cid}")

        # Theorem 6 suffix-induction & revalidation checks (Rev 5 Sec. 3.1-3.3)
        if w.last_valid_index > w.commit_index:
            reasons.append(f"INVALID_VALIDATION_INDEX:{cid}")
        if w.t_eval > t_eff:
            reasons.append(f"FUTURE_WITNESS_EVAL:{cid}")

        # Continuous safety invariants cannot tolerate temporary violation even if valid at commit
        if w.predicate_kind == "continuous_invariant" and w.temporarily_false_before_last_valid:
            reasons.append(f"CONTINUOUS_INVARIANT_TEMPORARILY_VIOLATED:{cid}")

        # Revalidation must succeed (requested/incomplete or failed never suffices)
        if w.revalidation_state == "REQUESTED_INCOMPLETE":
            reasons.append(f"REVALIDATION_INCOMPLETE:{cid}")
        elif w.revalidation_state == "FAILED":
            reasons.append(f"REVALIDATION_FAILED:{cid}")
        elif w.temporarily_false_before_last_valid and w.revalidation_state != "SUCCEEDED":
            reasons.append(f"REESTABLISHMENT_REQUIRES_SUCCESSFUL_REVALIDATION:{cid}")

        # Suffix preservation: no invalidating transition on [l_k, n]
        if w.invalidated_after_last_valid:
            reasons.append(f"INVALIDATED_AFTER_LAST_SUCCESSFUL_VALIDATION:{cid}")

        # C3: Operational preservation-class proof obligations
        if w.preservation_class not in VALID_PRESERVATION_CLASSES:
            reasons.append(f"UNKNOWN_PRESERVATION_CLASS:{cid}")
            continue

        pc = w.preservation_class
        if pc == "immutable_operation_binding":
            if w.state_dependencies:
                reasons.append(f"IMMUTABLE_CLAUSE_HAS_MUTABLE_DEPS:{cid}")
        elif pc == "monotonic_historical_evidence":
            if w.target_requires_current_validity and w.is_historical_only:
                reasons.append(f"HISTORICAL_MISTAKEN_FOR_CURRENT_AUTH:{cid}")
        elif pc == "non_revocable_lease":
            if w.requires_immediate_revocation:
                reasons.append(f"LEASE_USED_WHERE_IMMEDIATE_REVOCATION_REQUIRED:{cid}")
            if w.t_valid_until is None:
                reasons.append(f"LEASE_MISSING_EXPIRY:{cid}")
            else:
                skew = timedelta(seconds=w.clock_skew_bound_sec)
                if t_eff > w.t_valid_until - skew:
                    reasons.append(f"LEASE_EXPIRED_WITH_SKEW:{cid}")
        elif pc == "revocable_authority":
            if w.authority_epoch in revoked:
                reasons.append(f"AUTHORITY_REVOKED:{cid}")
            if not w.revalidated_at_commit and w.fenced_epoch_at_commit != commit_authority_epoch:
                reasons.append(f"REVOCABLE_AUTHORITY_UNFENCED_AT_COMMIT:{cid}")
        elif pc == "coordinated_reservation":
            if w.active_reservation_bound_op_id != commit_op_id:
                reasons.append(f"RESERVATION_NOT_BOUND_TO_UNIQUE_OP:{cid}")
            if w.consistency_boundary != commit_boundary:
                reasons.append(f"INCOMPATIBLE_RESERVATION_BOUNDARY:{cid}")
        elif pc == "admission_time_revalidation":
            if not w.revalidated_at_commit or w.revalidation_state in ("REQUESTED_INCOMPLETE", "FAILED"):
                reasons.append(f"NOT_REVALIDATED_AT_ADMISSION:{cid}")
            if w.consistency_boundary != commit_boundary:
                reasons.append(f"REVALIDATION_OUTSIDE_COMMIT_BOUNDARY:{cid}")
        elif pc == "atomic_target_predicate":
            if not w.target_version_checked_atomically:
                reasons.append(f"NON_ATOMIC_TARGET_CHECK:{cid}")
            if w.consistency_boundary != commit_boundary:
                reasons.append(f"TARGET_CHECK_OUTSIDE_COMMIT_BOUNDARY:{cid}")

        # C4: Joint consistency boundary compatibility for all stateful clauses
        if pc not in ("immutable_operation_binding", "monotonic_historical_evidence"):
            if w.consistency_boundary != commit_boundary:
                if f"INCOMPATIBLE_CONSISTENCY_BOUNDARY:{cid}" not in reasons:
                    reasons.append(f"INCOMPATIBLE_CONSISTENCY_BOUNDARY:{cid}")

    if reasons:
        return RuntimeWitnessValidationResult(admitted=False, reasons=tuple(sorted(set(reasons))))

    # Atomic single-use evidence consumption within the protected boundary (Sec. 4.3)
    consumed: list[str] = []
    if single_use_store is not None and single_use_to_consume:
        for w in single_use_to_consume:
            if not single_use_store.atomic_consume(w.evidence_id, commit_op_id):
                reasons.append(f"SINGLE_USE_EVIDENCE_RACE_LOST:{w.clause_id}")
            else:
                consumed.append(w.evidence_id)
        if reasons:
            return RuntimeWitnessValidationResult(
                admitted=False,
                reasons=tuple(sorted(set(reasons))),
                consumed_single_use_evidence=tuple(consumed),
            )

    return RuntimeWitnessValidationResult(
        admitted=True,
        reasons=(),
        consumed_single_use_evidence=tuple(consumed),
    )


# ---------------------------------------------------------------------------
# Revision 5 Section 5: Separated Fulfillment & Evidence-Delivery Obligation Model
# ---------------------------------------------------------------------------

@dataclass
class DutyRecord:
    """Obligation duty separating fulfillment assessment from evidence-delivery assessment."""
    duty_id: str
    trigger_effect_id: str
    rule_id: str
    responsible: str
    required_outcome: str
    t_commit: datetime
    t_deadline: datetime
    # Optional explicit evidence-delivery requirement (independent of fulfillment deadline)
    evidence_delivery_deadline: datetime | None = None
    # Qualified completeness assumption: only when True may absence of evidence past
    # delivery deadline establish confirmed nonfulfillment
    completeness_assumption_qualified: bool = False
    # Independent Assessment 1: Fulfillment assessment
    # UNKNOWN | TIMELY_FULFILLED | LATE_FULFILLED | CONFIRMED_NONFULFILLMENT
    fulfillment_status: str = "UNKNOWN"
    # Independent Assessment 2: Evidence-delivery assessment
    # AWAITING_EVIDENCE | DELIVERED_ON_TIME | DELIVERED_LATE | DELIVERY_VIOLATED
    evidence_delivery_status: str = "AWAITING_EVIDENCE"
    # Operational lifecycle state
    # PENDING | OVERDUE_UNVERIFIED | CLOSED_FULFILLED | CLOSED_NONFULFILLMENT | DISCHARGED | SUPERSEDED
    operational_status: str = "PENDING"
    overdue_alert_recorded: bool = False
    historical_fulfillment_violation: bool = False
    historical_delivery_violation: bool = False
    fulfillment_t_occ: datetime | None = None
    fulfillment_t_issue: datetime | None = None
    fulfillment_t_ingest: datetime | None = None
    evidence_id: str | None = None
    assessment_log: list[str] = field(default_factory=list)


class ObligationTracker:
    """Revision 5 event-driven obligation automaton separating fulfillment from
    evidence delivery and implementing 5-category trace compliance.

    Key semantic invariants (Rev 5 Sec. 5):
      - A clock tick alone NEVER establishes CONFIRMED_NONFULFILLMENT of the
        underlying fulfillment duty unless a qualified completeness assumption
        explicitly makes missing evidence conclusive.
      - An explicitly declared evidence-delivery deadline may independently
        become DELIVERY_VIOLATED without falsely declaring fulfillment failed.
      - Late-arriving evidence proving t_occ <= t_deadline corrects fulfillment
        assessment to TIMELY_FULFILLED while preserving historical overdue alerts.
      - Late actual fulfillment (t_occ > t_deadline) or authorized discharge
        NEVER retroactively erases an established historical violation.
    """

    def __init__(self) -> None:
        self.duties: dict[tuple[str, str], DutyRecord] = {}

    def effect_committed(
        self,
        *,
        trigger_effect_id: str,
        rule_id: str,
        responsible: str,
        required_outcome: str,
        t_commit: datetime,
        deadline_sec: int,
        t_assess: datetime,
        evidence_delivery_deadline_sec: int | None = None,
        completeness_assumption_qualified: bool = False,
    ) -> DutyRecord:
        key = (trigger_effect_id, rule_id)
        if key in self.duties:
            return self.duties[key]
        t_deadline = t_commit + timedelta(seconds=deadline_sec)
        t_deliv = (
            t_commit + timedelta(seconds=evidence_delivery_deadline_sec)
            if evidence_delivery_deadline_sec is not None
            else None
        )
        rec = DutyRecord(
            duty_id=f"{trigger_effect_id}:{rule_id}",
            trigger_effect_id=trigger_effect_id,
            rule_id=rule_id,
            responsible=responsible,
            required_outcome=required_outcome,
            t_commit=t_commit,
            t_deadline=t_deadline,
            evidence_delivery_deadline=t_deliv,
            completeness_assumption_qualified=completeness_assumption_qualified,
        )
        rec.assessment_log.append(f"CREATED@{t_assess.isoformat()}")
        self.duties[key] = rec
        if t_assess > t_deadline or (t_deliv is not None and t_assess > t_deliv):
            self.clock_tick(t_assess)
        return rec

    def clock_tick(self, t_assess: datetime) -> None:
        """Advance assessment time. Clock alone yields OVERDUE_UNVERIFIED, never
        CONFIRMED_NONFULFILLMENT unless completeness_assumption_qualified is True.
        """
        for rec in self.duties.values():
            if rec.operational_status in ("DISCHARGED", "SUPERSEDED", "CLOSED_FULFILLED", "CLOSED_NONFULFILLMENT"):
                continue

            if rec.fulfillment_status == "UNKNOWN" and t_assess > rec.t_deadline:
                if not rec.overdue_alert_recorded:
                    rec.overdue_alert_recorded = True
                    rec.assessment_log.append(f"OVERDUE_ALERT@{t_assess.isoformat()}")
                if rec.operational_status == "PENDING":
                    rec.operational_status = "OVERDUE_UNVERIFIED"
                    rec.assessment_log.append(f"OVERDUE_UNVERIFIED@{t_assess.isoformat()}")

            if (
                rec.evidence_delivery_deadline is not None
                and rec.evidence_delivery_status == "AWAITING_EVIDENCE"
                and t_assess > rec.evidence_delivery_deadline
            ):
                rec.evidence_delivery_status = "DELIVERY_VIOLATED"
                rec.historical_delivery_violation = True
                rec.assessment_log.append(f"EVIDENCE_DELIVERY_VIOLATED@{t_assess.isoformat()}")
                # Only if a qualified completeness assumption makes missing evidence conclusive:
                if rec.completeness_assumption_qualified and rec.fulfillment_status == "UNKNOWN":
                    rec.fulfillment_status = "CONFIRMED_NONFULFILLMENT"
                    rec.historical_fulfillment_violation = True
                    rec.operational_status = "CLOSED_NONFULFILLMENT"
                    rec.assessment_log.append(f"CONFIRMED_NONFULFILLMENT_BY_COMPLETENESS@{t_assess.isoformat()}")

    def authoritative_nonfulfillment_observed(
        self,
        *,
        trigger_effect_id: str,
        rule_id: str,
        evidence_id: str,
        t_assess: datetime,
    ) -> tuple[bool, str]:
        """Authoritative observation establishes underlying nonfulfillment."""
        rec = self.duties.get((trigger_effect_id, rule_id))
        if rec is None:
            return False, "UNKNOWN_DUTY"
        if rec.fulfillment_status in ("TIMELY_FULFILLED", "LATE_FULFILLED"):
            return False, "CONFLICTING_WITH_ESTABLISHED_FULFILLMENT"
        rec.fulfillment_status = "CONFIRMED_NONFULFILLMENT"
        rec.historical_fulfillment_violation = True
        rec.operational_status = "CLOSED_NONFULFILLMENT"
        rec.evidence_id = evidence_id
        rec.assessment_log.append(f"AUTHORITATIVE_NONFULFILLMENT({evidence_id})@{t_assess.isoformat()}")
        return True, "CONFIRMED_NONFULFILLMENT"

    def fulfillment_received(
        self,
        *,
        trigger_effect_id: str,
        rule_id: str,
        evidence_id: str,
        subject: str,
        outcome: str,
        t_occ: datetime,
        t_issue: datetime,
        t_ingest: datetime,
    ) -> tuple[bool, str]:
        key = (trigger_effect_id, rule_id)
        rec = self.duties.get(key)
        if rec is None:
            return False, "UNKNOWN_DUTY"
        if subject != rec.responsible or outcome != rec.required_outcome:
            return False, "UNRELATED_OR_MISBOUND_EVIDENCE"
        if t_occ < rec.t_commit:
            return False, "IMPERMISSIBLE_PRE_TRIGGER_EVIDENCE"
        if t_issue < t_occ or t_ingest < t_issue:
            return False, "INCONSISTENT_EVIDENCE_TIMESTAMPS"
        if rec.operational_status in ("DISCHARGED", "SUPERSEDED"):
            return False, "DUTY_ALREADY_CLOSED"

        rec.fulfillment_t_occ = t_occ
        rec.fulfillment_t_issue = t_issue
        rec.fulfillment_t_ingest = t_ingest
        rec.evidence_id = evidence_id

        # Independent Evidence-Delivery Assessment
        if rec.evidence_delivery_deadline is not None:
            if t_ingest <= rec.evidence_delivery_deadline:
                rec.evidence_delivery_status = "DELIVERED_ON_TIME"
            else:
                rec.evidence_delivery_status = "DELIVERED_LATE"
                rec.historical_delivery_violation = True
        else:
            if t_ingest <= rec.t_deadline:
                rec.evidence_delivery_status = "DELIVERED_ON_TIME"
            else:
                rec.evidence_delivery_status = "DELIVERED_LATE"

        # Independent Fulfillment Assessment (anchored to trusted occurrence time t_occ)
        if t_occ <= rec.t_deadline:
            # Correct earlier epistemic UNKNOWN/OVERDUE_UNVERIFIED assessment;
            # never delete historical overdue alert from audit log.
            rec.fulfillment_status = "TIMELY_FULFILLED"
            rec.operational_status = "CLOSED_FULFILLED"
            tag = "CORRECTED_TIMELY_AFTER_OVERDUE" if rec.overdue_alert_recorded else "TIMELY_FULFILLED"
            rec.assessment_log.append(f"{tag}@occ={t_occ.isoformat()},ingest={t_ingest.isoformat()}")
            return True, tag
        else:
            rec.overdue_alert_recorded = True
            rec.fulfillment_status = "LATE_FULFILLED"
            rec.historical_fulfillment_violation = True
            rec.operational_status = "CLOSED_FULFILLED"
            rec.assessment_log.append(f"LATE_FULFILLED@occ={t_occ.isoformat()},ingest={t_ingest.isoformat()}")
            return True, "LATE_FULFILLED"

    def authorized_discharge(self, trigger_effect_id: str, rule_id: str, auth_id: str, t_assess: datetime) -> bool:
        rec = self.duties.get((trigger_effect_id, rule_id))
        if rec is None:
            return False
        # Closes future operational liability without erasing established historical violations!
        rec.operational_status = "DISCHARGED"
        rec.assessment_log.append(f"DISCHARGED({auth_id})@{t_assess.isoformat()}")
        return True

    def authorized_supersession(
        self, trigger_effect_id: str, rule_id: str, replacement_id: str, auth_id: str, t_assess: datetime
    ) -> bool:
        rec = self.duties.get((trigger_effect_id, rule_id))
        if rec is None:
            return False
        rec.operational_status = "SUPERSEDED"
        rec.assessment_log.append(f"SUPERSEDED({replacement_id},{auth_id})@{t_assess.isoformat()}")
        return True

    def trace_compliance(self, *, trace_completed: bool = False) -> str:
        """5-category trace compliance assessment (Rev 5 Sec. 5.4):
          - ESTABLISHED_NONCOMPLIANT_PREFIX
          - OVERDUE_UNRESOLVED
          - INCONCLUSIVE_TRACE
          - COMPLETED_COMPLIANT_TRACE
          - ESTABLISHED_COMPLIANT_PREFIX
        """
        # 1. Any confirmed historical fulfillment or delivery violation => noncompliant
        for rec in self.duties.values():
            if rec.historical_fulfillment_violation or rec.historical_delivery_violation:
                return "ESTABLISHED_NONCOMPLIANT_PREFIX"

        # 2. Check unresolved/overdue duties
        any_overdue_unresolved = False
        any_pending_unresolved = False
        for rec in self.duties.values():
            if rec.operational_status == "OVERDUE_UNVERIFIED":
                any_overdue_unresolved = True
            elif rec.operational_status == "PENDING":
                any_pending_unresolved = True

        if any_overdue_unresolved:
            return "INCONCLUSIVE_TRACE" if trace_completed else "OVERDUE_UNRESOLVED"
        if any_pending_unresolved:
            return "INCONCLUSIVE_TRACE" if trace_completed else "ESTABLISHED_COMPLIANT_PREFIX"
        return "COMPLETED_COMPLIANT_TRACE" if trace_completed else "ESTABLISHED_COMPLIANT_PREFIX"


# ---------------------------------------------------------------------------
# Revision 5 Section 6: 8-Field Reservation Identity & Occupancy Model
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ReservationIdentity:
    """Full 8-field reservation identity embedded directly in transition guards."""
    reservation_id: str
    unique_op_id: str
    operation_content_digest: str
    principal: str
    authority_epoch: int
    resource_id: str
    resource_incarnation: str
    budget_id: str
    quantity: int
    accounting_epoch: int = 1


@dataclass(frozen=True)
class CommitReceipt:
    """Qualified receipt establishing committed consumption <= reserved quantity."""
    receipt_id: str
    unique_op_id: str
    operation_content_digest: str
    resource_id: str
    resource_incarnation: str
    committed_quantity: int
    qualified_issuer: bool = True


class BoundedReservationModel:
    """Reference 6-state bounded reservation automaton with explicit 8-field guards.

    Distinguishes:
      - IDEMPOTENT_REPLAY (identical request returning existing outcome)
      - REJECTED_DUPLICATE_TRANSITION (invalid repeated transition)
      - CONFLICTING_OP_ID_REUSE (same op_id with altered binding fields)
    """

    def __init__(self, budget_id: str, cap: int, accounting_epoch: int = 1) -> None:
        self.budget_id = budget_id
        self.cap = cap
        self.accounting_epoch = accounting_epoch
        self.draining = False
        self.drain_watermark = cap
        self.holds: dict[str, dict[str, Any]] = {}  # keyed by unique_op_id
        self.fenced_ops: set[str] = set()
        self.committed_effects: dict[str, int] = {}

    @property
    def active_liability(self) -> int:
        return sum(
            h["ident"].quantity
            for h in self.holds.values()
            if h["state"] in ("RESERVED", "EFFECT_PENDING", "OUTCOME_UNKNOWN", "COMMITTED")
        )

    @property
    def effective_bound(self) -> int:
        """Dynamic high-water bound max(B_t, W_t) from Proposition 3 (Rev 7)."""
        return max(self.cap, self.drain_watermark)

    @property
    def physical_occupancy(self) -> int:
        return sum(self.committed_effects.values())

    def _update_drain_state(self) -> None:
        """Monotonically tighten drain watermark W_t and exit draining once active_liability <= cap."""
        if self.draining:
            self.drain_watermark = min(self.drain_watermark, max(self.cap, self.active_liability))
            if self.active_liability <= self.cap:
                self.draining = False
                self.drain_watermark = self.cap
        else:
            self.drain_watermark = self.cap

    def invariant_holds(self) -> bool:
        """Check Proposition 3 dynamic-capacity high-water draining invariant."""
        if self.active_liability > self.effective_bound:
            return False
        if not self.draining and self.active_liability > self.cap:
            return False
        return True

    def reserve(self, ident: ReservationIdentity, ttl_sec: int, now: datetime) -> tuple[bool, str]:
        if ident.budget_id != self.budget_id or ident.accounting_epoch != self.accounting_epoch:
            return False, "BUDGET_OR_EPOCH_MISMATCH"
        if ident.quantity <= 0:
            return False, "NON_POSITIVE_QUANTITY"

        existing = self.holds.get(ident.unique_op_id)
        if existing is not None:
            if existing["ident"] == ident:
                return True, "IDEMPOTENT_REPLAY"
            return False, "CONFLICTING_OP_ID_REUSE"

        if self.draining:
            return False, "CAPACITY_DRAINING"
        if self.active_liability + ident.quantity > self.cap:
            return False, "INSUFFICIENT_CAPACITY"

        self.holds[ident.unique_op_id] = {
            "ident": ident,
            "state": "RESERVED",
            "expires": now + timedelta(seconds=ttl_sec),
            "committed_receipt": None,
        }
        return True, "RESERVED"

    def begin_effect(self, ident: ReservationIdentity, now: datetime) -> tuple[bool, str]:
        h = self.holds.get(ident.unique_op_id)
        if h is None:
            return False, "UNKNOWN_RESERVATION"
        if h["ident"] != ident:
            return False, "CONFLICTING_OP_ID_REUSE"
        if h["state"] == "EFFECT_PENDING":
            return True, "IDEMPOTENT_REPLAY"
        if h["state"] != "RESERVED":
            return False, "REJECTED_DUPLICATE_TRANSITION"
        if now >= h["expires"]:
            return False, "RESERVATION_EXPIRED"
        h["state"] = "EFFECT_PENDING"
        return True, "EFFECT_PENDING"

    def expire_unused(self, now: datetime) -> int:
        cnt = 0
        for h in self.holds.values():
            if h["state"] == "RESERVED" and now >= h["expires"]:
                h["state"] = "RELEASED"
                cnt += 1
        if cnt:
            self._update_drain_state()
        return cnt

    def mark_unknown(self, unique_op_id: str) -> tuple[bool, str]:
        h = self.holds.get(unique_op_id)
        if h is None or h["state"] != "EFFECT_PENDING":
            return False, "INVALID_TRANSITION"
        h["state"] = "OUTCOME_UNKNOWN"
        return True, "OUTCOME_UNKNOWN"

    def commit(self, receipt: CommitReceipt) -> tuple[bool, str]:
        if receipt.unique_op_id in self.fenced_ops:
            return False, "OPERATION_TERMINALLY_FENCED"
        h = self.holds.get(receipt.unique_op_id)
        if h is None:
            return False, "UNKNOWN_RESERVATION"
        ident: ReservationIdentity = h["ident"]
        if not receipt.qualified_issuer:
            return False, "UNQUALIFIED_RECEIPT_ISSUER"
        if (
            receipt.operation_content_digest != ident.operation_content_digest
            or receipt.resource_id != ident.resource_id
            or receipt.resource_incarnation != ident.resource_incarnation
        ):
            return False, "RECEIPT_BINDING_MISMATCH"
        if receipt.committed_quantity > ident.quantity or receipt.committed_quantity < 0:
            return False, "COMMITTED_QUANTITY_EXCEEDS_RESERVED"

        if h["state"] == "COMMITTED":
            if h["committed_receipt"] == receipt:
                return True, "IDEMPOTENT_REPLAY"
            return False, "REJECTED_DUPLICATE_TRANSITION"
        if h["state"] not in ("EFFECT_PENDING", "OUTCOME_UNKNOWN"):
            return False, "INVALID_STATE_FOR_COMMIT"

        h["state"] = "COMMITTED"
        h["committed_receipt"] = receipt
        self.committed_effects[receipt.unique_op_id] = receipt.committed_quantity
        return True, "COMMITTED"

    def release_unknown(self, ident: ReservationIdentity, *, terminal_non_commit_fenced: bool) -> tuple[bool, str]:
        h = self.holds.get(ident.unique_op_id)
        if h is None:
            return False, "UNKNOWN_RESERVATION"
        if h["ident"] != ident:
            return False, "CONFLICTING_OP_ID_REUSE"
        if h["state"] == "RELEASED":
            return True, "IDEMPOTENT_REPLAY"
        if h["state"] != "OUTCOME_UNKNOWN":
            return False, "INVALID_STATE_FOR_RELEASE"
        if not terminal_non_commit_fenced:
            return False, "NON_FENCED_SNAPSHOT_RELEASE_FORBIDDEN"
        self.fenced_ops.add(ident.unique_op_id)
        h["state"] = "RELEASED"
        self._update_drain_state()
        return True, "RELEASED"

    def contract_capacity(self, new_cap: int, *, mode: str) -> str:
        if new_cap < 0:
            raise ValueError("capacity must be non-negative")
        if self.active_liability <= new_cap:
            self.cap = new_cap
            self.draining = False
            self.drain_watermark = new_cap
            return "APPLIED"
        if mode == "reject":
            return "REJECTED_EXCEEDS_ACTIVE_LIABILITY"
        if mode == "drain":
            self.cap = new_cap
            self.draining = True
            self.drain_watermark = max(new_cap, self.active_liability)
            return "DRAINING"
        raise ValueError(mode)

    def recover(self, ident: ReservationIdentity, *, verified_recovery_receipt: bool = True) -> tuple[bool, str]:
        if not verified_recovery_receipt:
            return False, "UNVERIFIED_RECOVERY"
        h = self.holds.get(ident.unique_op_id)
        if h is None:
            return False, "UNKNOWN_RESERVATION"
        if h["ident"] != ident:
            return False, "CONFLICTING_OP_ID_REUSE"
        if h["state"] == "RECONCILED":
            return True, "IDEMPOTENT_REPLAY"
        if h["state"] != "COMMITTED":
            return False, "INVALID_STATE_FOR_RECOVERY"
        h["state"] = "RECONCILED"
        self.committed_effects.pop(ident.unique_op_id, None)
        self._update_drain_state()
        return True, "RECONCILED"


# ---------------------------------------------------------------------------
# Revision 7 Lemma 1: Operational Preservation-Class Suffix Discharge Oracle
# ---------------------------------------------------------------------------

# Maps each preservation class to the set of invalidating transition kinds that
# its operational premise R(mu_k, Theta_k) excludes on the suffix (l_k, n].
PRESERVATION_EXCLUDED_TRANSITIONS: dict[str, frozenset[str]] = {
    "immutable_operation_binding": frozenset(),  # Inv(phi) = empty (op fields immutable)
    "monotonic_historical_evidence": frozenset({"HISTORY_ERASURE"}),
    "non_revocable_lease": frozenset({"EARLY_LEASE_REVOCATION", "CLOCK_EXCEEDS_EXPIRY_MINUS_SKEW"}),
    "revocable_authority": frozenset({"AUTHORITY_EPOCH_ADVANCE", "UNFENCED_REVOCATION"}),
    "coordinated_reservation": frozenset({"UNSERIALIZED_OCCUPANCY_WRITE", "PREMATURE_HOLD_RELEASE"}),
    "admission_time_revalidation": frozenset({"ANY_STATE_MUTATION_AFTER_COMMIT_EVAL"}),
    "atomic_target_predicate": frozenset({"TARGET_VERSION_OR_INCARNATION_MUTATION"}),
}


@dataclass(frozen=True)
class SuffixTransition:
    kind: str
    invalidates_clause: bool
    permitted_by_operational_premise: bool


def check_lemma1_preservation_discharge(
    preservation_class: str,
    suffix_transitions: tuple[SuffixTransition, ...],
    *,
    clause_depends_only_on_immutable_fields: bool = False,
    evaluated_at_commit_boundary: bool = False,
) -> tuple[bool, str]:
    """Executable oracle for Lemma 1 (Preservation-Class Suffix Discharge).

    Verifies that under the operational premise R(mu_k, Theta_k) of `preservation_class`,
    no transition permitted on the suffix (l_k, n] belongs to Inv(phi_k).
    """
    if preservation_class not in VALID_PRESERVATION_CLASSES:
        return False, "UNKNOWN_PRESERVATION_CLASS"
    if preservation_class == "immutable_operation_binding":
        if not clause_depends_only_on_immutable_fields:
            return False, "PREMISE_VIOLATED_MUTABLE_DEP"
        for tr in suffix_transitions:
            if tr.invalidates_clause:
                return False, f"INVALIDATING_TRANSITION_ON_IMMUTABLE:{tr.kind}"
        return True, "DISCHARGED_IMMUTABLE"
    if preservation_class in ("admission_time_revalidation", "atomic_target_predicate"):
        if not evaluated_at_commit_boundary:
            return False, "PREMISE_VIOLATED_NON_EMPTY_SUFFIX"
        if suffix_transitions:
            return False, "PREMISE_VIOLATED_POST_EVAL_TRANSITION"
        return True, f"DISCHARGED_EMPTY_SUFFIX:{preservation_class}"

    excluded = PRESERVATION_EXCLUDED_TRANSITIONS[preservation_class]
    for tr in suffix_transitions:
        if tr.invalidates_clause:
            # Operational premise R(mu_k, Theta_k) must exclude every invalidating transition on (l_k, n]
            if tr.permitted_by_operational_premise or tr.kind not in excluded:
                return False, f"SUFFIX_INVALIDATION_PERMITTED:{tr.kind}"
    return True, f"DISCHARGED:{preservation_class}"


# ---------------------------------------------------------------------------
# E4: Independent Support-Set & Scoped Reuse Oracle
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SupportAtom:
    kind: str
    key: str
    pin: str
    expires_at: datetime | None = None


@dataclass
class OracleJudgmentNode:
    id: str
    claim: str
    owner: str
    disclosure: str
    valid_until: datetime | None
    support_sets: tuple[tuple[SupportAtom, ...], ...]
    missing_dependency: bool = False
    resource_scope: str = "production/i1"
    governance_id: str = "gov-v1"
    assurance: str = "VERIFIED"
    trusted_issuer: bool = True


def oracle_node_validity(
    node: OracleJudgmentNode,
    now: datetime,
    current_pins: dict[tuple[str, str], tuple[str, str]],
) -> str:
    """Evaluate every overlapping support set with explicit precedence."""
    if node.claim == "effect":
        return "HISTORICAL_PRESERVED"
    if node.valid_until is not None and now >= node.valid_until:
        return "EXPIRED"
    if not node.support_sets:
        return "UNRESOLVED" if node.missing_dependency else "SUPPORTED"

    any_unresolved = node.missing_dependency
    for sset in node.support_sets:
        sset_invalid = False
        sset_unresolved = False
        for atom in sset:
            if atom.expires_at is not None and now >= atom.expires_at:
                sset_invalid = True
                break
            present = current_pins.get((atom.kind, atom.key))
            if present is None:
                sset_unresolved = True
            else:
                cur_pin, cur_status = present
                if cur_status != "CURRENT" or cur_pin != atom.pin:
                    sset_invalid = True
                    break
        if not sset_invalid and not sset_unresolved:
            return "SUPPORTED"
        if not sset_invalid and sset_unresolved:
            any_unresolved = True
    return "UNRESOLVED" if any_unresolved else "INVALID"


def oracle_can_reuse(
    node: OracleJudgmentNode,
    requester: str,
    target_claim: str,
    now: datetime,
    current_pins: dict[tuple[str, str], tuple[str, str]],
    *,
    required_scope: str = "production/i1",
    required_governance_id: str = "gov-v1",
    require_verified_assurance: bool = True,
) -> bool:
    """Formal 9-condition scoped reasoning reuse predicate."""
    if not node.trusted_issuer:
        return False
    if node.owner != requester and node.disclosure != "SHARED":
        return False
    if node.resource_scope != required_scope:
        return False
    if node.governance_id != required_governance_id:
        return False
    if node.claim == "effect":
        return target_claim == "historical_evidence"
    if require_verified_assurance and node.assurance != "VERIFIED":
        return False
    if target_claim in ("reservation", "authorization", "effect"):
        return False
    if node.claim != "observation":
        return False
    return oracle_node_validity(node, now, current_pins) == "SUPPORTED"
