"""Consume the pinned PostgreSQL profile over enrolled observation transports."""

import json
import re
import sqlite3
from contextlib import closing
from functools import lru_cache

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from ...execution.portable import COMPOSITION
from ...execution.portable_operations import validate_operation
from ...execution.profiles import identity, pinned_schema
from ...lifecycle.external import verify_observation
from ...serialization import ValidationError, canonical_json
from .reservation import DISTRIBUTED_PROFILE, REGISTRATION


def _profile(compiled):
    if not compiled.external_compatible or COMPOSITION not in compiled.artifacts:
        raise ValidationError("external composition requires a covered compilation")
    return (
        json.loads(compiled.artifacts[COMPOSITION]),
        json.loads(compiled.artifacts[REGISTRATION]),
        compiled.manifest["execution"]["configuration"]["target_audience"],
    )


def authority_publication(compiled, publication_id):
    _, registration, target = _profile(compiled)
    if not isinstance(publication_id, str) or not re.fullmatch(
        "[0-9a-f]{64}", publication_id
    ):
        raise ValidationError("expected an exact provider publication ID")
    scope = registration["scope"]
    return {
        "profile": DISTRIBUTED_PROFILE,
        "id": publication_id,
        "tenant": scope["tenant"],
        "conflict_domain": scope["conflict_domain"],
        "resource": scope["resource"],
        "target": target,
        "authority": {
            "ownership_epoch": scope["ownership_epoch"],
            "policy": registration["policy"],
        },
    }


def observe_authority(
    compiled, publication_id, installation, read_target, *, gateway=None, now_ms
):
    """Compare authenticated gateway and target reads with the approved installs."""
    composition, registration, _ = _profile(compiled)
    desired = authority_publication(compiled, publication_id)
    control_state = "UNRESOLVED"
    if gateway is not None:
        payload = gateway.get("installation_payload")
        if payload is not None:
            installed = payload["registration"]
            if (
                installed["tenant"] == desired["tenant"]
                and installed["scope"]["conflict_domain"] == desired["conflict_domain"]
                and installed["scope"]["resource"] == desired["resource"]
                and installed["policy"] == registration["policy"]
                and installed["ownership_epoch"]
                == desired["authority"]["ownership_epoch"]
                and installed["obligation_manifest_digest"]
                == registration["policy_definition"]["obligation_manifest_digest"]
            ):
                control_state, _ = verify_observation(
                    {"installation_digest": installation}, gateway, now_ms=now_ms
                )
    try:
        observed = read_target(desired["tenant"], desired["resource"]["id"])
    except OSError:
        observed = None
    exact = (
        observed is not None
        and observed.get("request") == desired
        and observed.get("status") == "installed"
        and type(observed.get("target_time_ms")) is int
        and observed["target_time_ms"] > 0
    )
    return {
        "desired_governance": composition["governance"],
        "gateway": control_state,
        "desired_installation": installation,
        "target_projection": observed,
        "revocation": "EFFECTIVE_AT_TARGET" if exact else "PENDING_OR_UNOBSERVED",
        "adoption": "SCOPED_ADOPTION_OBSERVED"
        if exact and control_state == "OBSERVED_ADOPTION"
        else "PARTIAL_ADOPTION"
        if exact or control_state == "OBSERVED_ADOPTION"
        else "UNRESOLVED",
    }


@lru_cache
def _event_validator():
    native_receipt = pinned_schema("postgres-reservation")
    schema = pinned_schema("postgres-effect-event")
    registry = Registry().with_resource(
        native_receipt["$id"], Resource.from_contents(native_receipt)
    )
    return Draft202012Validator(schema, registry=registry)


class EffectJournal:
    """Durable exact-operation liability and effect-derived duties in one consumer store.

    The caller enrolls the native event, query and acknowledgment transports and
    supplies the result of the pinned native lineage verifier. This journal does
    not issue grants or authorize dispatch, capacity release or reissue.
    """

    def __init__(self, path):
        self.path = path
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS external_operation (
                    operation TEXT PRIMARY KEY, proposal TEXT UNIQUE NOT NULL,
                    publication TEXT NOT NULL, slot TEXT UNIQUE NOT NULL,
                    event_id TEXT UNIQUE, effect TEXT
                );
                CREATE TABLE IF NOT EXISTS external_duty (
                    id TEXT PRIMARY KEY, operation TEXT NOT NULL, record TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS external_resolution (
                    operation TEXT PRIMARY KEY, disposition TEXT NOT NULL, evidence TEXT NOT NULL
                );
            """)

    def retain(self, compiled, operation, proposal, publication):
        """Retain possibly dispatched liability before sending the original operation."""
        _, registration, target = _profile(compiled)
        op = validate_operation(compiled, operation)
        authority_publication(compiled, publication)
        if not isinstance(proposal, str) or not re.fullmatch("[0-9a-f]{64}", proposal):
            raise ValidationError("expected the original native proposal digest")
        slot = identity(
            "external-reservation-slot",
            {
                "tenant": registration["scope"]["tenant"],
                "target": target,
                "resource": op["resource"],
            },
        )
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute(
                "SELECT operation, proposal, publication, slot FROM external_operation WHERE operation=? OR proposal=? OR slot=?",
                (op["digest"], proposal, slot),
            ).fetchall()
            binding = (op["digest"], proposal, publication, slot)
            if any(
                (*binding[:3], f"{state}:{op['digest']}") in prior
                for state in ("terminal", "committed")
            ):
                return
            if not prior:
                db.execute(
                    "INSERT INTO external_operation VALUES (?,?,?,?,NULL,NULL)", binding
                )
            elif prior != [binding]:
                raise ValidationError(
                    "original operation and provider publication are already bound"
                )

    def status(self, operation):
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute(
                """SELECT o.effect,r.disposition,r.evidence FROM external_operation o
                   LEFT JOIN external_resolution r USING(operation) WHERE o.operation=?""",
                (operation,),
            ).fetchone()
        if row is None:
            return {"state": "UNTRACKED"}
        if row[0] is None:
            if row[1] is not None:
                return {
                    "state": "TERMINAL_NON_COMMIT"
                    if row[1] == "TERMINAL_NON_COMMIT"
                    else "HISTORICAL_COMMIT_AWAITING_DELIVERY",
                    **json.loads(row[2]),
                }
            return {"state": "UNKNOWN_LIABILITY_RETAINED"}
        return {"state": "COMMITTED", **json.loads(row[0])}

    def recover(self, original, reader, original_reader, *, resolver=None):
        """Persist a target-confirmed disposition without advancing the event cursor."""
        from .native import outcome

        value = original.value
        operation = value["operation"]["digest"]
        proposal = value["context"]["proposal_digest"]
        result = outcome(original, reader, original_reader, resolver=resolver)
        if result["disposition"] == "UNKNOWN":
            return self.status(operation)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            saved = db.execute(
                "SELECT proposal,effect FROM external_operation WHERE operation=?",
                (operation,),
            ).fetchone()
            if saved is None or saved[0] != proposal:
                raise ValidationError(
                    "recovery has no matching retained original operation"
                )
            if saved[1]:
                previous = json.loads(saved[1])["delivery"]["event"]["native_receipt"]
                if (
                    result["disposition"] != "COMMITTED"
                    or result["receipt"] != previous
                ):
                    raise ValidationError(
                        "resolution conflicts with the retained historical effect"
                    )
            prior = db.execute(
                "SELECT disposition,evidence FROM external_resolution WHERE operation=?",
                (operation,),
            ).fetchone()
            if prior:
                evidence = json.loads(prior[1])
                if prior[0] != result["disposition"] or (
                    prior[0] == "TERMINAL_NON_COMMIT"
                    and evidence["proof"] != result["proof"]
                    or prior[0] == "COMMITTED"
                    and evidence["receipt"] != result["receipt"]
                ):
                    raise ValidationError("conflicting native original resolution")
            db.execute(
                """INSERT INTO external_resolution VALUES (?,?,?)
                   ON CONFLICT(operation) DO UPDATE SET evidence=excluded.evidence""",
                (operation, result["disposition"], canonical_json(result)),
            )
            if result["disposition"] == "TERMINAL_NON_COMMIT":
                db.execute(
                    "UPDATE external_operation SET slot=? WHERE operation=?",
                    (f"terminal:{operation}", operation),
                )
        return self.status(operation)

    def duties(self, operation):
        with closing(sqlite3.connect(self.path)) as db:
            return [
                json.loads(row[0])
                for row in db.execute(
                    "SELECT record FROM external_duty WHERE operation=? ORDER BY id",
                    (operation,),
                )
            ]

    def consume(
        self, compiled, operation, delivery, verified_history, lookup, acknowledge
    ):
        """Match the original query and retained native lineage before committing duties."""
        composition, registration, target = _profile(compiled)
        op = validate_operation(compiled, operation)
        if (
            not isinstance(delivery, dict)
            or set(delivery) != {"position", "event"}
            or type(delivery["position"]) is not int
            or not 1 <= delivery["position"] < 2**53
        ):
            raise ValidationError("invalid native effect delivery")
        if not _event_validator().is_valid(delivery["event"]):
            raise ValidationError("invalid native effect event")
        event = delivery["event"]
        receipt = event["native_receipt"]
        request = receipt["request"]
        scope = registration["scope"]
        expected = authority_publication(compiled, event["authority_publication"])
        native = verified_history.get("native_execution", {})
        if (
            verified_history.get("operation") != op["digest"]
            or verified_history.get("contract") != op["contract"]
            or verified_history.get("policy") != registration["policy"]
            or any(
                native.get(key) != value
                for key, value in {
                    "upstream_commit": registration["upstream_commit"],
                    "status": "committed",
                    "proposal": event["operation"],
                    "grant": event["grant_digest"],
                    "root": event["root_id"],
                    "attempt": event["attempt_id"],
                }.items()
            )
            or not native.get("witnesses")
            or event["target"] != target
            or event["authority"] != expected["authority"]
            or event["action_descriptor"] != scope["action"]
            or event["resource"] != scope["resource"]
            or event["disposition"] != "committed"
            or receipt["status"] != "committed"
            or receipt["post_version"] != op["resource"]["expected_version"] + 1
            or any(
                request[key] != value
                for key, value in {
                    "tenant": event["tenant"],
                    "attempt_id": event["attempt_id"],
                    "root_id": event["root_id"],
                    "grant_digest": event["grant_digest"],
                    "conflict_domain": scope["conflict_domain"],
                    "resource": scope["resource"],
                    "expected_version": op["resource"]["expected_version"],
                    "reservation": op["parameters"]["reservation"],
                    "action": scope["action"]["id"],
                }.items()
            )
            or event["tenant"] != scope["tenant"]
        ):
            raise ValidationError(
                "effect differs from original operation and verified provider identities"
            )
        if lookup(event["tenant"], event["attempt_id"]) != receipt:
            raise ValidationError(
                "original native receipt is missing or differs; liability remains unresolved"
            )

        encoded = canonical_json(
            {"delivery": delivery, "history": verified_history["id"]}
        )
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT proposal, publication, effect FROM external_operation WHERE operation=?",
                (op["digest"],),
            ).fetchone()
            if row is None or row[:2] != (event["operation"], expected["id"]):
                raise ValidationError(
                    "effect has no matching retained original operation"
                )
            resolved = db.execute(
                "SELECT disposition,evidence FROM external_resolution WHERE operation=?",
                (op["digest"],),
            ).fetchone()
            if resolved and (
                resolved[0] != "COMMITTED"
                or json.loads(resolved[1])["receipt"] != receipt
            ):
                raise ValidationError(
                    "effect conflicts with retained native resolution"
                )
            if row[2] is not None:
                # A later equally valid history graph may contain more observations.
                if json.loads(row[2])["delivery"] != delivery:
                    raise ValidationError("conflicting replay of a completed operation")
            else:
                db.execute(
                    "UPDATE external_operation SET event_id=?,effect=? WHERE operation=?",
                    (event["id"], encoded, op["digest"]),
                )
                if "enrollment" in composition:
                    db.execute(
                        "UPDATE external_operation SET slot=? WHERE operation=?",
                        (f"committed:{op['digest']}", op["digest"]),
                    )
                for trigger in composition["triggers"]:
                    duty = {
                        **trigger,
                        "trigger": event["id"],
                        "operation": op["digest"],
                        "occurred_at_ms": event["commit_sample_ms"],
                        "due_at_ms": event["commit_sample_ms"]
                        + trigger["deadline_seconds"] * 1000,
                    }
                    duty["id"] = identity("external-effect-duty", duty)
                    db.execute(
                        "INSERT INTO external_duty VALUES (?,?,?)",
                        (duty["id"], op["digest"], canonical_json(duty)),
                    )
        # The native cursor advances only after the downstream transaction commits.
        acknowledge(delivery["position"], event["id"])
        return self.duties(op["digest"])
