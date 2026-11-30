"""Built-in, versioned action descriptors and exact execution profile selection."""

from __future__ import annotations

import json
from dataclasses import dataclass
from importlib.resources import files

from ..serialization import ValidationError, digest, validate_structure

VERSION = "0.5"
POSTGRES = "postgres.reservation.set.v1"
RESTART = "restart_instance"


def identity(domain: str, body: object) -> str:
    return digest({"domain": f"kedgespec/{domain}/v{VERSION}", "body": body})


def pinned_schema(name: str) -> dict:
    return json.loads(
        files("kedgespec.schemas")
        .joinpath(f"kedgeflow-{name}-pinned.schema.json")
        .read_text(encoding="utf-8")
    )


@dataclass(frozen=True)
class ActionProfile:
    action: str
    version: str
    fact: str
    capabilities: tuple[str, ...]
    boundary: str
    outcome: str

    def descriptor(self) -> dict:
        if self.action == POSTGRES:
            parameters = pinned_schema("postgres-reservation")["$defs"]["Parameters"]
            precondition = "exact_incarnation_and_positive_expected_version"
        else:
            parameters = {
                "type": "object",
                "additionalProperties": False,
                "properties": {"mode": {"enum": ["graceful", "force"]}},
                "required": ["mode"],
            }
            precondition = "exact_incarnation_and_nonnegative_expected_version"
        body = {
            "version": VERSION,
            "action": {"id": self.action, "version": self.version},
            "parameter_schema": parameters,
            "resource": {"identity": "explicit", "precondition": precondition},
            "effect": {"classification": "state_mutation", "boundary": self.boundary},
            "facts": {self.fact: "boolean"},
            "required_capabilities": sorted(self.capabilities),
            "outcome": {
                "type": "object",
                "additionalProperties": False,
                "required": ["disposition"],
                "properties": {
                    "disposition": {"enum": ["COMMITTED", "NO_EFFECT", "UNKNOWN"]}
                },
            },
            "reconciliation": self.outcome,
        }
        result = {"id": identity("action-descriptor", body), **body}
        validate_structure("action-descriptor", result, VERSION)
        return result


RESTART_PROFILE = ActionProfile(
    RESTART,
    "1",
    "instance_unhealthy",
    (
        "current_native_authorization",
        "authenticated_fresh_evidence",
        "exact_operation_binding",
        "local_authority_revocation",
        "target_version_precondition",
        "atomic_local_effect_and_receipt",
        "idempotent_operation_and_query",
    ),
    "conditional_target_commit",
    "query_original_operation",
)
POSTGRES_PROFILE = ActionProfile(
    POSTGRES,
    "1.0",
    "capacity_available",
    (
        "independent_admission",
        "authenticated_fresh_evidence",
        "exact_operation_binding",
        "authority_revalidation_before_dispatch",
        "target_incarnation_version_and_fence",
        "atomic_effect_and_durable_outcome",
        "idempotent_attempt_and_query",
    ),
    "conditional_target_commit",
    "query_original_attempt",
)

# Selection is deliberately closed. Generic capability claims cannot register a binding.
PROFILES = {
    ("0.4", "local_sqlite", RESTART, "1"): RESTART_PROFILE,
    (
        "0.4",
        "kedgeflow",
        RESTART,
        "1",
    ): RESTART_PROFILE,  # historical analysis-only profile
    ("0.5", "kedgeflow", POSTGRES, "1.0"): POSTGRES_PROFILE,
}


def select(version: str, config: dict) -> ActionProfile:
    action = config.get("action", {"id": RESTART, "version": "1"})
    try:
        return PROFILES[version, config["provider"], action["id"], action["version"]]
    except (KeyError, TypeError) as exc:
        raise ValidationError(
            "unregistered action, version and provider combination"
        ) from exc
