"""Versioned capability declarations, dependency coverage, and test providers."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Protocol

from .case import Case
from .judgments import Judgment
from .nir import Governance, HardModality, HardPolicy, Mandate, RequirementKind
from .serialization import ValidationError, check_json, validate_structure


class Capability(StrEnum):
    STATELESS_AUTHORIZATION = "stateless_authorization"
    EXPLICIT_PROHIBITION = "explicit_prohibition"
    STRUCTURED_PREFERENCE = "structured_preference"
    TEMPORAL_CONSTRAINTS = "temporal_constraints"
    COORDINATED_ADDITIVE_BUDGETS = "coordinated_additive_budgets"
    DURABLE_OBLIGATION_TRACKING = "durable_obligation_tracking"
    EVIDENCE_VALIDATION = "evidence_validation"
    REVOCABLE_AUTHORITY = "revocable_authority"
    TARGET_SIDE_EFFECT_ADMISSION = "target_side_effect_admission"
    STRUCTURED_JUSTIFICATION = "structured_justification"
    FRESH_EVIDENCE_AT_ADMISSION = "fresh_evidence_at_admission"
    APPROVAL_AT_ADMISSION = "approval_at_admission"
    GOVERNANCE_GUIDANCE = "governance_guidance"


@dataclass(frozen=True)
class Support:
    assumptions: tuple[str, ...]
    dependencies: tuple[Capability, ...]
    limitations: tuple[str, ...]


@dataclass(frozen=True)
class ProviderManifest:
    id: str
    implementation_version: str
    capabilities: Mapping[Capability, Support]
    version: str = "0.1"


def load_manifest(document: dict) -> ProviderManifest:
    check_json(document)
    version = document.get("version", "0.1") if isinstance(document, dict) else "0.1"
    validate_structure("provider", document, version)
    return ProviderManifest(
        document["id"],
        document["implementation_version"],
        MappingProxyType(
            {
                Capability(name): Support(
                    tuple(item["assumptions"]),
                    tuple(Capability(dep) for dep in item["dependencies"]),
                    tuple(item["limitations"]),
                )
                for name, item in document["capabilities"].items()
            }
        ),
        version,
    )


class Provider(Protocol):
    @property
    def manifest(self) -> ProviderManifest: ...

    def probe(
        self, capability: Capability, spec: Governance, case: Case
    ) -> tuple[Judgment, ...]:
        """Produce typed judgments for a conformance case or raise UnsupportedCapability."""
        ...


class UnsupportedCapability(ValueError):
    """This provider has no behavior for the requested capability."""


Probe = Callable[[Governance, Case], tuple[Judgment, ...]]


@dataclass(frozen=True)
class MockProvider:
    manifest: ProviderManifest
    handlers: Mapping[Capability, Probe]

    def probe(
        self, capability: Capability, spec: Governance, case: Case
    ) -> tuple[Judgment, ...]:
        if (
            capability not in self.manifest.capabilities
            or capability not in self.handlers
        ):
            raise UnsupportedCapability(
                f"{self.manifest.id} has no probe for {capability}"
            )
        return self.handlers[capability](spec, case)


_REQUIREMENT_CAPABILITIES = {
    RequirementKind.RESERVATION: Capability.COORDINATED_ADDITIVE_BUDGETS,
    RequirementKind.APPROVAL: Capability.TARGET_SIDE_EFFECT_ADMISSION,
    RequirementKind.FRESH_EVIDENCE: Capability.EVIDENCE_VALIDATION,
    RequirementKind.TARGET_PRECONDITION: Capability.TARGET_SIDE_EFFECT_ADMISSION,
}


def mandatory_capabilities(spec: Governance) -> frozenset[Capability]:
    required = {
        Capability.STATELESS_AUTHORIZATION,
        Capability.EVIDENCE_VALIDATION,
        Capability.STRUCTURED_JUSTIFICATION,
    }
    if any(rule.modality is HardModality.MUST_NOT for rule in spec.hard_policies) or (
        spec.version == "0.2" and spec.hard_policies
    ):
        required.add(Capability.EXPLICIT_PROHIBITION)
    if spec.obligations:
        required.update(
            {Capability.TEMPORAL_CONSTRAINTS, Capability.DURABLE_OBLIGATION_TRACKING}
        )
    rules: tuple[Mandate | HardPolicy, ...] = (*spec.mandates, *spec.hard_policies)
    for rule in rules:
        for item in rule.requirements:
            required.add(_REQUIREMENT_CAPABILITIES[item.kind])
            if item.payload is not None and item.kind is RequirementKind.FRESH_EVIDENCE:
                required.add(Capability.FRESH_EVIDENCE_AT_ADMISSION)
            if item.payload is not None and item.kind is RequirementKind.APPROVAL:
                required.add(Capability.APPROVAL_AT_ADMISSION)
    return frozenset(required)


@dataclass(frozen=True)
class Coverage:
    covered: Mapping[Capability, tuple[str, ...]]
    missing: tuple[Capability, ...]


def check_coverage(
    required: Iterable[Capability], manifests: Iterable[ProviderManifest]
) -> Coverage:
    """Check declared coverage and dependencies at the least fixed point."""
    providers = tuple(manifests)
    if len({item.id for item in providers}) != len(providers):
        raise ValidationError("provider IDs must be unique within a configuration")
    if any(item.version not in {"0.1", "0.2"} for item in providers):
        raise ValidationError("unsupported provider manifest version")
    supported: dict[Capability, set[str]] = {}
    while True:
        additions = [
            (capability, provider.id)
            for provider in providers
            for capability, support in provider.capabilities.items()
            if provider.id not in supported.get(capability, set())
            and all(dependency in supported for dependency in support.dependencies)
        ]
        if not additions:
            break
        for capability, identifier in additions:
            supported.setdefault(capability, set()).add(identifier)
    requested = set(required)
    return Coverage(
        MappingProxyType(
            {
                capability: tuple(sorted(supported[capability]))
                for capability in sorted(requested.intersection(supported))
            }
        ),
        tuple(sorted(requested.difference(supported))),
    )
