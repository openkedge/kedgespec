"""Deterministic pairwise and multi-candidate SCC evaluation of structured tenets."""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, replace

from .case import Proposal, utc_text
from .evidence import SnapshotEvidence
from .expressions import UNKNOWN, Expression, Truth, conjunction, disjunction, negate
from .judgments import (
    Diagnostic,
    Grounds,
    Issuer,
    Judgment,
    JudgmentProfile,
    JudgmentType,
    TemporalScope,
    Verdict,
    derive,
)
from .nir import Governance, PreferencePatterns, Tenet, TenetModality


def _patterns(
    tenet: Tenet,
    patterns: PreferencePatterns,
    proposal: Proposal,
    evidence: SnapshotEvidence,
    grounds: Grounds,
) -> tuple[Truth, Truth, Truth]:
    """A guard gates a direction, while the patterns describe both alternatives."""

    def evaluate(expression: Expression) -> Truth:
        return expression.evaluate(
            lambda fact: evidence.lookup(fact, grounds), proposal.action
        )

    applies = conjunction(
        [
            evaluate(tenet.when),
            negate(disjunction([evaluate(item) for item in tenet.exceptions])),
        ]
    )
    return applies, evaluate(patterns.prefer), evaluate(patterns.over)


def compare(
    spec: Governance,
    left: Proposal,
    right: Proposal,
    left_evidence: SnapshotEvidence,
    right_evidence: SnapshotEvidence,
    dependencies: tuple[str, ...],
    profile: JudgmentProfile,
) -> Judgment:
    grounds = Grounds(
        contexts=left_evidence.grounds.contexts | right_evidence.grounds.contexts
    )
    left_votes, right_votes = [], []
    for tenet in spec.tenets:
        if tenet.patterns is None:
            grounds.diagnostics.append(
                Diagnostic(
                    "ADVISORY_ONLY", "The tenet has advisory content only.", tenet.id
                )
            )
            grounds.rules.add(tenet.id)
            continue
        if not (left_evidence.valid and right_evidence.valid):
            grounds.rules.add(tenet.id)
            continue
        left_applies, left_prefer, left_over = _patterns(
            tenet, tenet.patterns, left, left_evidence, grounds
        )
        right_applies, right_prefer, right_over = _patterns(
            tenet, tenet.patterns, right, right_evidence, grounds
        )
        favors_left = conjunction(
            [left_applies, left_prefer, negate(right_prefer), right_over]
        )
        favors_right = conjunction(
            [right_applies, right_prefer, negate(left_prefer), left_over]
        )
        if tenet.modality is TenetModality.SHOULD_NOT:
            favors_left, favors_right = favors_right, favors_left
        left_votes.append(favors_left)
        right_votes.append(favors_right)

        if left_applies is not False or right_applies is not False:
            grounds.rules.add(tenet.id)
            if favors_left is True:
                grounds.diagnostics.append(
                    Diagnostic(
                        "FAVORS_LEFT",
                        "The tenet favors the left alternative.",
                        tenet.id,
                    )
                )
            if favors_right is True:
                grounds.diagnostics.append(
                    Diagnostic(
                        "FAVORS_RIGHT",
                        "The tenet favors the right alternative.",
                        tenet.id,
                    )
                )
            if UNKNOWN in (favors_left, favors_right):
                grounds.diagnostics.append(
                    Diagnostic(
                        "UNCERTAIN_PREFERENCE",
                        "Evidence for this preference is incomplete.",
                        tenet.id,
                    )
                )

    left_support, right_support = disjunction(left_votes), disjunction(right_votes)
    if not (left_evidence.valid and right_evidence.valid):
        verdict, summary = (
            Verdict.INVALID,
            "An alternative has invalid observation evidence.",
        )
        for evidence in (left_evidence, right_evidence):
            grounds.evidence.update(evidence.grounds.evidence)
    elif left_support is True and right_support is True:
        verdict, summary = (
            Verdict.CONFLICT,
            "Applicable tenets establish opposing directions.",
        )
    elif UNKNOWN in (left_support, right_support):
        verdict, summary = (
            Verdict.UNDETERMINED,
            "Missing evidence could affect the pairwise result.",
        )
    elif left_support:
        verdict, summary = (
            Verdict.LEFT_PREFERRED,
            "Applicable tenets favor the left alternative.",
        )
    elif right_support:
        verdict, summary = (
            Verdict.RIGHT_PREFERRED,
            "Applicable tenets favor the right alternative.",
        )
    else:
        verdict, summary = (
            Verdict.INCOMPARABLE,
            "No structured tenet establishes a preference between these alternatives.",
        )

    return derive(
        spec,
        JudgmentType.PREFERENCE,
        {
            "kind": "comparison",
            "left": left.action,
            "right": right.action,
            "left_snapshot": left.snapshot.id,
            "right_snapshot": right.snapshot.id,
        },
        verdict,
        grounds,
        summary,
        TemporalScope(
            "comparison",
            utc_text(max(left.snapshot.at, right.snapshot.at)),
            start=utc_text(min(left.snapshot.at, right.snapshot.at)),
        ),
        dependencies=dependencies,
        profile=profile,
    )


@dataclass(frozen=True)
class PreferenceChoiceResult:
    """Multi-candidate SCC condensation choice result over a finite admissible set."""

    admissible: tuple[str, ...]
    edges: tuple[tuple[str, str], ...]
    direct_conflicts: tuple[tuple[str, str], ...]
    unknown_pairs: tuple[tuple[str, str], ...]
    sccs: tuple[tuple[str, ...], ...]
    cycles: tuple[tuple[str, ...], ...]
    choice_set: tuple[str, ...]


def tarjan_scc(nodes: list[str], adj: Mapping[str, set[str]]) -> list[list[str]]:
    """Compute strongly connected components in O(|V| + |E|) time via Tarjan's DFS."""
    index_counter = [0]
    stack: list[str] = []
    on_stack: set[str] = set()
    index: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    sccs: list[list[str]] = []

    def strongconnect(vertex: str) -> None:
        index[vertex] = index_counter[0]
        lowlink[vertex] = index_counter[0]
        index_counter[0] += 1
        stack.append(vertex)
        on_stack.add(vertex)
        for neighbor in sorted(adj.get(vertex, set())):
            if neighbor not in index:
                strongconnect(neighbor)
                lowlink[vertex] = min(lowlink[vertex], lowlink[neighbor])
            elif neighbor in on_stack:
                lowlink[vertex] = min(lowlink[vertex], index[neighbor])
        if lowlink[vertex] == index[vertex]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == vertex:
                    break
            sccs.append(sorted(component))

    for node in sorted(nodes):
        if node not in index:
            strongconnect(node)
    return sccs


def condense_choice(
    admissible: list[str],
    edges: list[tuple[str, str]],
    direct_conflicts: list[tuple[str, str]],
    unknown_pairs: list[tuple[str, str]],
) -> PreferenceChoiceResult:
    """Condense a finite strict preference graph and return the union of source SCCs."""
    nodes = sorted(admissible)
    adj: dict[str, set[str]] = {node: set() for node in nodes}
    for src, dst in edges:
        if src in adj and dst in adj and src != dst:
            adj[src].add(dst)

    sccs = tarjan_scc(nodes, adj)
    node_to_comp = {node: idx for idx, comp in enumerate(sccs) for node in comp}
    comp_indeg = {idx: 0 for idx in range(len(sccs))}
    for src, neighbors in adj.items():
        src_comp = node_to_comp[src]
        for dst in neighbors:
            dst_comp = node_to_comp[dst]
            if src_comp != dst_comp:
                comp_indeg[dst_comp] += 1

    cycles = tuple(tuple(comp) for comp in sccs if len(comp) > 1)
    choice: list[str] = []
    for idx, comp in enumerate(sccs):
        if comp_indeg[idx] == 0:
            choice.extend(comp)
    choice.sort()
    return PreferenceChoiceResult(
        admissible=tuple(nodes),
        edges=tuple(sorted(set(edges))),
        direct_conflicts=tuple(sorted(set(direct_conflicts))),
        unknown_pairs=tuple(sorted(set(unknown_pairs))),
        sccs=tuple(tuple(comp) for comp in sccs),
        cycles=cycles,
        choice_set=tuple(choice),
    )


def choose(
    spec: Governance,
    admissible_proposals: Mapping[str, tuple[Proposal, SnapshotEvidence]],
    *,
    precedence_map: Mapping[str, int] | None = None,
    profile: JudgmentProfile | None = None,
) -> PreferenceChoiceResult:
    """Build strict preference graph in O(|D|^2|T|) via compare() and condense via SCC.

    Caller must restrict admissible_proposals to the finite admissible set A_N(z)
    so discretionary tenets never create or widen mandatory execution authority.
    """
    adm = sorted(admissible_proposals.keys())
    if not adm:
        return condense_choice([], [], [], [])

    prec = precedence_map or {}
    effective_profile = profile or JudgmentProfile(
        version="0.2",
        plane="agent_deliberation",
        issuer=Issuer(id="kedgespec-preferences", kind="reference_evaluator"),
        assurance="REFERENCE_EVALUATION",
    )

    definite_votes: dict[tuple[str, str], list[int]] = defaultdict(list)
    uncertain_votes: dict[tuple[str, str], list[int]] = defaultdict(list)

    tenet_specs = [
        (tenet.id, prec.get(tenet.id, 0), replace(spec, tenets=(tenet,)))
        for tenet in spec.tenets
        if tenet.patterns is not None
    ]

    for i, a_name in enumerate(adm):
        prop_a, ev_a = admissible_proposals[a_name]
        for b_name in adm[i + 1 :]:
            prop_b, ev_b = admissible_proposals[b_name]
            for _, pval, single_spec in tenet_specs:
                judgment = compare(
                    single_spec, prop_a, prop_b, ev_a, ev_b, (), effective_profile
                )
                if judgment.verdict is Verdict.LEFT_PREFERRED:
                    definite_votes[(a_name, b_name)].append(pval)
                elif judgment.verdict is Verdict.RIGHT_PREFERRED:
                    definite_votes[(b_name, a_name)].append(pval)
                elif judgment.verdict is Verdict.CONFLICT:
                    definite_votes[(a_name, b_name)].append(pval)
                    definite_votes[(b_name, a_name)].append(pval)
                elif judgment.verdict is Verdict.UNDETERMINED:
                    diag_codes = {d.code for d in judgment.diagnostics}
                    if "FAVORS_LEFT" in diag_codes:
                        definite_votes[(a_name, b_name)].append(pval)
                        uncertain_votes[(b_name, a_name)].append(pval)
                    elif "FAVORS_RIGHT" in diag_codes:
                        definite_votes[(b_name, a_name)].append(pval)
                        uncertain_votes[(a_name, b_name)].append(pval)
                    else:
                        uncertain_votes[(a_name, b_name)].append(pval)
                        uncertain_votes[(b_name, a_name)].append(pval)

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

    return condense_choice(adm, edges, conflicts, unknown_pairs)
