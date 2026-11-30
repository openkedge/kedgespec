"""Reference evaluation over one proposal, a pair, and/or a committed trace."""

from .case import Case, Proposal, utc_text
from .evidence import SnapshotEvidence, inspect_snapshot
from .expressions import UNKNOWN, Truth, conjunction, disjunction, negate
from .judgments import (
    Diagnostic,
    Grounds,
    Judgment,
    JudgmentProfile,
    JudgmentType,
    OutstandingRequirement,
    ProposalSubject,
    TemporalScope,
    Verdict,
    derive,
    reference_profile,
)
from .nir import Governance, HardModality, HardPolicy, Mandate
from .obligations import evaluate_trace
from .preferences import compare


def _evaluate_proposal(
    spec: Governance,
    proposal: Proposal,
    evidence: SnapshotEvidence,
    evidence_id: str,
    profile: JudgmentProfile,
) -> tuple[Judgment, ...]:
    grounds = Grounds(contexts=evidence.grounds.contexts)
    requirement_grounds = Grounds(contexts=evidence.grounds.contexts)
    requirements: list[OutstandingRequirement] = []
    grants, violations = [], []

    def guard(rule: Mandate | HardPolicy) -> Truth:
        grounds.rules.add(rule.id)
        if not rule.requirements:
            return rule.when.evaluate(
                lambda fact: evidence.lookup(fact, grounds), proposal.action
            )
        basis = Grounds(rules={rule.id})
        active = rule.when.evaluate(
            lambda fact: evidence.lookup(fact, basis), proposal.action
        )
        for destination in (grounds, requirement_grounds):
            destination.rules.update(basis.rules)
            destination.observations.update(basis.observations)
            destination.evidence.update(basis.evidence)
        if active is not False:
            requirements.extend(
                OutstandingRequirement(
                    item.id, item.kind, item.description, rule.id, item.payload
                )
                for item in rule.requirements
            )
        return active

    for rule in spec.mandates:
        if not rule.selector.matches(proposal.action):
            continue
        active = guard(rule)
        grants.append(active)
        if active is not False:
            code = "MANDATE_APPLIES" if active is True else "MANDATE_UNCERTAIN"
            message = (
                "The mandate grants authority."
                if active is True
                else "The mandate guard depends on missing or invalid evidence."
            )
            grounds.diagnostics.append(Diagnostic(code, message, rule.id))

    for policy in spec.hard_policies:
        if not policy.selector.matches(proposal.action):
            continue
        active = guard(policy)
        if active is False:
            continue
        condition = policy.condition.evaluate(
            lambda fact: evidence.lookup(fact, grounds), proposal.action
        )
        breach = (
            negate(condition) if policy.modality is HardModality.MUST else condition
        )
        violation = conjunction([active, breach])
        violations.append(violation)
        if violation is True:
            grounds.diagnostics.append(
                Diagnostic(
                    "HARD_VIOLATION",
                    f"The action violates this {policy.modality} policy.",
                    policy.id,
                )
            )
        elif violation is UNKNOWN:
            grounds.diagnostics.append(
                Diagnostic(
                    "HARD_RULE_UNCERTAIN",
                    "Available evidence leaves a possible hard violation.",
                    policy.id,
                )
            )
        else:
            grounds.diagnostics.append(
                Diagnostic(
                    "HARD_RULE_CLEARED",
                    "This rule establishes no hard violation.",
                    policy.id,
                )
            )

    granted, forbidden = disjunction(grants), disjunction(violations)
    if not evidence.valid:
        authorization, feasibility = Verdict.INVALID, Verdict.INVALID
        summary = "Invalid evidence prevents a snapshot determination."
        grounds.evidence.update(evidence.grounds.evidence)
    elif forbidden is True:
        authorization, feasibility = Verdict.NOT_AUTHORIZED, Verdict.INFEASIBLE
        summary = "An applicable hard rule rules out the action."
    elif granted is False:
        authorization, feasibility = Verdict.NOT_AUTHORIZED, Verdict.INFEASIBLE
        summary = "No mandate delegates this action under the supplied context."
    elif UNKNOWN in (granted, forbidden):
        authorization = feasibility = Verdict.UNDETERMINED
        summary = "Evidence is insufficient to establish delegated authority or clear the hard constraints."
    else:
        authorization, feasibility = Verdict.AUTHORIZED, Verdict.FEASIBLE
        summary = "An applicable mandate delegates the action and the applicable hard constraints are satisfied."

    subject = ProposalSubject(
        kind="proposal", action=proposal.action, snapshot=proposal.snapshot.id
    )
    temporal = TemporalScope("snapshot", utc_text(proposal.snapshot.at))
    outstanding = tuple(sorted(requirements, key=lambda item: (item.rule, item.id)))
    auth = derive(
        spec,
        JudgmentType.AUTHORIZATION,
        subject,
        authorization,
        grounds,
        summary,
        temporal,
        requirements=outstanding,
        dependencies=(evidence_id,),
        profile=profile,
    )
    execution = derive(
        spec,
        JudgmentType.EXECUTION_REQUIREMENTS,
        subject,
        Verdict.REQUIREMENTS_OUTSTANDING if outstanding else Verdict.NO_REQUIREMENTS,
        requirement_grounds,
        "The declaration identifies outstanding execution-time requirements."
        if outstanding
        else "No applicable declaration identifies an execution-time requirement.",
        temporal,
        requirements=outstanding,
        dependencies=(evidence_id,),
        profile=profile,
    )
    preflight = derive(
        spec,
        JudgmentType.FEASIBILITY,
        subject,
        feasibility,
        grounds,
        summary,
        temporal,
        requirements=outstanding,
        dependencies=(auth.id, execution.id),
        profile=profile,
    )
    return auth, execution, preflight


def evaluate(
    spec: Governance, case: Case, *, profile: JudgmentProfile | None = None
) -> tuple[Judgment, ...]:
    profile = profile or reference_profile(max(spec.version, case.version))
    judgments = []
    if case.proposal is not None:
        primary = inspect_snapshot(spec, case.proposal.snapshot, case.proposal.action)
        evidence = primary.judgment(spec, profile)
        judgments.append(evidence)
        judgments.extend(
            _evaluate_proposal(spec, case.proposal, primary, evidence.id, profile)
        )
        if case.alternative is not None:
            secondary = inspect_snapshot(
                spec, case.alternative.snapshot, case.alternative.action
            )
            alternative_evidence = secondary.judgment(spec, profile)
            judgments.append(alternative_evidence)
            judgments.extend(
                _evaluate_proposal(
                    spec, case.alternative, secondary, alternative_evidence.id, profile
                )
            )
            judgments.append(
                compare(
                    spec,
                    case.proposal,
                    case.alternative,
                    primary,
                    secondary,
                    (evidence.id, alternative_evidence.id),
                    profile,
                )
            )
    if case.trace is not None:
        judgments.extend(evaluate_trace(spec, case.trace, profile))
    return tuple({judgment.id: judgment for judgment in judgments}.values())
