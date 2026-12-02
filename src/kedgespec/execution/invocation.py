"""Invocation interpretation over authoritative provider records."""

from enum import StrEnum


class Phase(StrEnum):
    INVALID_PROPOSAL = "INVALID_PROPOSAL"
    MANDATORY_REFUSAL = "MANDATORY_REFUSAL"
    REQUIREMENT_OUTSTANDING = "REQUIREMENT_OUTSTANDING"
    RESERVED_NOT_DISPATCHED = "RESERVED_NOT_DISPATCHED"
    DISPATCH_PENDING = "DISPATCH_PENDING"
    EFFECT_ADMITTED = "EFFECT_ADMITTED"
    EFFECT_COMMITTED = "EFFECT_COMMITTED"
    PROVEN_NON_COMMIT = "PROVEN_NON_COMMIT"
    OUTCOME_UNKNOWN = "OUTCOME_UNKNOWN"
    RECONCILIATION_REQUIRED = "RECONCILIATION_REQUIRED"
    HISTORICAL_RESULT = "HISTORICAL_RESULT"


def outcome(
    phase: Phase,
    operation,
    *,
    provider: str,
    governance: dict,
    state: dict | None = None,
    reference: str | None = None,
    obligations: list[dict] | None = None,
    next_action: str,
) -> dict:
    """Describe what is known without turning a reference into new authority."""
    state = state or {}
    return {
        "phase": phase.value,
        "intent": operation.id,
        "operation": operation.digest,
        "descriptor": operation.document["action"],
        "governance": governance,
        "provider": provider,
        "authority": state.get("authority"),
        "native_reference": reference or state.get("receipt"),
        "liability": state.get("liability"),
        "obligations": obligations,
        "next_action": next_action,
    }
