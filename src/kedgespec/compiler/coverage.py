"""Deterministic, parameterized coverage for the two built-in provider adapters."""

from dataclasses import asdict, dataclass

from ..nir import (
    Approval,
    FreshEvidence,
    Governance,
    HardPolicy,
    Obligation,
    Requirement,
    RequirementKind,
    Reservation,
    TargetPrecondition,
    Tenet,
)
from ..providers import Capability
from ..serialization import ValidationError, validate_structure
from .analysis import MandatoryRule, RuleAnalysis, analyze_rule, walk

VERSION = "0.2"
CEDAR_VERSION = "4.12.2"
HARNESS_VERSION = "0.2"
PROFILES = {
    "cedar": (CEDAR_VERSION, "control_pre_admission", "kedgespec.snapshot/v0.2"),
    "harness": (HARNESS_VERSION, "agent_deliberation", "kedgespec.nir/v0.1+v0.2"),
}
_REQUIREMENT_CAPABILITIES = {
    RequirementKind.FRESH_EVIDENCE: (Capability.FRESH_EVIDENCE_AT_ADMISSION,),
    RequirementKind.RESERVATION: (Capability.COORDINATED_ADDITIVE_BUDGETS,),
    RequirementKind.APPROVAL: (
        Capability.APPROVAL_AT_ADMISSION,
        Capability.TARGET_SIDE_EFFECT_ADMISSION,
    ),
    RequirementKind.TARGET_PRECONDITION: (Capability.TARGET_SIDE_EFFECT_ADMISSION,),
}


@dataclass(frozen=True)
class ProviderConfig:
    id: str
    adapter: str
    version: str
    boundary: str
    bindings: str


@dataclass(frozen=True)
class Gap:
    rule: str
    code: str
    detail: str


@dataclass(frozen=True)
class Assignment:
    rule: str
    capability: Capability
    provider: str | None
    boundary: str
    input_bindings: tuple[str, ...]
    assumptions: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    gap: str | None = None
    requirement: str | None = None

    def to_dict(self) -> dict:
        result = asdict(self)
        if self.requirement is None:
            del result["requirement"]
        result["status"] = "static_compatible" if self.gap is None else "unsupported"
        result["input_bindings"] = list(self.input_bindings)
        result["assumptions"] = list(self.assumptions)
        result["limitations"] = list(self.limitations)
        return result


@dataclass(frozen=True)
class CoveragePlan:
    providers: tuple[ProviderConfig, ...]
    cedar: ProviderConfig | None
    harness: ProviderConfig | None
    analyses: tuple[RuleAnalysis, ...]
    assignments: tuple[Assignment, ...]
    gaps: tuple[Gap, ...]


def load_providers(raw: dict) -> tuple[ProviderConfig, ...]:
    validate_structure("provider-config", raw, VERSION)
    providers = tuple(
        sorted(
            (ProviderConfig(**record) for record in raw["providers"]),
            key=lambda item: item.id,
        )
    )
    if len({item.id for item in providers}) != len(providers):
        raise ValidationError("configured provider IDs must be unique")
    return providers


def _requirement_bindings(requirement: Requirement) -> tuple[str, ...]:
    match requirement.payload:
        case FreshEvidence(fact, subject, age, source):
            result = [f"fact:{fact}", f"subject:{subject}", f"max_age_seconds:{age}"]
            return tuple(
                result if source is None else [*result, f"source_profile:{source}"]
            )
        case Reservation(budget, unit, quantity, scope):
            facts = sorted(
                {str(node.operand) for node in walk(quantity) if node.op == "fact"}
            )
            return (
                f"budget:{budget}",
                f"unit:{unit}",
                f"scope:{scope}",
                *(f"fact:{fact}" for fact in facts),
            )
        case Approval(kind, authority, binding):
            return (
                f"approval_type:{kind}",
                f"authority:{authority}",
                f"binding:{binding}",
            )
        case TargetPrecondition(predicate, scope, boundary):
            facts = sorted(
                {str(node.operand) for node in walk(predicate) if node.op == "fact"}
            )
            return (
                f"scope:{scope}",
                f"boundary:{boundary}",
                *(f"fact:{fact}" for fact in facts),
            )
        case None:
            return ()


def plan_coverage(
    spec: Governance, providers: tuple[ProviderConfig, ...]
) -> CoveragePlan:
    compatible: dict[str, ProviderConfig] = {}
    gaps, assignments = [], []
    for provider in providers:
        actual = (provider.version, provider.boundary, provider.bindings)
        expected = PROFILES[provider.adapter]
        if actual == expected:
            compatible.setdefault(provider.adapter, provider)
        else:
            gaps.append(
                Gap(
                    "$configuration",
                    "INCOMPATIBLE_PROVIDER",
                    f"Provider {provider.id!r} requires version, boundary and binding profile {expected!r}.",
                )
            )
    cedar, harness = compatible.get("cedar"), compatible.get("harness")
    if cedar is None:
        gaps.append(
            Gap(
                "$configuration",
                "NO_CEDAR_PROVIDER",
                "No compatible Cedar control-plane provider.",
            )
        )
    if harness is None:
        gaps.append(
            Gap(
                "$configuration",
                "NO_HARNESS_PROVIDER",
                "No compatible harness deliberation provider.",
            )
        )
    if spec.agent_disclosure == "restricted":
        gaps.append(
            Gap(
                "$disclosure",
                "HARNESS_DISCLOSURE_RESTRICTED",
                "The declared disclosure policy prevents a full agent-plane bundle.",
            )
        )

    for budget in spec.budgets.values():
        gaps.append(
            Gap(
                budget.id,
                "COORDINATOR_REQUIRED",
                "A stateless provider cannot enforce a shared budget.",
            )
        )

    mandatory: tuple[MandatoryRule, ...] = (*spec.mandates, *spec.hard_policies)
    analyses = tuple(analyze_rule(rule) for rule in mandatory)
    for item in analyses:
        rule = item.rule
        problem = " ".join(item.gaps) or (
            None if cedar else "No compatible Cedar provider."
        )
        bindings = (
            "principal",
            "action.type",
            "resource",
            "scope",
            *(f"fact:{name}" for name in item.facts),
        )
        capabilities = [
            Capability.STATELESS_AUTHORIZATION,
            Capability.EVIDENCE_VALIDATION,
            Capability.STRUCTURED_JUSTIFICATION,
        ]
        if isinstance(rule, HardPolicy):
            capabilities.append(Capability.EXPLICIT_PROHIBITION)
        for capability in capabilities:
            assignments.append(
                Assignment(
                    rule.id,
                    capability,
                    cedar.id if cedar and not problem else None,
                    "control_pre_admission",
                    bindings,
                    (
                        "The caller supplies independent, attributable proposal data and a complete typed snapshot.",
                    ),
                    (
                        "No authentication, freshness guarantee or atomic effect commit is established.",
                    ),
                    problem,
                )
            )
        if problem:
            gaps.append(Gap(rule.id, "UNSUPPORTED_MANDATORY_RULE", problem))
        for requirement in rule.requirements:
            detail = (
                f"Requirement {requirement.id!r} has only a v0.1 description. Migrate it to a typed v0.2 payload."
                if requirement.payload is None
                else f"Requirement {requirement.id!r} needs an admission provider for {requirement.kind}."
            )
            gaps.append(
                Gap(
                    rule.id,
                    "LEGACY_REQUIREMENT"
                    if requirement.payload is None
                    else "UNSUPPORTED_REQUIREMENT",
                    detail,
                )
            )
            for capability in _REQUIREMENT_CAPABILITIES[requirement.kind]:
                assignments.append(
                    Assignment(
                        rule.id,
                        capability,
                        None,
                        "execution_admission",
                        _requirement_bindings(requirement),
                        gap=detail,
                        requirement=requirement.id,
                    )
                )
    for obligation in spec.obligations:
        detail = "The harness can project this duty. Durable tracking and deadlines need an operational provider."
        gaps.append(Gap(obligation.id, "UNSUPPORTED_OBLIGATION", detail))
        for capability in (
            Capability.TEMPORAL_CONSTRAINTS,
            Capability.DURABLE_OBLIGATION_TRACKING,
        ):
            assignments.append(
                Assignment(
                    obligation.id,
                    capability,
                    None,
                    "committed_effect_trace",
                    ("committed_event", "clock", "attributed_fulfillment"),
                    gap=detail,
                )
            )
    rules: tuple[MandatoryRule | Tenet | Obligation, ...] = (
        *mandatory,
        *spec.tenets,
        *spec.obligations,
    )
    for source_rule in rules:
        problem = (
            None
            if harness and spec.agent_disclosure != "restricted"
            else "The harness projection is unavailable or restricted."
        )
        assignments.append(
            Assignment(
                source_rule.id,
                Capability.STRUCTURED_PREFERENCE
                if isinstance(source_rule, Tenet) and source_rule.patterns
                else Capability.GOVERNANCE_GUIDANCE,
                harness.id if harness and not problem else None,
                "agent_deliberation",
                ("source.nir", "snapshot"),
                ("The SDK uses the reference evaluator.",),
                ("Guidance establishes no authority at the effect boundary.",),
                problem,
            )
        )
    return CoveragePlan(
        providers, cedar, harness, analyses, tuple(assignments), tuple(gaps)
    )
