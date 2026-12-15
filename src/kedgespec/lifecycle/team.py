"""Role-separated Ed25519 deployment evidence. No runtime authorization."""

from datetime import UTC, datetime
from time import time_ns

from ..serialization import ValidationError, canonical_json, digest, read_document
from .records import record


def now_ms():
    return time_ns() // 1_000_000


def crypto():
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PrivateKey,
            Ed25519PublicKey,
        )
    except ImportError as exc:
        raise ValidationError("install kedgespec[team] for signed approvals") from exc
    return Ed25519PrivateKey, Ed25519PublicKey, InvalidSignature


def message(body):
    return b"kedgespec/team-approval/v1\x00" + canonical_json(body).encode()


def sign(key, actor, role, environment, subject, *, issued, expires):
    private, _, _ = crypto()
    body = {
        "actor": actor,
        "role": role,
        "environment": environment,
        "subject": subject,
        "issued_ms": issued,
        "expires_ms": expires,
    }
    return {
        "claims": body,
        "signature": private.from_private_bytes(key).sign(message(body)).hex(),
    }


def verify(trust, proofs, roles, environment, subject, now):
    _, public, invalid = crypto()
    seen = set()
    keys = set()
    by_role = {}
    try:
        if not isinstance(proofs, list) or len(proofs) != len(roles):
            raise ValidationError("require one signature per named role")
        for proof in proofs:
            claims = proof["claims"]
            actor = claims["actor"]
            role = claims["role"]
            key = trust["keys"][actor]
            raw = bytes.fromhex(key["public"])
            start, end = claims["issued_ms"], claims["expires_ms"]
            if (
                set(proof) != {"claims", "signature"}
                or set(claims)
                != {
                    "actor",
                    "role",
                    "environment",
                    "subject",
                    "issued_ms",
                    "expires_ms",
                }
                or not actor
                or actor in seen
                or raw in keys
                or not isinstance(trust["revoked"], list)
                or actor in trust["revoked"]
                or role not in roles
                or role != key["role"]
                or role in by_role
                or not isinstance(key["environments"], list)
                or environment not in key["environments"]
                or environment != claims["environment"]
                or subject != claims["subject"]
                or type(start) is not int
                or type(end) is not int
                or not start <= now < end
                or end - start > 3600000
            ):
                raise ValidationError(
                    "untrusted, expired or incorrectly scoped deployment signature"
                )
            public.from_public_bytes(raw).verify(
                bytes.fromhex(proof["signature"]), message(claims)
            )
            seen.add(actor)
            keys.add(raw)
            by_role[role] = actor
    except (KeyError, TypeError, ValueError, invalid) as exc:
        raise ValidationError("invalid signed deployment evidence") from exc
    return by_role


def _independent_recovery(trust, actor, original):
    """Compare against historical signatures even after an actor or key rotation."""
    _, public, invalid = crypto()
    key = public.from_public_bytes(bytes.fromhex(trust["keys"][actor]["public"]))
    if actor in original["actors"].values():
        raise ValidationError("independent recovery role required")
    for proof in original["proofs"]:
        try:
            key.verify(bytes.fromhex(proof["signature"]), message(proof["claims"]))
        except invalid:
            continue
        raise ValidationError("recovery key signed the original deployment")


class TeamApproval:
    mechanism = "ed25519_team"

    def __init__(self, trust, proofs, *, clock=now_ms):
        self.trust = trust
        self.proofs = proofs
        self.clock = clock

    def authorize(self, environment, subject, roles, *, independent_of=None):
        trust = read_document(self.trust)
        actors = verify(trust, self.proofs, roles, environment, subject, self.clock())
        if independent_of is not None:
            _independent_recovery(trust, actors["recovery"], independent_of)
        return {"actors": actors, "trust": digest(trust), "proofs": self.proofs}

    def verify(self, workspace, plan):
        if plan["workspace"] != workspace.identity or plan["id"] != digest(
            {k: v for k, v in plan.items() if k != "id"}
        ):
            raise ValidationError("deployment subject mismatch")
        result = self.authorize(
            workspace.config["environment"],
            plan["id"],
            ("author", "reviewer", "deployer"),
        )
        receipt = record(
            workspace,
            "PLAN_APPROVED",
            plan.get("generation", plan.get("expected_generation")),
            plan=plan,
            artifacts=(plan["compilation"],),
            issuer=result["actors"]["reviewer"],
            detail={"mechanism": self.mechanism, **result},
            assurance="AUTHENTICATED_REVIEW",
        )
        # A second verification of the same evidence has exactly the same identity.
        issued = max(row["claims"]["issued_ms"] for row in self.proofs)
        receipt["at"] = (
            datetime.fromtimestamp(issued / 1000, UTC)
            .isoformat()
            .replace("+00:00", "Z")
        )
        receipt["id"] = digest({k: v for k, v in receipt.items() if k != "id"})
        return receipt
