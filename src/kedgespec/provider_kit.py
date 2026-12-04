"""Installed provider contracts and independent, explicitly executed scenario gates."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from typing import Protocol

from .serialization import ValidationError, digest

CATEGORIES = frozenset(
    {
        "harness",
        "authorization",
        "effect",
        "evidence",
        "budget",
        "obligation",
        "reasoning",
    }
)
REQUIRED = {
    "authorization": (
        "default_deny",
        "prohibition",
        "selector",
        "predicate",
        "missing_evidence",
        "tenet_non_interference",
        "provenance",
        "determinism",
        "provider_lifecycle",
        "evaluation_failure",
    ),
    "effect": (
        "operation_binding",
        "authority_boundary",
        "evidence_verification",
        "revocation",
        "admission",
        "idempotency",
        "reconciliation",
        "receipt",
    ),
    "budget": ("concurrent_reservation", "commit", "release", "unknown", "invariant"),
    "obligation": (
        "durable_trigger",
        "deadline",
        "duplicate_delivery",
        "recovery",
        "fulfillment",
    ),
    "evidence": ("provenance", "binding", "expiry", "revocation"),
    "harness": (
        "guidance",
        "requirements",
        "tenet_non_interference",
        "independent_admission",
    ),
    "reasoning": ("identity", "disclosure", "provenance", "delivery_failure"),
}


@dataclass(frozen=True)
class Manifest:
    id: str
    version: str
    category: str
    semantic_profiles: tuple[str, ...]
    capabilities: tuple[str, ...]
    input_schema: str
    output_schema: str
    action_descriptors: tuple[str, ...]
    trust: tuple[str, ...]
    boundary: str
    judgment_mapping: str

    def document(self) -> dict:
        if self.category not in CATEGORIES or not all(
            (
                self.id,
                self.version,
                self.trust,
                self.semantic_profiles,
                self.input_schema,
                self.output_schema,
                self.boundary,
                self.judgment_mapping,
            )
        ):
            raise ValidationError("invalid installed provider contract")
        body = {
            key: list(value) if isinstance(value, tuple) else value
            for key, value in asdict(self).items()
        }
        return {**body, "contract": digest(body)}


class AuthorizationProvider(Protocol):
    manifest: Manifest

    def compile(self, governance: dict): ...
    def prepare(self, compiled): ...
    def authorize(self, artifact, proposal): ...


def conformance(
    manifest: Manifest, scenarios: Mapping[str, Callable[[], bool]]
) -> dict:
    """Execute required independent tests. Missing or false cases fail the gate."""
    identity = manifest.document()
    results: list[dict] = []
    for name in REQUIRED[manifest.category]:
        run = scenarios.get(name)
        if run is None:
            results.append({"scenario": name, "status": "SKIPPED"})
            continue
        try:
            status = "PASSED" if run() is True else "FAILED"
            detail = None
        except (AssertionError, ValueError, RuntimeError, OSError) as exc:
            status, detail = "FAILED", str(exc)
        results.append({"scenario": name, "status": status, "detail": detail})
    return {
        "provider": identity,
        "results": results,
        "status": "QUALIFIED_FOR_TESTED_PROFILE"
        if all(r["status"] == "PASSED" for r in results)
        else "UNQUALIFIED",
        "scope": "executed caller-supplied conformance scenarios",
    }


def catalog() -> list[dict]:
    """Report installed built-ins and explicit integration profiles."""
    from .adapters.kedgeflow.m22 import catalog as external_catalog
    from .adapters.langgraph import MANIFEST as langgraph
    from .adapters.opa import MANIFEST as opa
    from .compiler.coverage import PROFILES

    return [
        *(
            {
                "id": name,
                "version": version,
                "boundary": boundary,
                "bindings": bindings,
                "qualification": "REFERENCE_PROFILE",
            }
            for name, (version, boundary, bindings) in sorted(PROFILES.items())
        ),
        {
            "id": "local_sqlite",
            "version": "0.6",
            "category": "effect/budget/obligation",
            "qualification": "LOCAL_REFERENCE",
        },
        {
            "id": "kedgeflow",
            "version": "KF-POSTGRES-LEAF-0.1-draft",
            "category": "effect",
            "qualification": "OBSERVED_DISPOSABLE_FIXTURE",
        },
        external_catalog(),
        {**opa.document(), "qualification": "RUN_NATIVE_CONFORMANCE"},
        {**langgraph.document(), "qualification": "RUN_NATIVE_CONFORMANCE"},
    ]
