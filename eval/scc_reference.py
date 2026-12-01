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
from kedgespec.nir import Governance
from kedgespec.preferences import choose as kedgespec_choose


def evaluate_scc_over_kedgespec(
    spec: Governance,
    admissible_proposals: Mapping[str, tuple[Proposal, SnapshotEvidence]],
    *,
    precedence_map: Mapping[str, int] | None = None,
) -> PreferenceGraphResult:
    """Delegate directly to native KedgeSpec 0.8.0a3 SCC condensation choice."""
    res = kedgespec_choose(spec, admissible_proposals, precedence_map=precedence_map)
    return PreferenceGraphResult(
        admissible=list(res.admissible),
        edges=list(res.edges),
        direct_conflicts=list(res.direct_conflicts),
        unknown_pairs=list(res.unknown_pairs),
        sccs=[list(c) for c in res.sccs],
        cycles=[list(c) for c in res.cycles],
        choice_set=list(res.choice_set),
    )
