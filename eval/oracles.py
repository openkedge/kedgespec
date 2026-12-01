"""Independent pure-Python ground-truth oracles for ACaC Revision 4.

These oracles implement the formal semantics of Agent Controls as Code directly
from the mathematical definitions in the manuscript, completely independently of
KedgeSpec's codebase so the implementation is never graded against itself.
"""

from __future__ import annotations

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
# E2: Independent SCC-Condensation Preference Choice Oracle (Rev 4 Section 8)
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
    """Compute strict directed preference graph and union of source SCCs.

    Crucially, unknown higher-or-equal-precedence opposing tenet applicability
    suppresses emission of a strict domination edge and records the pair in
    unknown_pairs (unknown applicability never silently becomes certainty).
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

            # Can a -> b be strictly established?
            if max_ab is not None and (max_ba is None or max_ab > max_ba):
                # Must not be blocked/tied by an opposing uncertain vote of >= precedence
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
                # Could a strictly higher uncertain vote resolve the tie?
                higher_u = any(
                    u is not None and u > max_ab for u in (max_u_ab, max_u_ba)
                )
                if higher_u:
                    unknown_pairs.append((a_name, b_name))
                else:
                    conflicts.append((a_name, b_name))
            else:
                # No definite votes in either direction
                if max_u_ab is not None or max_u_ba is not None:
                    unknown_pairs.append((a_name, b_name))

    return condense_and_choose(adm, edges, conflicts, unknown_pairs)


# ---------------------------------------------------------------------------
# Coverage Witness & Rely-Guarantee Preservation Checker (Rev 4 Sections 3-6)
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


@dataclass(frozen=True)
class CoverageWitness:
    """14-field operational coverage witness (Rev 4 Section 5)."""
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
    t_valid_until: datetime | None = None
    clock_skew_bound_sec: float = 0.0
    requires_immediate_revocation: bool = False
    is_historical_only: bool = False
    target_requires_current_validity: bool = True
    state_dependencies: tuple[str, ...] = ()
    revalidated_at_commit: bool = False
    fenced_epoch_at_commit: int | None = None
    active_reservation_bound_op_id: str | None = None
    target_version_checked_atomically: bool = False


@dataclass(frozen=True)
class CompatibilityCheckResult:
    compatible: bool
    reasons: tuple[str, ...]


def check_coverage_compatibility(
    required_clauses: list[str],
    witnesses: list[CoverageWitness],
    *,
    commit_op_id: str,
    commit_content_digest: str,
    commit_resource_id: str,
    commit_resource_incarnation: str,
    commit_mandatory_semantic_id: str,
    commit_authority_epoch: int,
    commit_boundary: str,
    t_eff: datetime,
    revoked_epochs: set[int] | None = None,
    used_single_use_evidence: set[str] | None = None,
) -> CompatibilityCheckResult:
    """Verify operational preservation-contract compatibility (Rev 4 Theorem 6)."""
    revoked = revoked_epochs or set()
    used_ev = used_single_use_evidence or set()
    reasons: list[str] = []
    by_clause = {w.clause_id: w for w in witnesses}

    for cid in required_clauses:
        if cid not in by_clause:
            reasons.append(f"MISSING_WITNESS:{cid}")
            continue
        w = by_clause[cid]

        # C1: Operation, resource, and unique-attempt binding alignment
        if w.operation_content_digest != commit_content_digest:
            reasons.append(f"CONTENT_DIGEST_MISMATCH:{cid}")
        if w.unique_operation_id != commit_op_id:
            reasons.append(f"UNIQUE_OP_ID_MISMATCH:{cid}")
        if w.resource_id != commit_resource_id or w.resource_incarnation != commit_resource_incarnation:
            reasons.append(f"RESOURCE_BINDING_MISMATCH:{cid}")
        if w.evidence_id in used_ev:
            reasons.append(f"SINGLE_USE_WITNESS_REUSED:{cid}")

        # Mandatory governance semantic compatibility (tenet-only source revision edits allowed)
        if w.mandatory_semantic_id != commit_mandatory_semantic_id:
            reasons.append(f"MANDATORY_SEMANTIC_MISMATCH:{cid}")

        # C3: Operational preservation class proof obligations
        if w.preservation_class not in VALID_PRESERVATION_CLASSES:
            reasons.append(f"UNKNOWN_PRESERVATION_CLASS:{cid}")
            continue
        if w.t_eval > t_eff:
            reasons.append(f"FUTURE_WITNESS_EVAL:{cid}")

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
            if not w.revalidated_at_commit:
                reasons.append(f"NOT_REVALIDATED_AT_ADMISSION:{cid}")
            if w.consistency_boundary != commit_boundary:
                reasons.append(f"REVALIDATION_OUTSIDE_COMMIT_BOUNDARY:{cid}")
        elif pc == "atomic_target_predicate":
            if not w.target_version_checked_atomically:
                reasons.append(f"NON_ATOMIC_TARGET_CHECK:{cid}")
            if w.consistency_boundary != commit_boundary:
                reasons.append(f"TARGET_CHECK_OUTSIDE_COMMIT_BOUNDARY:{cid}")

        # C4: Joint consistency boundary alignment for stateful clauses
        if pc not in ("immutable_operation_binding", "monotonic_historical_evidence"):
            if w.consistency_boundary != commit_boundary:
                if f"INCOMPATIBLE_CONSISTENCY_BOUNDARY:{cid}" not in reasons:
                    reasons.append(f"INCOMPATIBLE_CONSISTENCY_BOUNDARY:{cid}")

    return CompatibilityCheckResult(compatible=(len(reasons) == 0), reasons=tuple(sorted(set(reasons))))


# ---------------------------------------------------------------------------
# Repaired Obligation Timing Automaton (Rev 4 Section 9)
# ---------------------------------------------------------------------------

@dataclass
class DutyRecord:
    duty_id: str
    trigger_effect_id: str
    rule_id: str
    responsible: str
    required_outcome: str
    t_commit: datetime
    t_deadline: datetime
    state: str = "PENDING"
    overdue_alert_recorded: bool = False
    historical_violation_confirmed: bool = False
    fulfillment_t_occ: datetime | None = None
    fulfillment_t_ingest: datetime | None = None
    evidence_id: str | None = None
    assessment_log: list[str] = field(default_factory=list)


class ObligationTracker:
    """7-state, 6-timestamp obligation automaton (Rev 4 Section 9).

    States: PENDING, OVERDUE_UNVERIFIED, TIMELY_FULFILLED, LATE_FULFILLED,
            CONFIRMED_VIOLATION, DISCHARGED, SUPERSEDED.
    Default deadline convention: trusted occurrence time t_occ <= t_deadline.
    """

    def __init__(self, evidence_delivery_grace_sec: int = 300) -> None:
        self.duties: dict[tuple[str, str], DutyRecord] = {}
        self.grace = timedelta(seconds=evidence_delivery_grace_sec)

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
    ) -> DutyRecord:
        key = (trigger_effect_id, rule_id)
        if key in self.duties:
            # Exactly-once logical duty creation on duplicate commit receipts
            return self.duties[key]
        t_deadline = t_commit + timedelta(seconds=deadline_sec)
        rec = DutyRecord(
            duty_id=f"{trigger_effect_id}:{rule_id}",
            trigger_effect_id=trigger_effect_id,
            rule_id=rule_id,
            responsible=responsible,
            required_outcome=required_outcome,
            t_commit=t_commit,
            t_deadline=t_deadline,
        )
        rec.assessment_log.append(f"CREATED@{t_assess.isoformat()}")
        self.duties[key] = rec
        # Delayed commitment reconciliation may already be past deadline
        if t_assess > t_deadline:
            self.clock_tick(t_assess)
        return rec

    def clock_tick(self, t_assess: datetime) -> None:
        for rec in self.duties.values():
            if rec.state == "PENDING" and t_assess > rec.t_deadline:
                rec.overdue_alert_recorded = True
                if t_assess > rec.t_deadline + self.grace:
                    rec.state = "CONFIRMED_VIOLATION"
                    rec.historical_violation_confirmed = True
                    rec.assessment_log.append(f"CONFIRMED_VIOLATION@{t_assess.isoformat()}")
                else:
                    rec.state = "OVERDUE_UNVERIFIED"
                    rec.assessment_log.append(f"OVERDUE_UNVERIFIED@{t_assess.isoformat()}")
            elif rec.state == "OVERDUE_UNVERIFIED" and t_assess > rec.t_deadline + self.grace:
                rec.state = "CONFIRMED_VIOLATION"
                rec.historical_violation_confirmed = True
                rec.assessment_log.append(f"CONFIRMED_VIOLATION@{t_assess.isoformat()}")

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
        if rec.state in ("DISCHARGED", "SUPERSEDED"):
            return False, "DUTY_ALREADY_CLOSED"

        rec.fulfillment_t_occ = t_occ
        rec.fulfillment_t_ingest = t_ingest
        rec.evidence_id = evidence_id

        if t_occ <= rec.t_deadline:
            # Timely occurrence! If an overdue alert or premature violation was
            # recorded while evidence was in flight, append a corrected assessment
            # while preserving the historical overdue alert in the audit log.
            rec.state = "TIMELY_FULFILLED"
            rec.historical_violation_confirmed = False
            tag = "CORRECTED_TIMELY_AFTER_OVERDUE" if rec.overdue_alert_recorded else "TIMELY_FULFILLED"
            rec.assessment_log.append(f"{tag}@occ={t_occ.isoformat()},ingest={t_ingest.isoformat()}")
            return True, tag
        else:
            rec.overdue_alert_recorded = True
            rec.historical_violation_confirmed = True
            rec.state = "LATE_FULFILLED"
            rec.assessment_log.append(f"LATE_FULFILLED@occ={t_occ.isoformat()},ingest={t_ingest.isoformat()}")
            return True, "LATE_FULFILLED"

    def authorized_discharge(self, trigger_effect_id: str, rule_id: str, auth_id: str, t_assess: datetime) -> bool:
        rec = self.duties.get((trigger_effect_id, rule_id))
        if rec is None:
            return False
        # Discharge closes future liability without erasing historical violation
        rec.state = "DISCHARGED"
        rec.assessment_log.append(f"DISCHARGED({auth_id})@{t_assess.isoformat()}")
        return True

    def authorized_supersession(
        self, trigger_effect_id: str, rule_id: str, replacement_id: str, auth_id: str, t_assess: datetime
    ) -> bool:
        rec = self.duties.get((trigger_effect_id, rule_id))
        if rec is None:
            return False
        rec.state = "SUPERSEDED"
        rec.assessment_log.append(f"SUPERSEDED({replacement_id},{auth_id})@{t_assess.isoformat()}")
        return True

    def trace_historically_compliant(self) -> bool:
        """Trace compliance requires NO confirmed historical violation AND NO open pending/overdue duties."""
        for rec in self.duties.values():
            if rec.historical_violation_confirmed:
                return False
            if rec.state in ("PENDING", "OVERDUE_UNVERIFIED", "CONFIRMED_VIOLATION", "LATE_FULFILLED"):
                return False
        return True


# ---------------------------------------------------------------------------
# E4: Independent Support-Set & Scoped Reuse Oracle (Rev 4 Sections 11-12)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SupportAtom:
    kind: str  # "evidence", "tenet", "mandate", "authority", "policy", "reservation", "target_version"
    key: str
    pin: str
    expires_at: datetime | None = None


@dataclass
class OracleJudgmentNode:
    id: str
    claim: str  # "observation", "preference", "feasibility", "authorization", "effect", "obligation", "rationale"
    owner: str
    disclosure: str  # "SHARED" or "PRIVATE"
    valid_until: datetime | None
    support_sets: tuple[tuple[SupportAtom, ...], ...]
    missing_dependency: bool = False
    resource_scope: str = "production/i1"
    governance_id: str = "gov-v1"
    assurance: str = "VERIFIED"  # "VERIFIED" or "AGENT_REPORTED"
    trusted_issuer: bool = True


def oracle_node_validity(
    node: OracleJudgmentNode,
    now: datetime,
    current_pins: dict[tuple[str, str], tuple[str, str]],
) -> str:
    """Evaluate every overlapping support set with explicit precedence (Rev 4 Sec 11).

    Precedence:
      1. Committed effect receipts retain HISTORICAL_PRESERVED record existence.
      2. Expiration (now >= valid_until) yields EXPIRED regardless of support sets.
      3. Otherwise evaluate every support set S_l:
         - S_l is VALID iff every atom d in S_l is VALID;
         - S_l is INVALID if any atom d in S_l is expired/revoked/superseded;
         - S_l is UNRESOLVED if no atom is INVALID and >=1 atom is missing.
      4. Overall: SUPPORTED if any S_l is VALID; else UNRESOLVED if missing_dependency
         or any S_l is UNRESOLVED; else INVALID.
    """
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
    """Formal 9-condition scoped reasoning reuse predicate (Rev 4 Section 12)."""
    # Trusted issuer & permitted disclosure
    if not node.trusted_issuer:
        return False
    if node.owner != requester and node.disclosure != "SHARED":
        return False
    # Compatible resource scope and governance identity
    if node.resource_scope != required_scope:
        return False
    if node.governance_id != required_governance_id:
        return False

    # Historical effect receipts may be reused ONLY as historical evidence, NEVER as permission
    if node.claim == "effect":
        return target_claim == "historical_evidence"

    # Agent-reported rationales cannot serve as verified factual/authorization grounds
    if require_verified_assurance and node.assurance != "VERIFIED":
        return False

    # Never reuse single-operation reservations, authorizations, or effect grants across operations
    if target_claim in ("reservation", "authorization", "effect"):
        return False

    # Compatible query semantics: observations reuse for observations/feasibility
    if node.claim != "observation":
        return False

    # Current support validity + freshness
    return oracle_node_validity(node, now, current_pins) == "SUPPORTED"
