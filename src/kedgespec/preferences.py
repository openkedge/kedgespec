"""Deterministic pairwise evaluation of structured tenets."""

from .case import Proposal, utc_text
from .evidence import SnapshotEvidence
from .expressions import UNKNOWN, Expression, Truth, conjunction, disjunction, negate
from .judgments import (
    Diagnostic,
    Grounds,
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
