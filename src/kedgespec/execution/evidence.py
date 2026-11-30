"""Authenticated health observations for the bounded local reference profile."""

import hmac
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from ..serialization import (
    ValidationError,
    canonical_json,
    check_json,
    validate_structure,
)
from .contracts import FACT, VERSION, identity
from .operations import Operation


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


def timestamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValidationError(
            "the admission clock must supply a timezone-aware instant"
        )
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


class EvidenceError(ValidationError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class TrustedIssuer:
    profile: str
    key: bytes

    def __post_init__(self) -> None:
        if len(self.key) < 32:
            raise ValidationError(
                "local evidence issuers require at least 32 bytes of key material"
            )


@dataclass(frozen=True)
class VerifiedEvidence:
    id: str
    record: dict
    authenticated_source: str
    received_at: str


class EvidenceVerifier(Protocol):
    def verify(
        self,
        envelope: dict,
        operation: Operation,
        *,
        profile: str,
        now: datetime,
        revoked: Collection[str],
    ) -> VerifiedEvidence: ...


def _signature(payload: dict, key: bytes) -> str:
    message = b"KedgeSpec/authenticated-evidence/v0.4\0" + canonical_json(
        payload
    ).encode("utf-8")
    return hmac.digest(key, message, "sha256").hex()


def attest(
    operation: Operation,
    issuer: str,
    trust: TrustedIssuer,
    *,
    value: bool,
    observed_at: datetime,
    expires_at: datetime,
) -> dict:
    """Test issuer API. The configured key is held outside agent input."""
    payload = {
        "version": VERSION,
        "schema": "restart-health/v1",
        "issuer": issuer,
        "source_profile": trust.profile,
        "fact": FACT,
        "value": value,
        "resource": dict(operation.document["resource"]),
        "operation": operation.digest,
        "observed_at": timestamp(observed_at),
        "expires_at": timestamp(expires_at),
    }
    return {**payload, "signature": _signature(payload, trust.key)}


class HmacEvidenceVerifier:
    def __init__(self, issuers: Mapping[str, TrustedIssuer]):
        self._issuers = dict(issuers)

    def verify(
        self,
        envelope: dict,
        operation: Operation,
        *,
        profile: str,
        now: datetime,
        revoked: Collection[str],
    ) -> VerifiedEvidence:
        try:
            check_json(envelope)
            validate_structure("authenticated-evidence", envelope, VERSION)
            if type(envelope["resource"]["state_version"]) is not int:
                raise ValidationError("evidence state version must be a JSON integer")
        except ValidationError as exc:
            raise EvidenceError("INVALID_EVIDENCE_SCHEMA", str(exc)) from exc
        issuer = envelope["issuer"]
        trust = self._issuers.get(issuer)
        if trust is None:
            raise EvidenceError(
                "UNKNOWN_EVIDENCE_ISSUER", "the evidence issuer is not enrolled"
            )
        if issuer in revoked:
            raise EvidenceError(
                "EVIDENCE_ISSUER_REVOKED", "the evidence issuer has been revoked"
            )
        payload = {
            name: value for name, value in envelope.items() if name != "signature"
        }
        if not hmac.compare_digest(
            envelope["signature"], _signature(payload, trust.key)
        ):
            raise EvidenceError(
                "INVALID_EVIDENCE_AUTHENTICATION",
                "the evidence authenticator does not match",
            )
        if envelope["source_profile"] != profile or trust.profile != profile:
            raise EvidenceError(
                "EVIDENCE_PROFILE_MISMATCH",
                "the authenticated issuer is not authorized for this profile",
            )
        if (
            envelope["resource"] != operation.document["resource"]
            or envelope["operation"] != operation.digest
        ):
            raise EvidenceError(
                "EVIDENCE_BINDING_MISMATCH",
                "the observation is bound to a different operation or resource version",
            )
        observed, expiry = (
            datetime.fromisoformat(envelope[key])
            for key in ("observed_at", "expires_at")
        )
        if observed > now:
            raise EvidenceError(
                "FUTURE_EVIDENCE", "the observation is later than the admission clock"
            )
        if now >= expiry or expiry <= observed:
            raise EvidenceError(
                "EVIDENCE_EXPIRED", "the observation's validity interval has closed"
            )
        return VerifiedEvidence(
            identity("authenticated-evidence", envelope),
            dict(envelope),
            issuer,
            timestamp(now),
        )


def check_freshness(evidence: VerifiedEvidence, now: datetime, seconds: int) -> None:
    elapsed = now - datetime.fromisoformat(evidence.record["observed_at"])
    micros = (elapsed.days * 86400 + elapsed.seconds) * 1_000_000 + elapsed.microseconds
    if micros > seconds * 1_000_000:
        raise EvidenceError(
            "EVIDENCE_TOO_OLD",
            f"authenticated health exceeds the {seconds}-second maximum age",
        )


def freshness_expiry(
    observed_at: str, maximum_age_seconds: int, signed_expiry: datetime
) -> datetime:
    """Return the first invalid clock tick, preserving the inclusive age boundary."""
    observed = datetime.fromisoformat(observed_at)
    span = signed_expiry - observed
    micros = (span.days * 86400 + span.seconds) * 1_000_000 + span.microseconds
    maximum = maximum_age_seconds * 1_000_000
    if micros <= maximum:
        return signed_expiry
    return observed + timedelta(seconds=maximum_age_seconds, microseconds=1)
