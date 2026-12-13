"""Scoped SQL and native lineage for the explicitly enrolled M22 profiles."""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from ...execution.portable import COMPOSITION
from ...execution.portable_operations import validate_operation
from ...serialization import ValidationError, canonical_json, decode_document
from . import _envelope, issue_frame, proposal_digest, wire_digest
from .m22 import OCCUPANCY, SUCCESSOR_PREFIX, TERMINAL, WITNESSES
from .reservation import REGISTRATION, stage_proposal

_HEX = re.compile(r"[0-9a-f]{64}")
_LOGIN = re.compile(r"[a-z_][a-z0-9_]{0,62}")
_RESERVATION = "KF-POSTGRES-RESERVATION-0.1-draft"


@dataclass(frozen=True)
class LocalPeer:
    """An operator-selected PostgreSQL peer session with an explicit server account."""

    psql: Path
    socket: Path
    server_account: str
    database: str
    login: str
    port: int = 5432

    def __post_init__(self):
        if (
            not self.psql.is_absolute()
            or not self.psql.is_file()
            or not self.socket.is_absolute()
            or "," in str(self.socket)
            or any(
                not _LOGIN.fullmatch(name)
                for name in (self.server_account, self.database, self.login)
            )
            or type(self.port) is not int
            or not 1 <= self.port <= 65535
        ):
            raise ValidationError(
                "invalid operator-selected PostgreSQL peer configuration"
            )

    def _call(self, function, *args):
        def literal(value):
            if type(value) is int:
                return f"{value}::bigint"
            if isinstance(value, tuple):
                return (
                    "ARRAY[" + ",".join(literal(item) for item in value) + "]::text[]"
                )
            text = value if isinstance(value, str) else canonical_json(value)
            if len(text.encode()) > 65536 or "\x00" in text:
                raise ValidationError("native input exceeds the SQL carriage bound")
            kind = "text" if isinstance(value, str) else "jsonb"
            return "'" + text.replace("'", "''") + "'::" + kind

        arguments = ",".join(literal(arg) for arg in args)
        return self._query(f"SELECT {function}({arguments});")

    def authority(self, tenant, resource):
        """Read the installed floor via a separately enrolled observer role."""

        def literal(value):
            if not isinstance(value, str) or "\x00" in value or len(value) > 512:
                raise ValidationError("invalid authority observation scope")
            return "'" + value.replace("'", "''") + "'"

        return self._query(
            "SELECT acknowledgement FROM kf_composition.authority WHERE "
            f"tenant={literal(tenant)} AND resource_id={literal(resource)};"
        )

    def _query(self, statement):
        env = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith("PG")
        }
        env["PGREQUIREPEER"] = self.server_account
        result = subprocess.run(
            [
                str(self.psql),
                "-XqAtw",
                "--set",
                "ON_ERROR_STOP=1",
                "--host",
                str(self.socket),
                "--port",
                str(self.port),
                "--username",
                self.login,
                "--dbname",
                self.database,
            ],
            env=env,
            text=True,
            capture_output=True,
            timeout=15,
            check=False,
            input=f"SET standard_conforming_strings=on;\n{statement}\n",
        )
        if result.returncode:
            raise OSError("scoped native query refused or unavailable")
        if not result.stdout.strip():
            return None
        return decode_document(
            result.stdout.encode(), source="authenticated PostgreSQL response"
        )

    def lookup(self, tenant, attempt):
        return self._call("kf_reservation.lookup", tenant, attempt)

    def inspect(self, original, context):
        return self._call("kf_composition.inspect_original", original, context)

    def resolve(self, original, context):
        return self._call("kf_composition.resolve_original", original, context)

    def bind_successor(self, original, context, resolution, proposal):
        return self._call(
            "kf_composition.bind_successor", original, context, resolution, proposal
        )

    def successor(self, tenant, resolution, proposal):
        return self._call(
            "kf_composition.successor_lineage", tenant, resolution, proposal
        )

    def bind_witnesses(self, original, context, members):
        return self._call(
            "kf_composition.bind_witness_set", original, context, tuple(members)
        )

    def witness_receipt(self, original, context):
        return self._call("kf_composition.inspect_witness_receipt", original, context)

    def reserve(self, original, context, budget, epoch, quantity):
        return self._call(
            "kf_composition.reserve_occupancy",
            original,
            context,
            budget,
            epoch,
            quantity,
        )

    def prepare_recovery(self, original, context, hold, epoch, valid_until_ms):
        return self._call(
            "kf_composition.prepare_occupancy_recovery",
            original,
            context,
            hold,
            epoch,
            valid_until_ms,
        )

    def occupancy(self, original, context):
        return self._call("kf_composition.inspect_occupancy", original, context)

    def next_effect(self, subscriber):
        return self._call("kf_composition.next_effect", subscriber)

    def acknowledge(self, subscriber, position, event):
        return self._call("kf_composition.ack_effect", subscriber, position, event)


def _optional(call, *args):
    try:
        return call(*args)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _exact_hash(value):
    return isinstance(value, str) and _HEX.fullmatch(value) is not None


def _enrollment(compiled):
    if not compiled.external_compatible or COMPOSITION not in compiled.artifacts:
        raise ValidationError("a compatible external composition is required")
    contract = json.loads(compiled.artifacts[COMPOSITION])
    if (
        "enrollment" not in contract
        or TERMINAL not in contract["enrollment"]["native_profiles"]
    ):
        raise ValidationError("compiled action has no terminal recovery registration")
    return contract["enrollment"]


@dataclass(frozen=True)
class Original:
    """Historical verified issuance coordinates and an exact target request."""

    _binding: bytes

    @property
    def value(self):
        return json.loads(self._binding)

    @property
    def pair(self):
        value = self.value
        return value["original"], value["context"]


def bind_original(compiled, operation, native_request, verified_history):
    """Correlate the authenticated source-ledger attempt with the compiled action.

    Pass the output of the pinned native lineage verifier. Historical bindings
    are retained during reconciliation across subsequent authority changes.
    """
    op = validate_operation(compiled, operation)
    enrolled = _enrollment(compiled)
    registration = json.loads(compiled.artifacts[REGISTRATION])
    native = verified_history.get("native_execution", {})
    if (
        verified_history.get("operation") != op["digest"]
        or verified_history.get("contract") != op["contract"]
        or verified_history.get("policy") != registration["policy"]
        or native.get("upstream_commit") != enrolled["artifact"]
        or not all(_exact_hash(native.get(key)) for key in ("proposal", "grant"))
        or not all(
            isinstance(native.get(key), str) and native[key]
            for key in ("root", "attempt")
        )
    ):
        raise ValidationError("exact verified native historical lineage required")
    q = {name: value for name, value in native_request.items() if name != "expires_at"}
    scope = registration["scope"]
    expected = {
        "profile": _RESERVATION,
        "action": scope["action"]["id"],
        "tenant": scope["tenant"],
        "conflict_domain": scope["conflict_domain"],
        "attempt_id": native["attempt"],
        "root_id": native["root"],
        "grant_digest": native["grant"],
        "resource": scope["resource"],
        "expected_version": op["resource"]["expected_version"],
        "reservation": op["parameters"]["reservation"],
        "gateway_workload": enrolled["gateway_workload"],
    }
    if (
        type(q.get("fence")) is not int
        or not 1 <= q["fence"] < 2**53
        or {key: value for key, value in q.items() if key != "fence"} != expected
    ):
        raise ValidationError("native attempt is outside the exact governed operation")
    context = {
        "authority": {
            "ownership_epoch": scope["ownership_epoch"],
            "policy": registration["policy"],
        },
        "action": scope["action"],
        "proposal_digest": native["proposal"],
        "target": enrolled["scope"]["target_audience"],
    }
    return Original(
        canonical_json(
            {"operation": op, "original": q, "context": context, "enrollment": enrolled}
        ).encode()
    )


def _receipt(original, receipt):
    q, _ = original.pair
    if not isinstance(receipt, dict) or set(receipt) != {
        "profile",
        "request",
        "status",
        "post_version",
    }:
        raise ValidationError("invalid original native receipt")
    request = receipt["request"]
    if (
        receipt["profile"] != _RESERVATION
        or not isinstance(request, dict)
        or type(request.get("expires_at")) is not int
        or not 1 <= request["expires_at"] < 2**53
        or {key: value for key, value in request.items() if key != "expires_at"} != q
        or receipt["status"] not in {"committed", "guard_rejected"}
        or receipt["status"] == "committed"
        and receipt["post_version"] != q["expected_version"] + 1
        or receipt["status"] == "guard_rejected"
        and receipt["post_version"] is not None
    ):
        raise ValidationError("uncorrelated original native receipt")
    return receipt


def outcome(original, reader, original_reader, *, resolver=None):
    """A terminal response is usable only after the enrolled target reread."""
    q, context = original.pair
    if resolver is not None:
        _optional(resolver.resolve, q, context)
    proof = _optional(reader.inspect, q, context)
    receipt = _optional(original_reader.lookup, q["tenant"], q["attempt_id"])
    if receipt is not None:
        _receipt(original, receipt)
    if proof is not None and (
        not isinstance(proof, dict)
        or proof.get("profile") != TERMINAL
        or proof.get("original") != q
        or proof.get("context") != context
        or not isinstance(proof.get("issuer"), dict)
        or proof["issuer"].get("target") != context["target"]
        or proof.get("boundary") != original.value["enrollment"]["boundary"]
        or proof.get("disposition") not in {"committed", "terminal_non_commit"}
        or not _exact_hash(proof.get("id"))
        or not _exact_hash(proof.get("authority_publication"))
    ):
        raise ValidationError("misbound target terminal proof")
    if proof and proof["disposition"] == "terminal_non_commit":
        if proof.get("native_receipt") is not None or (
            receipt and receipt["status"] == "committed"
        ):
            raise ValidationError("terminal resolution conflicts with a receipt")
        return {"disposition": "TERMINAL_NON_COMMIT", "proof": proof}
    if proof and (not receipt or proof.get("native_receipt") != receipt):
        if receipt is not None:
            raise ValidationError(
                "committed resolution differs from the original receipt"
            )
        return {"disposition": "UNKNOWN", "liability": "RETAIN"}
    if receipt and receipt["status"] == "committed":
        return {"disposition": "COMMITTED", "receipt": receipt, "proof": proof}
    return {"disposition": "UNKNOWN", "liability": "RETAIN"}


def stage_successor(
    original, successor_compilation, successor, proof, reader, original_reader, **inputs
):
    retained = outcome(original, reader, original_reader)
    if (
        retained.get("disposition") != "TERMINAL_NON_COMMIT"
        or retained["proof"] != proof
    ):
        raise ValidationError("successor requires the exact retained terminal proof")
    op = validate_operation(successor_compilation, successor)
    previous = original.value["operation"]
    enrollment = _enrollment(successor_compilation)
    for field in (
        "action_descriptor",
        "actor",
        "scope",
        "resource",
        "parameters",
        "audience",
    ):
        if op[field] != previous[field]:
            raise ValidationError(f"successor changes the original intent at {field}")
    if (
        op["id"] != SUCCESSOR_PREFIX + proof["id"]
        or op["digest"] == previous["digest"]
        or enrollment["scope"] != original.value["enrollment"]["scope"]
        or enrollment["tier"] != original.value["enrollment"]["tier"]
    ):
        raise ValidationError("successor identity or provider scope differs")
    return stage_proposal(successor_compilation, op, **inputs)


def issue_successor(
    original,
    staged,
    compiled,
    operation,
    proof,
    proposal,
    certificate,
    *,
    reader,
    resolver,
    original_reader,
    issue,
):
    """Select one successor and request current native issuance on the enrolled channel."""
    supplied = _envelope(proposal, "proposal")["payload"]
    expected = stage_successor(
        original,
        compiled,
        operation,
        proof,
        reader,
        original_reader,
        delegation=supplied["delegation"],
        baseline=supplied["baseline_state"][0],
        created_at_ms=supplied["created_at"],
    )
    if supplied != expected["proposal"] or staged != expected:
        raise ValidationError("signed successor differs from the exact staged proposal")
    candidate = proposal_digest(supplied)
    q, ctx = original.pair
    _optional(resolver.bind_successor, q, ctx, proof["id"], candidate)
    lineage = _optional(reader.successor, q["tenant"], proof["id"], candidate)
    if (
        not lineage
        or lineage.get("resolution") != proof
        or lineage.get("successor", {}).get("proposal_digest") != candidate
    ):
        raise ValidationError("provider has no matching durable successor selection")
    registration = json.loads(compiled.artifacts[REGISTRATION])
    scope = registration["scope"]
    frame = issue_frame(
        {
            **expected,
            "registration": {
                "policy": registration["policy"],
                "ownership_epoch": scope["ownership_epoch"],
            },
        },
        request_id=str(uuid4()),
        proposal=proposal,
        certificate=certificate,
    )
    issued = _optional(issue, frame)
    if issued is None:
        return {"state": "ISSUANCE_UNKNOWN", "lineage": lineage}
    if (
        not isinstance(issued, dict)
        or not isinstance(issued.get("grant"), str)
        or issued.get("profile") != frame["profile"]
        or issued.get("operation") != "issued"
        or issued.get("request_id") != frame["request_id"]
    ):
        raise ValidationError(
            "native issuer response does not identify the requested issuance"
        )
    envelope = _envelope(issued["grant"], "grant")
    grant = envelope["payload"]
    if (
        grant.get("proposal_digest") != candidate
        or grant.get("root_id") == q["root_id"]
        or grant.get("action") != scope["action"]
        or grant.get("resources") != [scope["resource"]]
        or grant.get("parameters_digest")
        != wire_digest("parameters", operation["parameters"])
        or grant.get("policy") != registration["policy"]
        or grant.get("audience") != scope["audience"]
        or grant.get("ownership_epoch") != scope["ownership_epoch"]
    ):
        raise ValidationError("native issuer returned a misbound successor grant")
    return {"state": "ISSUED", "lineage": lineage, "native": issued}


def bind_witness_set(original, source, approval, evidence):
    """Select members from previously authenticated issuer responses."""
    enrolled = original.value["enrollment"].get("witnesses")
    if not enrolled or WITNESSES not in original.value["enrollment"]["native_profiles"]:
        raise ValidationError("this exact profile has no witness enrollment")
    q, context = original.pair
    required = {}
    for kind, witness, payload, semantics in (
        ("approval", approval, {"decision": "approve"}, "single_use"),
        (
            "evidence",
            evidence,
            {"observed_version": q["expected_version"]},
            "authenticated_fact",
        ),
    ):
        issuer = enrolled[kind]
        start, end = witness.get("valid_from_ms"), witness.get("valid_until_ms")
        if (
            witness.get("profile") != "KF-POSTGRES-OPERATION-WITNESS-0.1-draft"
            or witness.get("verification") != "postgres_peer_enrollment"
            or witness.get("kind") != kind
            or witness.get("authorized_role") != kind
            or witness.get("issuer") != issuer["issuer"]
            or witness.get("issuer_epoch") != issuer["epoch"]
            or witness.get("operation") != q
            or witness.get("context") != context
            or witness.get("payload") != payload
            or not _exact_hash(witness.get("payload_id"))
            or witness.get("semantics") != semantics
            or not _exact_hash(witness.get("id"))
            or type(start) is not int
            or type(end) is not int
            or not 0 < end - start <= issuer["max_lifetime_ms"]
        ):
            raise ValidationError(f"misbound native {kind} witness")
        required[kind] = witness["id"]
    if required["approval"] == required["evidence"]:
        raise ValidationError("duplicate native witness")
    selected = source.bind_witnesses(q, context, tuple(required.values()))
    if not selected or (
        selected.get("profile") != WITNESSES
        or not _exact_hash(selected.get("id"))
        or selected.get("operation") != q
        or selected.get("context") != context
        or selected.get("required") != required
    ):
        raise ValidationError("provider bound a different native witness set")
    return selected


def witness_consumption(original, selected, reader, original_reader):
    q, context = original.pair
    record = _optional(reader.witness_receipt, q, context)
    receipt = _optional(original_reader.lookup, q["tenant"], q["attempt_id"])
    if record is None or receipt is None:
        return None
    expected = selected["required"]
    if (
        selected.get("operation") != q
        or selected.get("context") != context
        or record.get("profile") != "KF-POSTGRES-WITNESS-RECEIPT-0.1-draft"
        or record.get("set") != selected
        or record.get("native_receipt") != _receipt(original, receipt)
        or receipt["status"] != "committed"
        or record.get("consumed") != [expected["approval"]]
        or record.get("verified_facts") != [expected["evidence"]]
    ):
        raise ValidationError(
            "native witness receipt differs from the original effect or selected set"
        )
    return record


def _budget(original):
    enrolled = original.value["enrollment"]
    if OCCUPANCY not in enrolled["native_profiles"]:
        raise ValidationError("this exact profile has no provider budget")
    return enrolled["budget"]


def reserve(original, client):
    q, context = original.pair
    budget = _budget(original)
    principal = original.value["operation"]["actor"]["principal"]
    allocation = budget["allocations"][principal]
    if client.login != allocation["login"] or q["reservation"] == budget["empty_value"]:
        raise ValidationError(
            "capacity reservation requires the exact enrolled principal and effect"
        )
    hold = _optional(
        client.reserve, q, context, budget["id"], budget["epoch"], budget["quantity"]
    )
    if hold is None:
        return {"state": "RESERVATION_UNCONFIRMED"}
    _hold(original, hold)
    if (
        hold["accounting_epoch"] != budget["epoch"]
        or hold["allocation_epoch"] != allocation["epoch"]
    ):
        raise ValidationError(
            "native capacity reservation uses a different accounting epoch"
        )
    return {"state": "RESERVED", "hold": hold}


def _hold(original, hold):
    q, context = original.pair
    budget = _budget(original)
    principal = original.value["operation"]["actor"]["principal"]
    if (
        hold.get("profile") != "KF-POSTGRES-OCCUPANCY-HOLD-0.1-draft"
        or not _exact_hash(hold.get("id"))
        or hold.get("operation") != q
        or hold.get("context") != context
        or (
            hold.get("budget"),
            hold.get("unit"),
            hold.get("quantity"),
            hold.get("principal"),
        )
        != (
            budget["id"],
            budget["unit"],
            budget["quantity"],
            budget["allocations"][principal]["login"],
        )
    ):
        raise ValidationError(
            "native capacity differs from the exact enrolled liability"
        )


def occupancy(original, reader):
    q, ctx = original.pair
    record = _optional(reader.occupancy, q, ctx)
    if record is None:
        return {"status": "unknown"}
    if "hold" in record:
        _hold(original, record["hold"])
        if record["status"] in {"committed", "recovered"}:
            if (
                _receipt(original, record.get("native_receipt"))["status"]
                != "committed"
            ):
                raise ValidationError(
                    "provider occupancy lacks a committed original receipt"
                )
        elif (
            record["status"] not in {"reserved", "terminal"}
            or record.get("native_receipt") is not None
        ):
            raise ValidationError("invalid provider liability transition")
    elif "recovery" in record:
        plan = record["recovery"]
        if (
            plan.get("operation") != q
            or plan.get("context") != ctx
            or record["status"] not in {"prepared", "terminal", "credited"}
        ):
            raise ValidationError("misbound provider recovery plan")
    else:
        raise ValidationError("unknown provider occupancy record")
    return record


def prepare_recovery(recovery, original, reader, client, *, valid_until_ms):
    q, ctx = recovery.pair
    budget = _budget(recovery)
    prior = occupancy(original, reader)
    if (
        client.login != budget["recovery_issuer"]
        or prior["status"] != "committed"
        or q["reservation"] != budget["empty_value"]
        or q["resource"] != original.pair[0]["resource"]
        or prior["hold"]["budget"] != budget["id"]
        or q["expected_version"] != prior["native_receipt"]["post_version"]
    ):
        raise ValidationError(
            "recovery approval needs an exact occupied original and enrolled issuer"
        )
    return _optional(
        client.prepare_recovery,
        q,
        ctx,
        original.pair[0]["attempt_id"],
        budget["epoch"],
        valid_until_ms,
    )


def recovery_credit(original, recovery, reader, original_reader):
    prior, result = occupancy(original, reader), occupancy(recovery, reader)
    if prior["status"] != "recovered" or result["status"] != "credited":
        return None
    q, _ = recovery.pair
    receipt = _optional(original_reader.lookup, q["tenant"], q["attempt_id"])
    if receipt is None:
        return None
    plan, credit, hold = result["recovery"], result["credit"], prior["hold"]
    budget = _budget(recovery)
    if (
        plan.get("profile") != "KF-POSTGRES-OCCUPANCY-RECOVERY-0.1-draft"
        or credit.get("profile") != "KF-POSTGRES-OCCUPANCY-CREDIT-0.1-draft"
        or not _exact_hash(credit.get("id"))
        or not _exact_hash(plan.get("id"))
        or credit.get("recovery") != plan
        or credit.get("native_receipt") != _receipt(recovery, receipt)
        or receipt["status"] != "committed"
        or q["reservation"] != budget["empty_value"]
        or plan.get("original_hold") != hold["id"]
        or plan.get("original_receipt") != prior["native_receipt"]
        or plan.get("quantity") != hold["quantity"]
        or credit.get("quantity") != hold["quantity"]
        or plan.get("original_epoch") != hold["accounting_epoch"]
        or plan.get("budget") != hold["budget"]
        or plan.get("unit") != hold["unit"]
        or plan.get("issuer") != budget["recovery_issuer"]
    ):
        raise ValidationError(
            "provider credit differs from the independently observed original liability and effect"
        )
    return credit
