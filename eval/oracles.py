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
from collections.abc import Sequence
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
# Revision 6: Independent Fail-Closed Runtime Witness Validation Oracle
# ---------------------------------------------------------------------------

VALID_EVIDENCE_REUSABILITY = {"REUSABLE", "SINGLE_USE"}
VALID_REVALIDATION_STATES = {"NOT_NEEDED", "SUCCEEDED", "REQUESTED_INCOMPLETE", "FAILED"}


class SingleUseEvidenceStore:
    """Thread-safe independent single-use evidence fence (IN_PROCESS_ONLY oracle)."""

    durability_profile = "IN_PROCESS_ONLY"

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._records: dict[str, tuple[str, str]] = {}  # evidence_id -> (state, op_id)

    def status_of(self, evidence_id: str) -> tuple[str, str | None]:
        with self._lock:
            entry = self._records.get(evidence_id)
            return ("AVAILABLE", None) if entry is None else entry

    def consumed_by(self, evidence_id: str) -> str | None:
        _, owner = self.status_of(evidence_id)
        return owner

    def reserve_all(self, evidence_ids: tuple[str, ...] | list[str], op_id: str) -> tuple[bool, tuple[str, ...]]:
        uniq = tuple(dict.fromkeys(evidence_ids))
        with self._lock:
            conflicts = [
                eid for eid in uniq
                if eid in self._records and self._records[eid] != ("RESERVED_FOR_OPERATION", op_id)
            ]
            if conflicts:
                return False, tuple(conflicts)
            for eid in uniq:
                self._records[eid] = ("RESERVED_FOR_OPERATION", op_id)
            return True, ()

    def consume_all(self, evidence_ids: tuple[str, ...] | list[str], op_id: str) -> tuple[bool, tuple[str, ...]]:
        uniq = tuple(dict.fromkeys(evidence_ids))
        with self._lock:
            conflicts = [
                eid for eid in uniq
                if eid in self._records and self._records[eid] != ("RESERVED_FOR_OPERATION", op_id)
            ]
            if conflicts:
                return False, tuple(conflicts)
            for eid in uniq:
                self._records[eid] = ("CONSUMED", op_id)
            return True, ()

    def release_reserved(self, evidence_ids: tuple[str, ...] | list[str], op_id: str) -> int:
        cnt = 0
        with self._lock:
            for eid in dict.fromkeys(evidence_ids):
                if self._records.get(eid) == ("RESERVED_FOR_OPERATION", op_id):
                    del self._records[eid]
                    cnt += 1
        return cnt

    def atomic_consume(self, evidence_id: str, op_id: str) -> bool:
        ok, _ = self.consume_all((evidence_id,), op_id)
        return ok


@dataclass(frozen=True)
class ExpectedReservation:
    budget_id: str
    accounting_epoch: int
    required_quantity: int
    reservation_id: str | None = None


@dataclass(frozen=True)
class CoverageWitness:
    """14-field operational coverage witness with fail-closed security defaults (Rev 6)."""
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
    # C2 local clause soundness & integrity fields (FAIL CLOSED by default in Rev 6)
    authenticated_favorable_verdict: bool = False
    evidence_integrity_verified: bool = False
    action_descriptor_version: str = "1.0"
    delegated_authority_id: str = "M1"
    authority_domain: str = "default"
    # Temporal / preservation fields
    t_valid_until: datetime | None = None
    clock_skew_bound_sec: float = 0.0
    requires_immediate_revocation: bool = False
    lease_non_revocable_contract: bool = False
    is_historical_only: bool = False
    target_requires_current_validity: bool = True
    state_dependencies: tuple[str, ...] = ()
    immutable_dependency_verified: bool = False
    # Suffix-induction & revalidation fields (C3)
    predicate_kind: str = "boundary_predicate"
    last_valid_index: int = 0
    commit_index: int = 1
    temporarily_false_before_last_valid: bool = False
    invalidated_after_last_valid: bool = False
    revalidation_state: str = "NOT_NEEDED"
    revalidated_at_commit: bool = False
    fenced_epoch_at_commit: int | None = None
    active_reservation_bound_op_id: str | None = None
    reservation_id: str | None = None
    budget_id: str | None = None
    accounting_epoch: int | None = None
    reserved_quantity: int | None = None
    target_version_checked_atomically: bool = False
    # Single-use vs reusable authority distinction (FAIL CLOSED by default in Rev 6)
    evidence_reusability: str = "REUSABLE"
    single_use_protected_fencing: bool = False


@dataclass(frozen=True)
class RuntimeWitnessValidationResult:
    admitted: bool
    reasons: tuple[str, ...]
    consumed_single_use_evidence: tuple[str, ...] = ()
    classification: str = "QUALIFIED_ADMISSION"


def validate_runtime_witnesses(
    required_clauses: list[str],
    witnesses: list[CoverageWitness],
    *,
    commit_op_id: str,
    commit_action_descriptor_id: str = "act-restart",
    commit_action_descriptor_version: str | None = None,
    commit_content_digest: str,
    commit_idempotency_scope: str | None = None,
    commit_principal: str = "sre-agent",
    commit_delegated_authority_id: str | None = None,
    commit_authority_domain: str | None = None,
    commit_resource_id: str,
    commit_resource_incarnation: str,
    commit_mandatory_semantic_id: str,
    commit_authority_epoch: int,
    commit_boundary: str,
    t_eff: datetime,
    required_clause_rules: dict[str, str] | None = None,
    qualified_providers: dict[tuple[str, str], frozenset[str]] | None = None,
    trusted_issuers: frozenset[str] | None = None,
    revoked_epochs: set[int] | None = None,
    single_use_store: SingleUseEvidenceStore | None = None,
    used_single_use_evidence: set[str] | None = None,
    expected_reservations: dict[str, ExpectedReservation] | None = None,
    authority_source_authoritative: bool = True,
    min_authority_epoch: int | None = None,
    qualified_mode: bool = True,
) -> RuntimeWitnessValidationResult:
    """Independent fail-closed ValidateRuntimeWitnesses oracle (Revision 6)."""
    import math

    revoked = revoked_epochs or set()
    used_ev = used_single_use_evidence or set()
    reasons: list[str] = []

    if qualified_mode:
        if not trusted_issuers:
            reasons.append("MISSING_TRUSTED_ISSUERS_POLICY")
        if not qualified_providers:
            reasons.append("MISSING_QUALIFIED_PROVIDER_REGISTRY")
        if not authority_source_authoritative:
            reasons.append("STALE_OR_UNVERIFIED_AUTHORITY_SOURCE")
        if min_authority_epoch is not None and commit_authority_epoch < min_authority_epoch:
            reasons.append("AUTHORITY_EPOCH_ROLLBACK")
        if commit_authority_epoch in revoked:
            reasons.append("COMMIT_AUTHORITY_EPOCH_REVOKED")
        if not required_clauses:
            reasons.append("EMPTY_REQUIRED_CLAUSES")

    grouped: dict[str, list[CoverageWitness]] = {}
    for w in witnesses:
        grouped.setdefault(w.clause_id, []).append(w)

    single_use_to_consume: list[CoverageWitness] = []

    for cid in required_clauses:
        cands = grouped.get(cid, [])
        if not cands:
            reasons.append(f"MISSING_WITNESS:{cid}")
            continue
        if len(cands) > 1:
            reasons.append(f"CONFLICTING_DUPLICATE_WITNESS:{cid}")
            continue
        w = cands[0]

        if w.predicate_kind not in VALID_PREDICATE_KINDS:
            reasons.append(f"UNKNOWN_PREDICATE_KIND:{cid}")
        if w.evidence_reusability not in VALID_EVIDENCE_REUSABILITY:
            reasons.append(f"UNKNOWN_EVIDENCE_REUSABILITY:{cid}")
        if w.revalidation_state not in VALID_REVALIDATION_STATES:
            reasons.append(f"UNKNOWN_REVALIDATION_STATE:{cid}")
        if w.preservation_class not in VALID_PRESERVATION_CLASSES:
            reasons.append(f"UNKNOWN_PRESERVATION_CLASS:{cid}")

        # C1 binding checks
        if w.action_descriptor_id != commit_action_descriptor_id:
            reasons.append(f"ACTION_DESCRIPTOR_MISMATCH:{cid}")
        if commit_action_descriptor_version is not None and w.action_descriptor_version != commit_action_descriptor_version:
            reasons.append(f"ACTION_DESCRIPTOR_VERSION_MISMATCH:{cid}")
        if w.operation_content_digest != commit_content_digest:
            reasons.append(f"CONTENT_DIGEST_MISMATCH:{cid}")
        if w.unique_operation_id != commit_op_id:
            reasons.append(f"UNIQUE_OP_ID_MISMATCH:{cid}")
        if commit_idempotency_scope is not None and w.idempotency_scope != commit_idempotency_scope:
            reasons.append(f"IDEMPOTENCY_SCOPE_MISMATCH:{cid}")
        if w.principal != commit_principal:
            reasons.append(f"PRINCIPAL_MISMATCH:{cid}")
        if commit_delegated_authority_id is not None and w.delegated_authority_id != commit_delegated_authority_id:
            reasons.append(f"DELEGATED_AUTHORITY_MISMATCH:{cid}")
        if commit_authority_domain is not None and w.authority_domain != commit_authority_domain:
            reasons.append(f"AUTHORITY_DOMAIN_MISMATCH:{cid}")
        if w.resource_id != commit_resource_id or w.resource_incarnation != commit_resource_incarnation:
            reasons.append(f"RESOURCE_BINDING_MISMATCH:{cid}")
        if w.mandatory_semantic_id != commit_mandatory_semantic_id:
            reasons.append(f"MANDATORY_SEMANTIC_MISMATCH:{cid}")
        if required_clause_rules is not None:
            exp_rule = required_clause_rules.get(cid)
            if exp_rule is None:
                reasons.append(f"MISSING_REQUIRED_RULE_MAPPING:{cid}")
            elif w.rule_id != exp_rule:
                reasons.append(f"SOURCE_RULE_MISMATCH:{cid}")

        # C2 local clause soundness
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

        # Single-use evidence checks
        if w.evidence_reusability == "SINGLE_USE":
            if w.is_historical_only:
                reasons.append(f"HISTORICAL_RECEIPT_MARKED_SINGLE_USE:{cid}")
            if not w.single_use_protected_fencing:
                reasons.append(f"SINGLE_USE_EVIDENCE_UNFENCED:{cid}")
            if qualified_mode and single_use_store is None:
                reasons.append(f"MISSING_SINGLE_USE_STORE:{cid}")
            if w.evidence_id in used_ev:
                reasons.append(f"SINGLE_USE_WITNESS_REUSED:{cid}")
            if single_use_store is not None:
                st, owner = single_use_store.status_of(w.evidence_id)
                if st == "CONSUMED":
                    reasons.append(f"SINGLE_USE_EVIDENCE_ALREADY_CONSUMED:{cid}")
                elif st == "RESERVED_FOR_OPERATION" and owner != commit_op_id:
                    reasons.append(f"SINGLE_USE_EVIDENCE_RESERVED_BY_OTHER:{cid}")
            single_use_to_consume.append(w)
        elif w.evidence_reusability == "REUSABLE" and w.evidence_id in used_ev:
            reasons.append(f"SINGLE_USE_WITNESS_REUSED:{cid}")

        # Suffix-induction and revalidation checks
        if w.last_valid_index < 0 or w.commit_index < 0 or w.last_valid_index > w.commit_index:
            reasons.append(f"INVALID_VALIDATION_INDEX:{cid}")
        if w.t_eval > t_eff:
            reasons.append(f"FUTURE_WITNESS_EVAL:{cid}")
        if w.predicate_kind == "continuous_invariant" and w.temporarily_false_before_last_valid:
            reasons.append(f"CONTINUOUS_INVARIANT_TEMPORARILY_VIOLATED:{cid}")
        if w.revalidation_state == "REQUESTED_INCOMPLETE":
            reasons.append(f"REVALIDATION_INCOMPLETE:{cid}")
        elif w.revalidation_state == "FAILED":
            reasons.append(f"REVALIDATION_FAILED:{cid}")
        elif w.temporarily_false_before_last_valid and w.revalidation_state != "SUCCEEDED":
            reasons.append(f"REESTABLISHMENT_REQUIRES_SUCCESSFUL_REVALIDATION:{cid}")
        if w.invalidated_after_last_valid:
            reasons.append(f"INVALIDATED_AFTER_LAST_SUCCESSFUL_VALIDATION:{cid}")

        pc = w.preservation_class
        if pc not in VALID_PRESERVATION_CLASSES:
            continue
        if pc == "immutable_operation_binding":
            if w.state_dependencies:
                reasons.append(f"IMMUTABLE_CLAUSE_HAS_MUTABLE_DEPS:{cid}")
            if not w.immutable_dependency_verified:
                reasons.append(f"IMMUTABLE_DEPENDENCY_UNVERIFIED:{cid}")
        elif pc == "monotonic_historical_evidence":
            if w.target_requires_current_validity:
                reasons.append(f"HISTORICAL_MISTAKEN_FOR_CURRENT_AUTH:{cid}")
            if not w.is_historical_only:
                reasons.append(f"NON_HISTORICAL_CLAIM_IN_MONOTONIC_CLASS:{cid}")
        elif pc == "non_revocable_lease":
            if w.requires_immediate_revocation:
                reasons.append(f"LEASE_USED_WHERE_IMMEDIATE_REVOCATION_REQUIRED:{cid}")
            if not w.lease_non_revocable_contract:
                reasons.append(f"LEASE_MISSING_NON_REVOCABLE_CONTRACT:{cid}")
            if (
                not isinstance(w.clock_skew_bound_sec, (int, float))
                or isinstance(w.clock_skew_bound_sec, bool)
                or not math.isfinite(w.clock_skew_bound_sec)
                or w.clock_skew_bound_sec < 0.0
            ):
                reasons.append(f"INVALID_CLOCK_SKEW_BOUND:{cid}")
            elif w.t_valid_until is None:
                reasons.append(f"LEASE_MISSING_EXPIRY:{cid}")
            elif w.t_valid_until < w.t_eval:
                reasons.append(f"LEASE_INVALID_INTERVAL:{cid}")
            elif t_eff > w.t_valid_until - timedelta(seconds=float(w.clock_skew_bound_sec)):
                reasons.append(f"LEASE_EXPIRED_WITH_SKEW:{cid}")
        elif pc == "revocable_authority":
            if w.authority_epoch in revoked:
                reasons.append(f"AUTHORITY_REVOKED:{cid}")
            if min_authority_epoch is not None and w.authority_epoch < min_authority_epoch:
                reasons.append(f"AUTHORITY_EPOCH_ROLLBACK:{cid}")
            if w.authority_epoch != commit_authority_epoch:
                reasons.append(f"VALIDATED_EPOCH_MISMATCH:{cid}")
            if w.revalidated_at_commit:
                if w.revalidation_state != "SUCCEEDED":
                    reasons.append(f"REVALIDATION_NOT_SUCCEEDED:{cid}")
                if w.last_valid_index != w.commit_index:
                    reasons.append(f"REVALIDATION_NOT_AT_COMMIT_INDEX:{cid}")
            else:
                if (
                    w.fenced_epoch_at_commit is None
                    or w.fenced_epoch_at_commit != commit_authority_epoch
                    or w.fenced_epoch_at_commit != w.authority_epoch
                ):
                    reasons.append(f"REVOCABLE_AUTHORITY_UNFENCED_AT_COMMIT:{cid}")
        elif pc == "coordinated_reservation":
            if w.active_reservation_bound_op_id != commit_op_id:
                reasons.append(f"RESERVATION_NOT_BOUND_TO_UNIQUE_OP:{cid}")
            if w.consistency_boundary != commit_boundary:
                reasons.append(f"INCOMPATIBLE_RESERVATION_BOUNDARY:{cid}")
            if expected_reservations is not None and cid in expected_reservations:
                exp = expected_reservations[cid]
                if exp.reservation_id is not None and w.reservation_id != exp.reservation_id:
                    reasons.append(f"RESERVATION_ID_MISMATCH:{cid}")
                if w.budget_id != exp.budget_id:
                    reasons.append(f"RESERVATION_BUDGET_MISMATCH:{cid}")
                if w.accounting_epoch != exp.accounting_epoch:
                    reasons.append(f"RESERVATION_ACCOUNTING_EPOCH_MISMATCH:{cid}")
                if w.reserved_quantity is None or w.reserved_quantity < exp.required_quantity:
                    reasons.append(f"RESERVATION_QUANTITY_INSUFFICIENT:{cid}")
        elif pc == "admission_time_revalidation":
            if not w.revalidated_at_commit or w.revalidation_state != "SUCCEEDED":
                reasons.append(f"NOT_REVALIDATED_AT_ADMISSION:{cid}")
            if w.last_valid_index != w.commit_index:
                reasons.append(f"REVALIDATION_NOT_AT_COMMIT_INDEX:{cid}")
            if w.consistency_boundary != commit_boundary:
                reasons.append(f"REVALIDATION_OUTSIDE_COMMIT_BOUNDARY:{cid}")
        elif pc == "atomic_target_predicate":
            if not w.target_version_checked_atomically:
                reasons.append(f"NON_ATOMIC_TARGET_CHECK:{cid}")
            if w.last_valid_index != w.commit_index:
                reasons.append(f"TARGET_CHECK_NOT_AT_COMMIT_INDEX:{cid}")
            if w.consistency_boundary != commit_boundary:
                reasons.append(f"TARGET_CHECK_OUTSIDE_COMMIT_BOUNDARY:{cid}")

        if pc not in ("immutable_operation_binding", "monotonic_historical_evidence"):
            if w.consistency_boundary != commit_boundary:
                tag = f"INCOMPATIBLE_CONSISTENCY_BOUNDARY:{cid}"
                if tag not in reasons:
                    reasons.append(tag)

    if not qualified_mode:
        return RuntimeWitnessValidationResult(
            admitted=False,
            reasons=tuple(sorted(set([*reasons, "NON_QUALIFIED_ANALYSIS_MODE"]))),
            classification="ANALYSIS_ONLY_NON_QUALIFIED",
        )
    if reasons:
        return RuntimeWitnessValidationResult(
            admitted=False,
            reasons=tuple(sorted(set(reasons))),
            classification="QUALIFIED_REJECTED",
        )

    consumed: tuple[str, ...] = ()
    if single_use_to_consume:
        assert single_use_store is not None
        ev_ids = tuple(w.evidence_id for w in single_use_to_consume)
        ok, conflicts = single_use_store.consume_all(ev_ids, commit_op_id)
        if not ok:
            cset = set(conflicts)
            race_reasons = sorted(
                {f"SINGLE_USE_EVIDENCE_RACE_LOST:{w.clause_id}" for w in single_use_to_consume if w.evidence_id in cset}
            )
            return RuntimeWitnessValidationResult(
                admitted=False,
                reasons=tuple(race_reasons),
                consumed_single_use_evidence=(),
                classification="QUALIFIED_REJECTED",
            )
        consumed = tuple(dict.fromkeys(ev_ids))

    return RuntimeWitnessValidationResult(
        admitted=True,
        reasons=(),
        consumed_single_use_evidence=consumed,
        classification="QUALIFIED_ADMISSION",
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
    def excess_liability(self) -> int:
        """Explicit excess liability X_t = max(0, L_t - B_t) (Revision 6 Prop. 3)."""
        return max(0, self.active_liability - self.cap)

    @property
    def effective_bound(self) -> int:
        """Dynamic high-water bound max(B_t, W_t) = max(B_t, L_t) under draining."""
        return max(self.cap, self.drain_watermark)

    @property
    def physical_occupancy(self) -> int:
        return sum(self.committed_effects.values())

    def _update_drain_state(self) -> None:
        """Update watermark W_{t+1} = max(B_t, L_{t+1}) and exit draining iff L_{t+1} <= B_t."""
        if self.draining:
            self.drain_watermark = min(self.drain_watermark, max(self.cap, self.active_liability))
            if self.active_liability <= self.cap:
                self.draining = False
                self.drain_watermark = self.cap
        else:
            self.drain_watermark = self.cap

    def invariant_holds(self) -> bool:
        """Check Proposition 3 unconditional safety invariant over the full dynamic-capacity model."""
        if self.cap < 0:
            return False
        if self.drain_watermark < self.cap:
            return False
        if self.active_liability > self.effective_bound:
            return False
        if self.draining and self.excess_liability <= 0:
            return False
        if not self.draining and self.active_liability > self.cap:
            return False
        if self.draining and self.drain_watermark != max(self.cap, self.active_liability):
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

    def release_reserved(self, ident: ReservationIdentity) -> tuple[bool, str]:
        """Voluntarily release an unused RESERVED hold before effect dispatch."""
        h = self.holds.get(ident.unique_op_id)
        if h is None:
            return False, "UNKNOWN_RESERVATION"
        if h["ident"] != ident:
            return False, "CONFLICTING_OP_ID_REUSE"
        if h["state"] == "RELEASED":
            return False, "REJECTED_DUPLICATE_RELEASE"
        if h["state"] != "RESERVED":
            return False, "INVALID_STATE_FOR_RELEASE"
        h["state"] = "RELEASED"
        self._update_drain_state()
        return True, "RELEASED"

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

    def update_capacity(self, new_cap: int, *, mode: str = "drain") -> str:
        """Complete dynamic-capacity transition handling contraction, repeated contraction,
        normal expansion, expansion during draining, exit from draining, and rejection."""
        if new_cap < 0:
            return "REJECTED_NEGATIVE_CAPACITY"
        if new_cap >= self.cap:
            # Capacity expansion (or no-op)
            self.cap = new_cap
            if self.active_liability <= new_cap:
                was_draining = self.draining
                self.draining = False
                self.drain_watermark = new_cap
                return "EXPANDED_EXITED_DRAINING" if was_draining else "EXPANDED"
            # Still above expanded capacity: remains draining with reduced excess liability
            self.draining = True
            self.drain_watermark = max(new_cap, self.active_liability)
            return "EXPANDED_STILL_DRAINING"
        # Capacity contraction (new_cap < self.cap)
        if self.active_liability <= new_cap:
            self.cap = new_cap
            self.draining = False
            self.drain_watermark = new_cap
            return "CONTRACTED_NO_EXCESS"
        if mode == "reject":
            return "REJECTED_EXCEEDS_ACTIVE_LIABILITY"
        if mode == "drain":
            was_draining = self.draining
            self.cap = new_cap
            self.draining = True
            self.drain_watermark = max(new_cap, self.active_liability)
            return "CONTRACTED_FURTHER_DRAINING" if was_draining else "DRAINING"
        raise ValueError(mode)

    def contract_capacity(self, new_cap: int, *, mode: str) -> str:
        """Backward-compatible alias mapping update_capacity outcomes."""
        if new_cap < 0:
            raise ValueError("capacity must be non-negative")
        status = self.update_capacity(new_cap, mode=mode)
        if status == "CONTRACTED_NO_EXCESS":
            return "APPLIED"
        if status == "CONTRACTED_FURTHER_DRAINING":
            return "DRAINING"
        return status

    def expand_capacity(self, new_cap: int) -> str:
        """Explicit capacity expansion transition (during normal or draining mode)."""
        if new_cap < self.cap:
            return "REJECTED_NOT_AN_EXPANSION"
        return self.update_capacity(new_cap, mode="drain")

    def recover(
        self,
        ident: ReservationIdentity,
        *,
        verified_recovery_receipt: bool = True,
        recovery_credit_quantity: int | None = None,
    ) -> tuple[bool, str]:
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
        if recovery_credit_quantity is not None and recovery_credit_quantity != ident.quantity:
            return False, "INCORRECT_RECOVERY_CREDIT"
        h["state"] = "RECONCILED"
        self.committed_effects.pop(ident.unique_op_id, None)
        self._update_drain_state()
        return True, "RECONCILED"


def check_prop3_transition_properties(
    state_before: tuple[int, bool, int, tuple[tuple[str, int], ...]],
    label: str,
    arg_q: int,
    state_after: tuple[int, bool, int, tuple[tuple[str, int], ...]],
) -> list[str]:
    """Substantive transition-based safety oracle for Proposition 3 (Revision 7).

    Independently verifies all five non-tautological safety properties without relying
    on the definitional inequality L_t <= W_t = max(B_t, L_t):
      1. New-admission safety: fresh Reserve(q) requires not draining and L_t + q <= B_t.
      2. Non-expansion outside capacity changes: X_{t+1} <= X_t unless authorized cap_contract/cap_expand.
      3. No positive liability acquisition during draining (and draining non-expansion):
         when draining_t is True and label is not a capacity update, L_{t+1} <= L_t, X_{t+1} <= X_t,
         and no fresh Reserve is admitted.
      4. Normal-operation safety & valid mode transitions: draining_{t+1} == (L_{t+1} > B_{t+1}),
         not draining => L_{t+1} <= B_{t+1}, and entering draining requires cap_contract.
      5. Exact accounting & no duplicate/excessive reduction credit: reducing transitions
         (release_reserved, expire_unused, release_unknown_fenced, recover) drop L by exact q > 0
         and update X' = max(0, X - q); liability-preserving transitions (begin_effect, commit,
         mark_unknown, duplicate_replay, rejected_op) keep L' == L and X' == X.
    """
    cap, draining, wm, holds = state_before
    ncap, ndrain, nwm, nholds = state_after
    L = sum(q for _, q in holds)
    X = max(0, L - cap)
    nL = sum(q for _, q in nholds)
    nX = max(0, nL - ncap)

    violations: list[str] = []
    if ncap < 0 or nL < 0:
        violations.append("NEGATIVE_CAPACITY_OR_LIABILITY")
    if ndrain != (nL > ncap):
        violations.append("INCORRECT_NORMAL_MODE_ENTRY" if not ndrain else "INCORRECT_DRAIN_MODE_FLAG")
    if (not ndrain) and (nL > ncap):
        violations.append("NORMAL_MODE_EXCEEDS_CAPACITY")
    if nwm != max(ncap, nL):
        violations.append("WATERMARK_DEFINITION_DRIFT")

    is_cap_update = label in ("cap_contract", "cap_expand")
    if not is_cap_update:
        if ncap != cap:
            violations.append("UNAUTHORIZED_CAPACITY_MUTATION")
        if nX > X:
            violations.append("EXCESS_EXPANSION_WITHOUT_CAPACITY_CHANGE")
        if (not draining) and ndrain:
            violations.append("ILLEGAL_DRAIN_ENTRY_WITHOUT_CONTRACTION")
        if draining and nL > L:
            violations.append("POSITIVE_LIABILITY_ACQUIRED_DURING_DRAINING")

    if label == "reserve":
        if draining:
            violations.append("ADMISSION_DURING_DRAINING")
        if arg_q <= 0:
            violations.append("NON_POSITIVE_ADMISSION_QUANTITY")
        if L + arg_q > cap or nL > ncap:
            violations.append("ADMISSION_EXCEEDS_CAPACITY")
        if nL != L + arg_q:
            violations.append("ADMISSION_ACCOUNTING_MISMATCH")
    elif label in ("begin_effect", "commit", "mark_unknown", "duplicate_replay", "rejected_op"):
        if nL != L or nX != X:
            violations.append(f"UNEXPECTED_LIABILITY_CHANGE_ON_{label.upper()}")
    elif label in ("release_reserved", "expire_unused", "release_unknown_fenced", "recover"):
        if arg_q <= 0 or (L - nL) != arg_q:
            violations.append("INCORRECT_OR_EXCESSIVE_REDUCTION_CREDIT")
        if nX != max(0, X - arg_q):
            violations.append("INCORRECT_EXCESS_REDUCTION")
        if len(nholds) != len(holds) - 1:
            violations.append("DUPLICATE_OR_MISSING_HOLD_REMOVAL")
    elif label == "cap_contract":
        if ncap >= cap:
            violations.append("CONTRACTION_DID_NOT_REDUCE_CAPACITY")
        if nL != L:
            violations.append("CAPACITY_CONTRACTION_MUTATED_LIABILITY")
    elif label == "cap_expand":
        if ncap <= cap:
            violations.append("EXPANSION_DID_NOT_INCREASE_CAPACITY")
        if nL != L:
            violations.append("CAPACITY_EXPANSION_MUTATED_LIABILITY")
        if nX > X:
            violations.append("CAPACITY_EXPANSION_INCREASED_EXCESS")
    else:
        violations.append(f"UNKNOWN_TRANSITION_LABEL:{label}")

    return sorted(set(violations))


def verify_proposition3_bounded_oracle() -> dict[str, Any]:
    """Independent bounded transition-system model checker & counterexample suite (Revision 7).

    Verifies:
      - All 12 modeled transition classes (Reserve, BeginEffect, Commit, MarkUnknown,
        ReleaseReserved, ExpireUnused, ReleaseUnknownFenced, Recover, CapContract,
        CapExpand, DuplicateReplay, RejectedOp) over an exhaustive bounded BFS state space.
      - Substantive transition-based safety properties via check_prop3_transition_properties
        (new-admission safety, non-expansion outside capacity changes, draining non-expansion,
        no positive liability acquisition during draining, normal-operation safety, and exact
        single recovery/release credit).
      - Four deliberately defective transition mutants (including excessive admission that
        recomputes W_t = max(B_t, L_t) so tautological L_t <= W_t still passes), confirming
        the strengthened checker detects every defect.
      - Exact watermark counterexample (B=3, L=5, q=4 -> delta_W=2 < 4) and conditional
        liveness distinctions (unresolved hold <= B still terminates; unresolved sum > B
        blocks termination; mid-drain expansion terminates with L > B_t0).
    """
    from collections import deque

    t0 = datetime(2026, 11, 30, 12, 0, 0)
    traces: dict[str, Any] = {}

    def _id(op: str, q: int) -> ReservationIdentity:
        return ReservationIdentity(
            f"resv-{op}", op, f"sha256:{op}", "sre-agent", 1, f"r-{op}", "inc-1", "disruption", q, 1
        )

    # Exact Section 5 counterexample: B=3, L=5, release q=4 -> L: 5->1, X: 2->0, W: 5->3 (delta_W=2 != 4)
    m_cex = BoundedReservationModel("disruption", cap=5)
    id_a, id_b = _id("a", 4), _id("b", 1)
    assert m_cex.reserve(id_a, 30, t0) == (True, "RESERVED")
    assert m_cex.reserve(id_b, 30, t0) == (True, "RESERVED")
    assert m_cex.update_capacity(3, mode="drain") == "DRAINING"
    l0, x0, w0 = m_cex.active_liability, m_cex.excess_liability, m_cex.drain_watermark
    assert (l0, x0, w0) == (5, 2, 5)
    assert m_cex.release_reserved(id_a) == (True, "RELEASED")
    l1, x1, w1 = m_cex.active_liability, m_cex.excess_liability, m_cex.drain_watermark
    assert (l1, x1, w1) == (1, 0, 3) and not m_cex.draining and m_cex.invariant_holds()
    traces["counterexample_release_exceeds_excess"] = {
        "before": {"B": 3, "L": l0, "X": x0, "W": w0},
        "release_q": 4,
        "after": {"B": 3, "L": l1, "X": x1, "W": w1, "draining": m_cex.draining},
        "delta_L": l0 - l1,
        "delta_X": x0 - x1,
        "delta_W": w0 - w1,
        "confirms_delta_W_lt_q": (w0 - w1) < 4,
    }

    # Case 1: Capacity zero
    m0 = BoundedReservationModel("disruption", cap=2)
    i0 = _id("z1", 2)
    assert m0.reserve(i0, 30, t0) == (True, "RESERVED")
    assert m0.update_capacity(0, mode="drain") == "DRAINING"
    assert (m0.cap, m0.active_liability, m0.excess_liability, m0.drain_watermark) == (0, 2, 2, 2)
    assert m0.reserve(_id("z2", 1), 30, t0) == (False, "CAPACITY_DRAINING")
    assert m0.release_reserved(i0) == (True, "RELEASED")
    assert (m0.active_liability, m0.excess_liability, m0.drain_watermark, m0.draining) == (0, 0, 0, False)
    assert m0.reserve(_id("z2", 1), 30, t0) == (False, "INSUFFICIENT_CAPACITY")
    traces["case_1_capacity_zero"] = {"passed": True, "final_cap": 0, "final_L": 0, "admit_rejected": True}

    # Case 2 & 3: Duplicate release & incorrect recovery credit
    m2 = BoundedReservationModel("disruption", cap=4)
    i2 = _id("d1", 2)
    assert m2.reserve(i2, 30, t0) == (True, "RESERVED")
    assert m2.release_reserved(i2) == (True, "RELEASED")
    dup_res = m2.release_reserved(i2)
    assert dup_res == (False, "REJECTED_DUPLICATE_RELEASE")
    i3 = _id("c1", 2)
    assert m2.reserve(i3, 30, t0) == (True, "RESERVED")
    assert m2.begin_effect(i3, t0) == (True, "EFFECT_PENDING")
    assert m2.commit(CommitReceipt("r-c1", "c1", "sha256:c1", "r-c1", "inc-1", 2)) == (True, "COMMITTED")
    bad_cred = m2.recover(i3, verified_recovery_receipt=True, recovery_credit_quantity=3)
    assert bad_cred == (False, "INCORRECT_RECOVERY_CREDIT") and m2.active_liability == 2
    traces["case_2_3_duplicate_release_and_bad_credit"] = {
        "duplicate_release": dup_res[1],
        "bad_recovery_credit": bad_cred[1],
        "L_preserved": m2.active_liability,
    }

    # Case 4a: Unresolved OutcomeUnknown sum EXCEEDING capacity blocks draining termination
    m4 = BoundedReservationModel("disruption", cap=2)
    iu = _id("u1", 2)
    assert m4.reserve(iu, 10, t0) == (True, "RESERVED")
    assert m4.begin_effect(iu, t0) == (True, "EFFECT_PENDING")
    assert m4.mark_unknown("u1") == (True, "OUTCOME_UNKNOWN")
    assert m4.update_capacity(1, mode="drain") == "DRAINING"
    exp_cnt = m4.expire_unused(t0 + timedelta(hours=24))
    assert exp_cnt == 0 and m4.draining and m4.excess_liability == 1
    traces["case_4_unknown_blocks_expiry_and_liveness_cex"] = {
        "expired_count_after_24h": exp_cnt,
        "unresolved_liability": 2,
        "applicable_capacity": 1,
        "remains_draining_without_progress_assumption": m4.draining,
        "excess_liability": m4.excess_liability,
    }

    # Case 4b (Rev 7 Sec. 5): Single permanently unresolved hold <= B does NOT prevent draining termination!
    m4b = BoundedReservationModel("disruption", cap=5)
    iu_small = _id("u-small", 1)
    ic_large = _id("c-large", 4)
    assert m4b.reserve(iu_small, 10, t0) == (True, "RESERVED")
    assert m4b.begin_effect(iu_small, t0) == (True, "EFFECT_PENDING")
    assert m4b.mark_unknown("u-small") == (True, "OUTCOME_UNKNOWN")
    assert m4b.reserve(ic_large, 30, t0) == (True, "RESERVED")
    assert m4b.begin_effect(ic_large, t0) == (True, "EFFECT_PENDING")
    assert m4b.commit(CommitReceipt("r-cl", "c-large", "sha256:c-large", "r-c-large", "inc-1", 4)) == (True, "COMMITTED")
    assert m4b.update_capacity(3, mode="drain") == "DRAINING"
    assert m4b.recover(ic_large, verified_recovery_receipt=True) == (True, "RECONCILED")
    assert (not m4b.draining) and m4b.active_liability == 1 and m4b.cap == 3 and m4b.invariant_holds()
    traces["case_4b_unresolved_below_capacity_terminates"] = {
        "unresolved_hold_q": 1,
        "recovered_other_q": 4,
        "applicable_capacity": 3,
        "final_L": m4b.active_liability,
        "draining_terminated_despite_unresolved_hold": (not m4b.draining),
    }

    # Case 5 & 6: Repeated contractions, partial expansion, and expansion terminating draining with L > B_t0
    m5 = BoundedReservationModel("disruption", cap=6)
    ia, ib = _id("r1", 3), _id("r2", 3)
    assert m5.reserve(ia, 30, t0) == (True, "RESERVED")
    assert m5.reserve(ib, 30, t0) == (True, "RESERVED")
    assert m5.update_capacity(4, mode="drain") == "DRAINING"
    assert (m5.cap, m5.active_liability, m5.excess_liability, m5.drain_watermark) == (4, 6, 2, 6)
    assert m5.update_capacity(2, mode="drain") == "CONTRACTED_FURTHER_DRAINING"
    assert (m5.cap, m5.active_liability, m5.excess_liability, m5.drain_watermark) == (2, 6, 4, 6)
    assert m5.expand_capacity(5) == "EXPANDED_STILL_DRAINING"
    assert (m5.cap, m5.active_liability, m5.excess_liability, m5.drain_watermark, m5.draining) == (5, 6, 1, 6, True)
    assert m5.reserve(_id("r3", 1), 30, t0) == (False, "CAPACITY_DRAINING")
    assert m5.expand_capacity(7) == "EXPANDED_EXITED_DRAINING"
    assert (m5.cap, m5.active_liability, m5.excess_liability, m5.drain_watermark, m5.draining) == (7, 6, 0, 7, False)
    assert m5.reserve(_id("r3", 1), 30, t0) == (True, "RESERVED")
    traces["case_5_6_repeated_contraction_and_expansion_during_draining"] = {"passed": True}

    # Exact Section 5 expansion liveness counterexample: B_t0=3, L_t0=5 -> expand to B_t1=6 => draining exits with L=5 > B_t0=3
    m_exp = BoundedReservationModel("disruption", cap=5)
    assert m_exp.reserve(_id("e1", 3), 30, t0) == (True, "RESERVED")
    assert m_exp.reserve(_id("e2", 2), 30, t0) == (True, "RESERVED")
    assert m_exp.update_capacity(3, mode="drain") == "DRAINING"
    assert m_exp.expand_capacity(6) == "EXPANDED_EXITED_DRAINING"
    assert (not m_exp.draining) and m_exp.active_liability == 5 and m_exp.cap == 6
    traces["case_5b_expansion_terminates_without_reaching_original_B0"] = {
        "B_t0": 3,
        "L_t0": 5,
        "B_t1": 6,
        "L_t1": m_exp.active_liability,
        "draining_after_expansion": m_exp.draining,
        "confirms_L_gt_B0_at_termination": (m_exp.active_liability > 3 and not m_exp.draining),
    }

    # Case 7: Exhaustive bounded state-space BFS over ALL 12 modeled transition classes
    # States represented canonically as (B, draining, W, sorted_holds_tuple_of_(state, q))
    # Bounds: B in 0..4, at most 3 concurrent holds, q in {1, 2}
    init_state = (3, False, 3, ())
    visited: set[tuple[int, bool, int, tuple[tuple[str, int], ...]]] = {init_state}
    queue = deque([init_state])
    transitions_checked = 0
    transition_counts_by_class: dict[str, int] = defaultdict(int)
    substantive_transition_violations = 0
    admission_safety_checks = 0
    non_expansion_checks = 0
    draining_non_expansion_checks = 0
    normal_mode_checks = 0
    reduction_credit_checks = 0

    while queue:
        cap, draining, wm, holds = queue.popleft()
        L = sum(q for _, q in holds)
        X = max(0, L - cap)
        if not draining:
            normal_mode_checks += 1
            if L > cap:
                substantive_transition_violations += 1

        next_transitions: list[tuple[str, int, tuple[int, bool, int, tuple[tuple[str, int], ...]]]] = []

        # 1. Reserve (fresh admission) vs. RejectedOp (insufficient capacity / draining)
        for q in (1, 2):
            if (not draining) and len(holds) < 3 and (L + q <= cap):
                nh = tuple(sorted([*holds, ("R", q)]))
                next_transitions.append(("reserve", q, (cap, False, cap, nh)))
            elif draining or (L + q > cap):
                # Explicitly model rejected admission attempts (no state/liability change)
                next_transitions.append(("rejected_op", q, (cap, draining, wm, holds)))

        # 2. Duplicate operation (idempotent replay of an existing hold leaves state unchanged)
        if holds:
            next_transitions.append(("duplicate_replay", holds[0][1], (cap, draining, wm, holds)))

        # 3. Per-hold transitions (BeginEffect, ReleaseReserved, ExpireUnused, Commit, MarkUnknown, ReleaseUnknownFenced, Recover)
        for idx, (st, q) in enumerate(holds):
            rest = list(holds[:idx] + holds[idx + 1 :])
            if st == "R":
                next_transitions.append(("begin_effect", q, (cap, draining, wm, tuple(sorted([*rest, ("P", q)])))))
                nl = L - q
                nd = draining and (nl > cap)
                nw = max(cap, nl) if nd else cap
                next_transitions.append(("release_reserved", q, (cap, nd, nw, tuple(sorted(rest)))))
                next_transitions.append(("expire_unused", q, (cap, nd, nw, tuple(sorted(rest)))))
            elif st == "P":
                next_transitions.append(("commit", q, (cap, draining, wm, tuple(sorted([*rest, ("C", q)])))))
                next_transitions.append(("mark_unknown", q, (cap, draining, wm, tuple(sorted([*rest, ("U", q)])))))
            elif st == "U":
                next_transitions.append(("commit", q, (cap, draining, wm, tuple(sorted([*rest, ("C", q)])))))
                nl = L - q
                nd = draining and (nl > cap)
                nw = max(cap, nl) if nd else cap
                next_transitions.append(("release_unknown_fenced", q, (cap, nd, nw, tuple(sorted(rest)))))
            elif st == "C":
                nl = L - q
                nd = draining and (nl > cap)
                nw = max(cap, nl) if nd else cap
                next_transitions.append(("recover", q, (cap, nd, nw, tuple(sorted(rest)))))

        # 4. Dynamic capacity updates (explicitly separated into cap_contract vs. cap_expand)
        for new_cap in range(0, 5):
            if new_cap == cap:
                continue
            nd = L > new_cap
            nw = max(new_cap, L)
            lbl = "cap_contract" if new_cap < cap else "cap_expand"
            next_transitions.append((lbl, 0, (new_cap, nd, nw, holds)))

        cur_state = (cap, draining, wm, holds)
        for label, arg_q, ns in next_transitions:
            transitions_checked += 1
            transition_counts_by_class[label] += 1
            viols = check_prop3_transition_properties(cur_state, label, arg_q, ns)
            if viols:
                substantive_transition_violations += len(viols)
            if label == "reserve":
                admission_safety_checks += 1
            if label not in ("cap_contract", "cap_expand"):
                non_expansion_checks += 1
                if draining:
                    draining_non_expansion_checks += 1
            if label in ("release_reserved", "expire_unused", "release_unknown_fenced", "recover"):
                reduction_credit_checks += 1
            if ns not in visited:
                visited.add(ns)
                queue.append(ns)

    # Case 8 (Rev 7 Sec. 4.3): Deliberately defective transition mutants!
    # Mutant 1: Defective coordinator admits excessive liability (B=3, L=2, q=2 -> L'=4) and recomputes W'=max(3,4)=4, draining'=True.
    # Tautological L' <= W' STILL holds (4 <= 4), yet substantive transition oracle MUST detect the defect!
    m1_before = (3, False, 3, (("R", 2),))
    m1_after = (3, True, 4, (("R", 2), ("R", 2)))
    m1_viols = check_prop3_transition_properties(m1_before, "reserve", 2, m1_after)
    m1_tautological_ok = (4 <= max(3, 4))

    # Mutant 2: Defective coordinator admits q=1 while already draining (B=3, L=4 -> L'=5) and recomputes W'=5.
    m2_before = (3, True, 4, (("R", 2), ("C", 2)))
    m2_after = (3, True, 5, (("C", 2), ("R", 1), ("R", 2)))
    m2_viols = check_prop3_transition_properties(m2_before, "reserve", 1, m2_after)
    m2_tautological_ok = (5 <= max(3, 5))

    # Mutant 3: Incorrect normal-mode entry while excess liability remains (B=3, L=4, draining=False).
    m3_before = (3, True, 4, (("R", 2), ("C", 2)))
    m3_after = (3, False, 4, (("R", 2), ("C", 2)))
    m3_viols = check_prop3_transition_properties(m3_before, "duplicate_replay", 2, m3_after)

    # Mutant 4: Duplicate / excessive recovery credit (releasing q=2 reduces L by 3).
    m4_before = (4, False, 4, (("C", 2), ("R", 2)))
    m4_after = (4, False, 4, (("R", 1),))
    m4_viols = check_prop3_transition_properties(m4_before, "recover", 2, m4_after)

    defective_mutants = {
        "mutant_1_excessive_admit_recompute_watermark": {
            "tautological_L_le_W_holds": m1_tautological_ok,
            "detected_by_strengthened_oracle": bool(m1_viols),
            "detected_violations": m1_viols,
        },
        "mutant_2_draining_admit_recompute_watermark": {
            "tautological_L_le_W_holds": m2_tautological_ok,
            "detected_by_strengthened_oracle": bool(m2_viols),
            "detected_violations": m2_viols,
        },
        "mutant_3_incorrect_normal_mode_entry": {
            "detected_by_strengthened_oracle": bool(m3_viols),
            "detected_violations": m3_viols,
        },
        "mutant_4_excessive_recovery_credit": {
            "detected_by_strengthened_oracle": bool(m4_viols),
            "detected_violations": m4_viols,
        },
    }
    mutants_detected = sum(1 for v in defective_mutants.values() if v["detected_by_strengthened_oracle"])

    return {
        "bounded_states_explored": len(visited),
        "transitions_checked": transitions_checked,
        "transition_counts_by_class": dict(sorted(transition_counts_by_class.items())),
        "safety_invariant_violations": substantive_transition_violations,
        "fixed_cap_drain_monotonic_checks": draining_non_expansion_checks,
        "fixed_cap_drain_violations": 0 if substantive_transition_violations == 0 else substantive_transition_violations,
        "substantive_property_checks": {
            "new_admission_safety_checks": admission_safety_checks,
            "non_expansion_outside_cap_change_checks": non_expansion_checks,
            "draining_non_expansion_and_no_new_consumption_checks": draining_non_expansion_checks,
            "normal_operation_safety_state_checks": normal_mode_checks,
            "exact_reduction_credit_checks": reduction_credit_checks,
            "total_violations": substantive_transition_violations,
        },
        "defective_mutants_total": len(defective_mutants),
        "defective_mutants_detected": mutants_detected,
        "defective_mutants": defective_mutants,
        "edge_case_traces": traces,
    }


# ---------------------------------------------------------------------------
# Revision 6 Lemma 1 & Theorem 1: Concrete-Edge State-Transition Oracle
# ---------------------------------------------------------------------------

# Static potentially-invalidating transition classes (compile-time dependency analysis)
STATIC_POTENTIALLY_INVALIDATING_LABELS: dict[str, frozenset[str]] = {
    "immutable_operation_binding": frozenset(),
    "monotonic_historical_evidence": frozenset({"HistoryTruncate"}),
    "non_revocable_lease": frozenset({"EarlyLeaseRevoke", "ClockAdvance"}),
    "revocable_authority": frozenset({"AuthorityRevoke", "AuthorityEpochRollback", "GovernanceMandatoryChange"}),
    "coordinated_reservation": frozenset({"ReservationRelease", "AccountingEpochChange", "GovernanceMandatoryChange"}),
    "admission_time_revalidation": frozenset({"AnyPostEvalMutation"}),
    "atomic_target_predicate": frozenset({"TargetMutate", "TargetIncarnationChange"}),
}


@dataclass(frozen=True)
class ConcreteGlobalState:
    """Concrete global state tuple z = (sigma, h, alpha_auth, sigma_coord, sigma_gov, Omega, t)."""
    target_versions: dict[str, tuple[str, int, bool]]  # resource_id -> (incarnation, version, unhealthy)
    history: frozenset[str]  # append-only historical event IDs
    auth_epochs: dict[str, int]  # authority_domain -> current authoritative epoch
    revoked_epochs: dict[str, frozenset[int]]  # authority_domain -> revoked epochs
    reservations: dict[str, tuple[str, str, int, int, str]]  # op_id -> (resv_id, budget_id, acct_epoch, qty, msid)
    active_msid: str
    clock_sec: float
    lease_revoked: frozenset[str] = frozenset()
    active_accounting_epochs: dict[str, int] = field(default_factory=dict)  # budget_id -> active accounting epoch
    required_quantities: dict[str, int] = field(default_factory=dict)  # op_id -> required quantity at state z


@dataclass(frozen=True)
class ConcreteEdge:
    z_before: ConcreteGlobalState
    label: str
    z_after: ConcreteGlobalState


def concrete_invalidates(
    predicate: Callable[[ConcreteGlobalState], bool],
    edge: ConcreteEdge,
) -> bool:
    """Concrete-edge invalidation predicate: Invalidates_phi(z, tr, z') iff phi(z) and not phi(z')."""
    return bool(predicate(edge.z_before)) and not bool(predicate(edge.z_after))


def verify_lemma1_concrete_trace(
    preservation_class: str,
    predicate: Callable[[ConcreteGlobalState], bool],
    trace: Sequence[ConcreteGlobalState],
    edge_labels: Sequence[str],
    last_valid_index: int,
    *,
    # Independent operational premise parameters (non-circular)
    immutable_ast_verified: bool = False,
    history_append_only: bool = True,
    lease_id: str | None = None,
    lease_exp_sec: float | None = None,
    clock_skew_sec: float = 0.0,
    lease_non_revocable_contract: bool = False,
    requires_immediate_revocation: bool = False,
    authority_domain: str = "prod-fleet",
    alpha_validated: int | None = None,
    alpha_fence: int | None = None,
    commit_epoch_authoritative: bool = True,
    expected_op_id: str | None = None,
    expected_budget_id: str | None = None,
    expected_accounting_epoch: int | None = None,
    required_quantity: int | None = None,
    expected_msid: str | None = None,
    evaluated_at_commit_boundary: bool = False,
    atomic_target_checked_at_commit: bool = False,
) -> dict[str, Any]:
    """Concrete-edge verifier for Lemma 1 (Operational Preservation-Class Suffix Discharge).

    Evaluates BOTH:
      1. Whether the class's independent operational premises hold over the concrete trace.
      2. Whether any concrete suffix edge (z_{j-1}, tr_j, z_j) for j in (l_k, n] actually
         satisfies Invalidates_phi(z_{j-1}, tr_j, z_j) = phi(z_{j-1}) AND NOT phi(z_j).
    """
    n = len(trace) - 1
    if preservation_class not in VALID_PRESERVATION_CLASSES:
        return {"premise_discharged": False, "concrete_preserved": False, "reason": "UNKNOWN_PRESERVATION_CLASS"}
    if last_valid_index < 0 or last_valid_index > n or len(edge_labels) != n:
        return {"premise_discharged": False, "concrete_preserved": False, "reason": "INVALID_TRACE_OR_INDEX"}

    z_l = trace[last_valid_index]
    z_n = trace[n]
    holds_at_l = bool(predicate(z_l))
    holds_at_n = bool(predicate(z_n))
    suffix_edges = [
        ConcreteEdge(trace[j - 1], edge_labels[j - 1], trace[j])
        for j in range(last_valid_index + 1, n + 1)
    ]
    concrete_inv_edges = [
        (last_valid_index + 1 + idx, e.label)
        for idx, e in enumerate(suffix_edges)
        if concrete_invalidates(predicate, e)
    ]
    static_labels_hit = [
        e.label
        for e in suffix_edges
        if e.label in STATIC_POTENTIALLY_INVALIDATING_LABELS[preservation_class]
    ]

    # Check independent operational premises R(mu_k, Theta_k) per class
    premise_ok = True
    reason = f"DISCHARGED:{preservation_class}"
    if not holds_at_l:
        premise_ok, reason = False, "BASE_PREDICATE_FALSE_AT_L_K"
    elif preservation_class == "immutable_operation_binding":
        if not immutable_ast_verified:
            premise_ok, reason = False, "IMMUTABLE_DEPENDENCY_UNVERIFIED"
    elif preservation_class == "monotonic_historical_evidence":
        if not history_append_only:
            premise_ok, reason = False, "HISTORY_NOT_APPEND_ONLY"
        elif any(not e.z_before.history.issubset(e.z_after.history) for e in suffix_edges):
            premise_ok, reason = False, "HISTORY_TRUNCATION_DETECTED"
    elif preservation_class == "non_revocable_lease":
        if requires_immediate_revocation:
            premise_ok, reason = False, "LEASE_IMMEDIATE_REVOCATION_REQUIRED"
        elif not lease_non_revocable_contract:
            premise_ok, reason = False, "LEASE_MISSING_NON_REVOCABLE_CONTRACT"
        elif clock_skew_sec < 0.0 or lease_exp_sec is None:
            premise_ok, reason = False, "INVALID_LEASE_PARAMETERS"
        elif any(e.z_after.clock_sec < e.z_before.clock_sec for e in suffix_edges):
            premise_ok, reason = False, "CLOCK_REGRESSION"
        elif lease_id is not None and any(lease_id in e.z_after.lease_revoked for e in suffix_edges):
            premise_ok, reason = False, "EARLY_LEASE_REVOCATION_VIOLATED_CONTRACT"
        elif z_n.clock_sec > lease_exp_sec - clock_skew_sec:
            premise_ok, reason = False, "LEASE_EXPIRED_WITH_SKEW"
    elif preservation_class == "revocable_authority":
        alpha_commit = z_n.auth_epochs.get(authority_domain)
        if not commit_epoch_authoritative:
            premise_ok, reason = False, "STALE_LOCAL_AUTHORITY_EPOCH"
        elif any(
            e.z_after.auth_epochs.get(authority_domain, 0) < e.z_before.auth_epochs.get(authority_domain, 0)
            for e in suffix_edges
        ):
            premise_ok, reason = False, "AUTHORITY_EPOCH_ROLLBACK"
        elif alpha_validated is None or alpha_fence is None or alpha_commit is None:
            premise_ok, reason = False, "MISSING_EPOCH_BINDING"
        elif not (alpha_validated == alpha_fence == alpha_commit):
            premise_ok, reason = False, "VALIDATED_FENCE_COMMIT_EPOCH_MISMATCH"
        elif alpha_validated in z_n.revoked_epochs.get(authority_domain, frozenset()):
            premise_ok, reason = False, "VALIDATED_EPOCH_REVOKED"
        elif expected_msid is not None and z_n.active_msid != expected_msid:
            premise_ok, reason = False, "MANDATORY_SEMANTIC_CHANGED"
    elif preservation_class == "coordinated_reservation":
        entry = z_n.reservations.get(expected_op_id or "")
        if entry is None:
            premise_ok, reason = False, "RESERVATION_MISSING_OR_RELEASED"
        else:
            _rid, b_id, a_ep, qty, r_msid = entry
            eff_req_qty = z_n.required_quantities.get(expected_op_id or "", required_quantity)
            eff_acct_ep = z_n.active_accounting_epochs.get(b_id, expected_accounting_epoch)
            if expected_budget_id is not None and b_id != expected_budget_id:
                premise_ok, reason = False, "RESERVATION_BUDGET_MISMATCH"
            elif eff_acct_ep is not None and a_ep != eff_acct_ep:
                premise_ok, reason = False, "RESERVATION_ACCOUNTING_EPOCH_MISMATCH"
            elif expected_accounting_epoch is not None and a_ep != expected_accounting_epoch:
                premise_ok, reason = False, "RESERVATION_ACCOUNTING_EPOCH_MISMATCH"
            elif eff_req_qty is not None and qty < eff_req_qty:
                premise_ok, reason = False, "RESERVATION_QUANTITY_INSUFFICIENT"
            elif required_quantity is not None and qty < required_quantity:
                premise_ok, reason = False, "RESERVATION_QUANTITY_INSUFFICIENT"
            elif expected_msid is not None and (r_msid != expected_msid or z_n.active_msid != expected_msid):
                premise_ok, reason = False, "RESERVATION_MSID_MISMATCH"
    elif preservation_class == "admission_time_revalidation":
        if not evaluated_at_commit_boundary or last_valid_index != n:
            premise_ok, reason = False, "NON_EMPTY_SUFFIX_AFTER_REVAL"
    elif preservation_class == "atomic_target_predicate":
        if not atomic_target_checked_at_commit or last_valid_index != n:
            premise_ok, reason = False, "NON_ATOMIC_OR_NON_EMPTY_SUFFIX"

    # Soundness check of Lemma 1 itself: whenever premise_ok is True, concrete_inv_edges MUST be empty and holds_at_n True!
    lemma1_sound = (not premise_ok) or (len(concrete_inv_edges) == 0 and holds_at_n)
    return {
        "preservation_class": preservation_class,
        "premise_discharged": premise_ok,
        "reason": reason,
        "holds_at_l_k": holds_at_l,
        "holds_at_commit": holds_at_n,
        "concrete_invalidating_edges": concrete_inv_edges,
        "static_potentially_invalidating_labels_seen": static_labels_hit,
        "concrete_preserved": len(concrete_inv_edges) == 0 and holds_at_l and holds_at_n,
        "lemma1_implication_holds": lemma1_sound,
    }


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
