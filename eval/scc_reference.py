"""Reference SCC-condensation preference choice layered over KedgeSpec pairwise evaluator.

Uses KedgeSpec (pinned commit 71354dcd) `kedgespec.preferences.compare` as the
underlying per-tenet / pairwise evaluator to construct the finite strict directed
preference graph and compute the union of source SCCs via Tarjan's algorithm.

Note: KedgeSpec 71354dcd natively implements deterministic pairwise comparison
without precedence or multi-candidate SCC condensation; this reference adapter
demonstrates how source-SCC choice composes directly over KedgeSpec's pairwise
evaluator (Rev 4 Section 8).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Mapping

from pin_loader import ensure_pinned_kedgespec
from oracles import PreferenceGraphResult, condense_and_choose

ensure_pinned_kedgespec()

from kedgespec.case import Proposal
from kedgespec.evidence import SnapshotEvidence
from kedgespec.judgments import Issuer, JudgmentProfile, Verdict
from kedgespec.nir import Governance
from kedgespec.preferences import compare as kedgespec_compare


def _single_tenet_spec(spec: Governance, tenet_id: str) -> Governance:
    """Build a single-tenet view of spec to query KedgeSpec's pairwise comparator per tenet."""
    selected = tuple(t for t in spec.tenets if t.id == tenet_id)
    return Governance(
        version=spec.version,
        revision=spec.revision,
        facts=spec.facts,
        mandates=spec.mandates,
        hard_policies=spec.hard_policies,
        tenets=selected,
        obligations=spec.obligations,
        budgets=spec.budgets,
        digest=spec.digest,
    )


def evaluate_scc_over_kedgespec(
    spec: Governance,
    admissible_proposals: Mapping[str, tuple[Proposal, SnapshotEvidence]],
    *,
    precedence_map: Mapping[str, int] | None = None,
) -> PreferenceGraphResult:
    """Build finite preference graph over admissible proposals via KedgeSpec compare().

    Parameters
    ----------
    spec:
        Compiled KedgeSpec Governance NIR containing structured tenets.
    admissible_proposals:
        Mapping from candidate name -> (Proposal, SnapshotEvidence) restricted to
        the finite admissible domain A_N(z). Unauthorized alternatives must be
        filtered out before executable choice (never creating execution authority).
    precedence_map:
        Optional mapping tenet_id -> integer precedence (default 0 for all tenets,
        matching KedgeSpec's equal-precedence native schema).
    """
    adm = sorted(admissible_proposals.keys())
    if not adm:
        return condense_and_choose([], [], [], [])

    prec = precedence_map or {}
    profile = JudgmentProfile(
        version="0.2",
        plane="agent_deliberation",
        issuer=Issuer(id="scc-reference-adapter", kind="reference_evaluator"),
        assurance="REFERENCE_EVALUATION",
    )

    definite_votes: dict[tuple[str, str], list[int]] = defaultdict(list)
    uncertain_votes: dict[tuple[str, str], list[int]] = defaultdict(list)

    # Evaluate each structured tenet via KedgeSpec's exact pairwise comparator
    tenet_specs = [
        (t.id, prec.get(t.id, 0), _single_tenet_spec(spec, t.id))
        for t in spec.tenets
        if t.patterns is not None
    ]

    for i, a_name in enumerate(adm):
        prop_a, ev_a = admissible_proposals[a_name]
        for b_name in adm[i + 1 :]:
            prop_b, ev_b = admissible_proposals[b_name]
            for tid, pval, t_spec in tenet_specs:
                j = kedgespec_compare(t_spec, prop_a, prop_b, ev_a, ev_b, (), profile)
                if j.verdict is Verdict.LEFT_PREFERRED:
                    definite_votes[(a_name, b_name)].append(pval)
                elif j.verdict is Verdict.RIGHT_PREFERRED:
                    definite_votes[(b_name, a_name)].append(pval)
                elif j.verdict is Verdict.CONFLICT:
                    definite_votes[(a_name, b_name)].append(pval)
                    definite_votes[(b_name, a_name)].append(pval)
                elif j.verdict is Verdict.UNDETERMINED:
                    # Inspect diagnostics to see which direction(s) are uncertain;
                    # conservatively record uncertainty in both directions if unspecified.
                    diag_codes = {d.code for d in j.diagnostics}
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
                higher_u = any(u is not None and u > max_ab for u in (max_u_ab, max_u_ba))
                if higher_u:
                    unknown_pairs.append((a_name, b_name))
                else:
                    conflicts.append((a_name, b_name))
            else:
                if max_u_ab is not None or max_u_ba is not None:
                    unknown_pairs.append((a_name, b_name))

    return condense_and_choose(adm, edges, conflicts, unknown_pairs)
