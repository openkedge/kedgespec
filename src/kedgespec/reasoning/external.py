"""Build an immutable graph from the upstream historical lineage verifier."""

from __future__ import annotations

import json
import os
import subprocess
from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..adapters.kedgeflow import _envelope, proposal_digest, wire_digest
from ..adapters.kedgeflow.reservation import (
    DISTRIBUTED_PROFILE,
    REGISTRATION,
    stage_proposal,
)
from ..compiler.pipeline import Compilation
from ..execution.portable_operations import validate_operation
from ..execution.profiles import VERSION, identity
from ..judgments import Judgment
from ..serialization import (
    ValidationError,
    bytes_digest,
    canonical_json,
    decode_document,
)


def _bounded(path: Path, limit: int) -> bytes:
    with path.open("rb") as file:
        raw = file.read(limit + 1)
    if len(raw) > limit:
        raise ValidationError(
            f"external history artifact exceeds its byte bound: {path.name}"
        )
    return raw


def _archive_record(archive: Path, name: str, content: bytes) -> None:
    path = archive / f"{name.removeprefix('sha256:')}.json"
    with NamedTemporaryFile(dir=archive) as staged_file:
        staged_file.write(content)
        staged_file.flush()
        os.fsync(staged_file.fileno())
        try:
            os.link(staged_file.name, path)
        except FileExistsError:
            if path.read_bytes() != content:
                raise ValidationError(
                    "stored history record differs from verified content"
                )


def _registered_evidence(historical: dict) -> dict:
    """Convert the upstream public trust file's base64 keys to native digest fields."""
    normalized = {}
    try:
        for obligation, requirement in historical.items():
            keys = {}
            for key_id, public in requirement["keys"].items():
                raw = b64decode(public, validate=True)
                if len(raw) != 32 or b64encode(raw).decode("ascii") != public:
                    raise ValidationError(
                        "historical evidence key must be canonical base64 Ed25519"
                    )
                keys[key_id] = raw.hex()
            normalized[obligation] = {**requirement, "keys": keys}
    except (AttributeError, Base64Error, KeyError, TypeError) as exc:
        raise ValidationError(
            "invalid public historical evidence key registration"
        ) from exc
    return normalized


def verify_history(
    compiled: Compilation,
    operation: dict,
    *,
    verifier: Path,
    verifier_pin: str,
    trust: Path,
    trust_pin: str,
    bundle: Path,
    archive: Path,
    snapshots: tuple[Judgment, ...] = (),
) -> dict:
    op = validate_operation(compiled, operation)
    registration = json.loads(compiled.artifacts[REGISTRATION])
    if bytes_digest(_bounded(verifier, 512 << 20)) != verifier_pin:
        raise ValidationError(
            "native historical verifier differs from the independently supplied pin"
        )
    trust_data = _bounded(trust, 1 << 20)
    if bytes_digest(trust_data) != trust_pin:
        raise ValidationError(
            "historical trust differs from the independently supplied pin"
        )
    bundle_data = _bounded(bundle, 16 << 20)
    bundle_pin = bytes_digest(bundle_data)
    native = decode_document(bundle_data, source="historical lineage bundle")
    trusted = decode_document(trust_data, source="historical public trust")
    wanted = registration["scope"]
    policy = registration["policy"]
    if (
        trusted["tenant"] != wanted["tenant"]
        or wanted["subject"] not in trusted["subjects"]
        or trusted["workload_id"] != wanted["workload"]
        or trusted["action_scope"] != wanted["required_scope"]
        or trusted["gateway_audience"] != wanted["audience"]
        or trusted["descriptor_digest"] != wanted["action"]["digest"]
        or trusted["ownership_epoch"] != wanted["ownership_epoch"]
        or _registered_evidence(trusted["evidence"])
        != registration["obligation_manifest"]["obligations"]
        or trusted["policy"]
        != {
            "id": policy["id"],
            "epoch": policy["epoch"],
            "cedar": registration["policy_definition"]["cedar"],
            "max_certificate_lifetime_ms": registration["policy_definition"][
                "max_certificate_lifetime_ms"
            ],
        }
    ):
        raise ValidationError(
            "historical trust differs from the compiled external registration"
        )
    proposal = _envelope(native["packet"]["proposal"], "proposal")["payload"]
    staged = stage_proposal(
        compiled,
        op,
        delegation=proposal["delegation"],
        baseline=proposal["baseline_state"][0],
        created_at_ms=proposal["created_at"],
    )
    if staged["proposal"] != proposal:
        raise ValidationError(
            "historical proposal does not match the exact governed operation"
        )
    try:
        verified = subprocess.run(
            [
                str(verifier.resolve()),
                "--trust",
                str(trust.resolve()),
                "--bundle",
                str(bundle.resolve()),
            ],
            capture_output=True,
            check=True,
            timeout=45,
        )
        report = json.loads(verified.stdout)
    except subprocess.CalledProcessError as exc:
        diagnostic = exc.stderr.decode("utf-8", errors="replace").strip()[:500]
        raise ValidationError(
            f"native KedgeFlow lineage verification failed: {diagnostic}"
        ) from exc
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        raise ValidationError(
            "the pinned KedgeFlow verifier refused the historical bundle"
        ) from exc
    if (
        bytes_digest(_bounded(bundle, 16 << 20)) != bundle_pin
        or bytes_digest(_bounded(trust, 1 << 20)) != trust_pin
    ):
        raise ValidationError("a history input changed during verification")
    if (
        report["proposal_digest"] != proposal_digest(proposal)
        or report["tenant"] != wanted["tenant"]
    ):
        raise ValidationError("native history result names a different operation")
    governance = compiled.manifest["governance"]
    if any(
        row.governance.digest != governance["digest"]
        or row.governance.revision != governance["revision"]
        or op["id"]
        not in (
            row.subject.get("snapshot"),
            row.subject.get("left_snapshot"),
            row.subject.get("right_snapshot"),
        )
        for row in snapshots
    ):
        raise ValidationError(
            "snapshot judgments must refer to this governance and operation"
        )
    entries: list[dict] = []

    def add(
        kind, native_id, issuer, assurance, dependencies, *, temporal=None, detail=None
    ):
        entry = {
            "kind": kind,
            "native_id": native_id,
            "issuer": issuer,
            "assurance": assurance,
            "dependencies": dependencies,
            "temporal": temporal,
            "detail": detail,
        }
        entry["id"] = identity(
            "external-judgment", {"operation": op["digest"], **entry}
        )
        entries.append(entry)
        return entry["id"]

    p = add(
        "external_proposal",
        report["proposal_digest"],
        wanted["workload"],
        "VERIFIED_NATIVE_INPUT",
        [],
    )
    packet = native["packet"]
    ctd = _envelope(packet["descriptor"], "ctd")
    d = add(
        "registered_descriptor",
        wire_digest("ctd", ctd),
        ctd["key_id"],
        "VERIFIED_NATIVE_INPUT",
        [],
    )
    witnesses = []
    for raw in packet["witnesses"]:
        witness = _envelope(raw, "evidence")
        data = witness["payload"]
        witnesses.append(
            add(
                "external_authenticated_evidence",
                wire_digest("evidence", witness),
                witness["key_id"],
                "VERIFIED_NATIVE_WITNESS",
                [p, d],
                temporal={
                    "observed_at": data["observed_at"],
                    "expires_at": data["expires_at"],
                },
                detail={
                    "provider": data["provider_id"],
                    "question": data["question_ref"],
                },
            )
        )
    manifest = _envelope(packet["manifest"], "manifest")
    m = add(
        "external_evidence_manifest",
        wire_digest("manifest", manifest),
        manifest["key_id"],
        "VERIFIED_NATIVE_INPUT",
        witnesses,
    )
    certificate = _envelope(native["admission"]["signed_certificate"], "certificate")
    grant = _envelope(native["issuance"]["signed_grant"], "grant")
    if (
        wire_digest("certificate", certificate) != report["certificate_digest"]
        or wire_digest("grant", grant) != report["grant_digest"]
    ):
        raise ValidationError(
            "native lineage report does not bind the retained certificate and grant"
        )
    c = add(
        "external_admission",
        report["certificate_digest"],
        certificate["key_id"],
        "VERIFIED_NATIVE_CERTIFICATE",
        [p, d, m],
        temporal={
            "admitted_at": report["admitted_at"],
            "expires_at": certificate["payload"]["expires_at"],
        },
    )
    g = add(
        "external_grant",
        report["grant_digest"],
        grant["key_id"],
        "VERIFIED_NATIVE_GRANT",
        [c],
        temporal={
            "issued_at": report["issued_at"],
            "expires_at": grant["payload"]["expires_at"],
        },
    )
    outcomes = native["outcomes"]
    prior = g
    for phase in ("claimed", "dispatch_authorized"):
        for item in outcomes["journal"]:
            if item["phase"] == phase:
                prior = add(
                    phase,
                    report["attempt_id"],
                    None,
                    "CORRELATED_NATIVE_JOURNAL",
                    [prior],
                    detail=item,
                )
    for raw in outcomes["receipts"]:
        receipt = _envelope(raw, "receipt")
        refs = receipt["payload"]["resolution_evidence"]
        observation = add(
            "target_outcome_observation",
            refs[0]["digest"],
            trusted["source_id"],
            "VERIFIED_REPORTER_OBSERVATION",
            [prior],
            detail=outcomes["evidence"][refs[0]["digest"]],
        )
        prior = add(
            "external_outcome_receipt",
            wire_digest("receipt", receipt),
            receipt["key_id"],
            "VERIFIED_NATIVE_RECEIPT",
            [prior, observation],
            detail=receipt["payload"]["status"],
        )
    add(
        "historical_lineage_verification",
        bundle_pin,
        registration["upstream_commit"],
        "VERIFIED_NATIVE_LINEAGE_WITH_GAPS",
        [prior],
        detail=report,
    )
    graph = {
        "version": VERSION,
        "operation": op["digest"],
        "governance": compiled.manifest["governance"],
        "contract": op["contract"],
        "action_descriptor": op["action_descriptor"],
        "policy": policy,
        "verifier_pin": verifier_pin,
        "trust_pin": trust_pin,
        "retained_bundle": bundle_pin,
        "source_rules": sorted(
            {
                row["rule"]
                for row in compiled.manifest["rule_mappings"]
                if row["artifact"] == "execution.contract.json"
            }
        ),
        "snapshot_judgments": [row.to_dict() for row in snapshots],
        "judgments": entries,
    }
    if registration["profile"] == DISTRIBUTED_PROFILE:
        graph["native_execution"] = {
            "upstream_commit": registration["upstream_commit"],
            "proposal": report["proposal_digest"],
            "grant": report["grant_digest"],
            "root": grant["payload"]["root_id"],
            "attempt": report["attempt_id"],
            "witnesses": [
                entry["native_id"]
                for entry in entries
                if entry["kind"] == "external_authenticated_evidence"
            ],
            "status": report["reported_status"],
        }
    graph["id"] = identity("external-judgment-graph", graph)
    archive.mkdir(mode=0o700, parents=True, exist_ok=True)
    _archive_record(archive, trust_pin, trust_data)
    _archive_record(archive, bundle_pin, bundle_data)
    _archive_record(archive, graph["id"], (canonical_json(graph) + "\n").encode())
    return graph
