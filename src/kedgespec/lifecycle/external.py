"""Durable external adoption using KedgeFlow's authenticated control interface."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator

from ..adapters.kedgeflow import _envelope, canonical, wire_digest
from ..adapters.kedgeflow.reservation import REGISTRATION
from ..compiler.pipeline import Compilation
from ..execution.profiles import VERSION, identity, pinned_schema
from ..serialization import ValidationError, canonical_json, decode_document

PROFILE = "KF-ENFORCEMENT-CONTROL-0.1-draft"
ACK_COVERAGE = "gateway_control_checks"
SendControl = Callable[[dict], dict]
_DEFINITE_REFUSALS = {
    "control_refused",
    "forbidden",
    "invalid_record",
    "unauthenticated",
    "unsupported_profile",
}


class _NativeRefusal(ValidationError):
    def __init__(self, kind: str, code: str):
        super().__init__(f"KedgeFlow refused {kind}: {code}")
        self.kind = kind
        self.code = code


def _record(raw: str, kind: str) -> tuple[dict, str]:
    if not isinstance(raw, str) or len(raw.encode()) > 1 << 20:
        raise ValidationError("invalid signed KedgeFlow control record size")
    record = decode_document(raw.encode(), source="KedgeFlow signed control")
    if (
        not isinstance(record, dict)
        or set(record) != {"profile", "kind", "key_id", "payload", "signature"}
        or record["profile"] != PROFILE
        or record["kind"] != kind
        or not isinstance(record["payload"], dict)
        or canonical(record).decode() != raw
    ):
        raise ValidationError(f"invalid canonical KedgeFlow {kind} envelope")
    validate_native(record, definition="SignedControl")
    return record["payload"], wire_digest("enforcement-record", record)


@lru_cache
def _validator(definition: str | None) -> Draft202012Validator:
    schema = pinned_schema("enforcement-control")
    if definition:
        schema.pop("oneOf")
        schema["$ref"] = f"#/$defs/{definition}"
    return Draft202012Validator(schema)


def validate_native(value: dict, *, definition: str | None = None) -> None:
    canonical(value)
    error = next(_validator(definition).iter_errors(value), None)
    if error is not None:
        raise ValidationError(
            f"invalid native governance frame at {error.json_path}: {error.message}"
        )


def _exchange(send: SendControl, operation: str, **fields) -> dict:
    # The transport supplies mTLS and the authority's administrative OAuth/DPoP role.
    request = {
        "profile": PROFILE,
        "request_id": f"kedgespec:{uuid4().hex}",
        "operation": operation,
        **fields,
    }
    response = send(request)
    validate_native(response)
    if response["request_id"] != request["request_id"]:
        raise ValidationError(
            "KedgeFlow control response has a different request identity"
        )
    return response


def inspect(send: SendControl) -> dict:
    response = _exchange(send, "query")
    if response["operation"] != "snapshot":
        raise ValidationError(
            "KedgeFlow did not return an authenticated control snapshot"
        )
    installation, ack = response["installation"], response["acknowledgement"]
    install_payload = ack_payload = None
    if installation is not None:
        install_payload, pin = _record(installation["record"], "install")
        if (
            pin != installation["digest"]
            or type(install_payload.get("revision")) is not int
        ):
            raise ValidationError("native installation identity or revision differs")
    if ack is not None:
        ack_payload, pin = _record(ack["record"], "acknowledge")
        if (
            pin != ack["digest"]
            or not installation
            or ack_payload["installation_digest"] != installation["digest"]
        ):
            raise ValidationError(
                "native acknowledgement does not bind the observed installation"
            )
    return {
        "installation": installation,
        "acknowledgement": ack,
        "installation_payload": install_payload,
        "acknowledgement_payload": ack_payload,
    }


def prepare(compiled: Compilation, observed: dict, signed: dict[str, str]) -> dict:
    if not compiled.external_compatible:
        raise ValidationError(
            "external preparation requires verified static compatibility"
        )
    if set(signed) != {"publish_policy", "register_descriptor", "install"}:
        raise ValidationError(
            "preparation requires the three signed native control records"
        )
    desired = json.loads(compiled.artifacts[REGISTRATION])
    publication, policy_pin = _record(signed["publish_policy"], "publish_policy")
    descriptor, descriptor_pin = _record(
        signed["register_descriptor"], "register_descriptor"
    )
    install, install_pin = _record(signed["install"], "install")
    registration = install["registration"]
    wanted = desired["scope"]
    ctd = _envelope(descriptor["descriptor"], "ctd")
    ctd_payload = ctd["payload"]
    scope = registration["scope"]
    sql_guard = {
        "kind": "version_eq",
        "resource": wanted["resource"],
        "expected_version": wanted["expected_version"],
    }
    adapter = scope["adapter_contract"]
    prior = observed["installation_payload"]
    prior_revision = prior["revision"] if prior else 0
    if prior is not None:
        current_registration = prior["registration"]
        if (
            current_registration["tenant"] != registration["tenant"]
            or current_registration["scope"]["conflict_domain"]
            != scope["conflict_domain"]
            or registration["ownership_epoch"] < current_registration["ownership_epoch"]
            or registration["policy"]["epoch"] < current_registration["policy"]["epoch"]
            or (
                registration["policy"]["epoch"]
                == current_registration["policy"]["epoch"]
                and registration["policy"] != current_registration["policy"]
            )
        ):
            raise ValidationError(
                "native installation would replace incompatible authority or regress an epoch"
            )
    if (
        publication["registration"] != registration
        or descriptor["registration"] != registration
        or wire_digest("ctd", ctd) != wanted["action"]["digest"]
        or ctd_payload["action"] != wanted["action"]["id"]
        or ctd_payload["version"] != wanted["action"]["version"]
        or wire_digest("parameter-schema", ctd_payload["parameter_schema"])
        != wanted["parameter_schema_digest"]
        or ctd_payload["gateway_audience"] != wanted["audience"]
        or ctd_payload["concurrency"]["conflict_domain"] != wanted["conflict_domain"]
        or ctd_payload["adapter_contract"] != adapter
        or adapter["level"] != "Level_A"
        or adapter["guard_primitive"] != "FencingToken"
        or adapter["guard_scope"] != [wanted["resource"]["id"]]
        or adapter["fence_parameter"] != "fence"
        or adapter["completion_mode"] != "dispatch_bound"
        or adapter["idempotency"]["parameter"] != "kf_attempt_id"
        or scope["predicate_descriptor"]["clauses"] != [sql_guard]
        or ctd_payload["concurrency"]["predicate_descriptor"]
        != scope["predicate_descriptor"]
        or publication["definition"] != desired["policy_definition"]
        or registration["policy"] != desired["policy"]
        or registration["tenant"] != wanted["tenant"]
        or registration["ownership_epoch"] != wanted["ownership_epoch"]
        or registration["obligation_manifest_digest"]
        != desired["policy_definition"]["obligation_manifest_digest"]
        or any(
            scope[key] != wanted[key]
            for key in ("action", "resource", "audience", "conflict_domain")
        )
        or install["policy_publication_digest"] != policy_pin
        or install["descriptor_publication_digest"] != descriptor_pin
        or install["expected_revision"] != prior_revision
        or install["revision"] != prior_revision + 1
    ):
        raise ValidationError(
            "signed native installation differs from desired artifacts or observed predecessor"
        )
    body = {
        "version": VERSION,
        "unit": compiled.manifest["execution"]["unit"],
        "desired": compiled.manifest["governance"],
        "native_registration": desired,
        "binding": compiled.manifest["execution"]["binding"],
        "enforcement": compiled.manifest["execution"]["enforcement_digest"],
        "qualification": "UNQUALIFIED",
        "expected_installation": observed["installation"]["digest"] if prior else None,
        "installation_digest": install_pin,
        "signed": signed,
    }
    return {"id": identity("external-deployment-plan", body), **body}


class Adoption:
    """One journal per external registration. Unknown attempts are recovered by query."""

    def __init__(self, path: Path):
        self.path = path
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS external_adoption (
                sequence INTEGER PRIMARY KEY, plan TEXT NOT NULL, state TEXT NOT NULL,
                detail TEXT NOT NULL
            )""")

    def _latest(self, db: sqlite3.Connection) -> tuple[dict, str, dict] | None:
        row = db.execute(
            "SELECT plan, state, detail FROM external_adoption ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        return (json.loads(row[0]), row[1], json.loads(row[2])) if row else None

    @staticmethod
    def _append(db: sqlite3.Connection, plan: dict, state: str, detail: dict) -> None:
        db.execute(
            "INSERT INTO external_adoption (plan, state, detail) VALUES (?, ?, ?)",
            (canonical_json(plan), state, canonical_json(detail)),
        )

    def status(self) -> dict:
        with closing(sqlite3.connect(self.path)) as db:
            latest = self._latest(db)
        if latest is None:
            return {"state": "UNOBSERVED"}
        plan, state, detail = latest
        return {
            "state": state,
            "plan": plan["id"],
            "desired": plan["desired"],
            "qualification": plan["qualification"],
            "approval": plan["id"],
            **detail,
        }

    def install(
        self, plan: dict, *, approved: str, send: SendControl, now_ms: int
    ) -> dict:
        if approved != plan["id"] or approved != identity(
            "external-deployment-plan",
            {key: value for key, value in plan.items() if key != "id"},
        ):
            raise ValidationError(
                "external installation requires explicit approval of the exact prepared plan"
            )
        observed = inspect(send)["installation"]
        if (observed["digest"] if observed else None) != plan["expected_installation"]:
            raise ValidationError(
                "STALE_PLAN: remote installation changed since preparation"
            )

        with closing(sqlite3.connect(self.path, isolation_level="IMMEDIATE")) as db, db:
            db.execute("BEGIN IMMEDIATE")
            latest = self._latest(db)
            if latest is not None and latest[1] in {
                "UNRESOLVED",
                "AWAITING_ACKNOWLEDGEMENT",
            }:
                raise ValidationError(
                    "an unresolved installation requires query-only recovery"
                )
            self._append(db, plan, "UNRESOLVED", {"approved": approved})
        try:
            for kind, raw in plan["signed"].items():
                # Publish both registrations before submitting the native CAS install.
                if kind == "install":
                    continue
                self._apply(send, kind, raw)
            self._apply(send, "install", plan["signed"]["install"])
        except _NativeRefusal as exc:
            with (
                closing(sqlite3.connect(self.path, isolation_level="IMMEDIATE")) as db,
                db,
            ):
                db.execute("BEGIN IMMEDIATE")
                latest = self._latest(db)
                if (
                    latest is not None
                    and latest[0]["id"] == plan["id"]
                    and latest[1] == "UNRESOLVED"
                ):
                    self._append(
                        db,
                        plan,
                        "NATIVE_INSTALLATION_REFUSED",
                        {"failed_operation": exc.kind, "refusal": exc.code},
                    )
            return self.status()
        except (OSError, ValidationError):
            return self.status()
        return self.recover(send, now_ms=now_ms)

    @staticmethod
    def _apply(send: SendControl, kind: str, raw: str) -> None:
        _, pin = _record(raw, kind)
        response = _exchange(send, "apply", record=raw)
        if (
            response["operation"] == "failure"
            and response["code"] in _DEFINITE_REFUSALS
        ):
            raise _NativeRefusal(kind, response["code"])
        if (
            response["operation"] != "applied"
            or response["kind"] != kind
            or response["digest"] != pin
            or response["record"] != raw
        ):
            raise ValidationError(
                "native control did not confirm the exact submitted record"
            )

    def recover(self, send: SendControl, *, now_ms: int) -> dict:
        # Recovery always queries. A gateway acknowledges under its own identity.
        with closing(sqlite3.connect(self.path)) as db:
            latest = self._latest(db)
        if latest is None:
            return self.status()
        plan, last_state, _ = latest
        if last_state == "NATIVE_INSTALLATION_REFUSED":
            return self.status()
        try:
            observed = inspect(send)
        except (OSError, ValidationError):
            observed = None
        state, detail = verify_observation(plan, observed, now_ms=now_ms)
        with closing(sqlite3.connect(self.path, isolation_level="IMMEDIATE")) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = self._latest(db)
            if current == latest:
                self._append(db, plan, state, detail)
        return self.status()


def verify_observation(
    plan: dict, observed: dict | None, *, now_ms: int
) -> tuple[str, dict]:
    """Evaluate the exact installation and gateway acknowledgement as of authority time."""
    state, detail = "UNRESOLVED", {}
    if (
        observed
        and observed["installation"]
        and observed["installation"]["digest"] == plan["installation_digest"]
    ):
        state = "AWAITING_ACKNOWLEDGEMENT"
        detail = {
            "observed_at_ms": now_ms,
            "installation": observed["installation"],
        }
        ack = observed["acknowledgement_payload"]
        installation = observed["installation_payload"]
        component = installation["registration"]["acknowledger"]
        if (
            ack
            and ack["revision"] == installation["revision"]
            and ack["component_id"] == component["component_id"]
            and ack["workload_id"] == component["workload_id"]
            and ack["coverage"] == ACK_COVERAGE
            and ack["installed_at"] <= now_ms < ack["expires_at"]
        ):
            state = "OBSERVED_ADOPTION"
            detail["acknowledgement"] = observed["acknowledgement"]
            detail["valid_until_ms"] = ack["expires_at"]
    return state, detail
