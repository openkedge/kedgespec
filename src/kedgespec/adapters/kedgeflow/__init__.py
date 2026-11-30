"""Offline compatibility with the pinned KedgeFlow wire contracts.

This adapter stages unsigned proposals and frames already signed records. It is
unqualified for restart and supplies no external execution authority.
"""

import json
import re
from functools import lru_cache
from hashlib import sha256
from importlib.resources import files

from jsonschema import Draft202012Validator

from ...execution.contracts import verify_contract
from ...execution.operations import Operation, load_operation
from ...serialization import ValidationError, check_json

COMMIT = "abfe6a403f6bad56c49637b71c64d4ef64d6b69c"
WIRE = "KF-JSON-0.2"
CONTROL = "KF-LEAF-CONTROL-0.1-draft"
SCHEMA = "https://kedgeflow.dev/spec/v0.9/kedgeflow.schema.json"
_DEFINITIONS = {
    "proposal": "Proposal",
    "ctd": "ConsequentialToolDescriptor",
    "manifest": "WitnessManifest",
    "evidence": "Evidence",
    "certificate": "AdmissionCertificate",
    "grant": "ExecutionGrant",
    "receipt": "Receipt",
}
_BOUND = 2**53 - 1
_DIGEST = re.compile(r"^[a-f0-9]{64}$")


def _canonical(value) -> str:
    if type(value) is int:
        if abs(value) > _BOUND:
            raise ValidationError(
                "KedgeFlow integer must be within the exact JSON safe range"
            )
        return str(value)
    if value is None or type(value) in (bool, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ",".join(_canonical(item) for item in value) + "]"
    if isinstance(value, dict):
        keys = sorted(value, key=lambda item: item.encode("utf-16-be"))
        return (
            "{"
            + ",".join(_canonical(key) + ":" + _canonical(value[key]) for key in keys)
            + "}"
        )
    raise ValidationError(
        "KedgeFlow excludes floating-point and non-JSON representations"
    )


def canonical(value) -> bytes:
    check_json(value)
    return _canonical(value).encode("utf-8")


def wire_digest(kind: str, value) -> str:
    return sha256(f"KedgeFlow/{WIRE}/{kind}\0".encode() + canonical(value)).hexdigest()


@lru_cache
def _validator(kind: str) -> Draft202012Validator:
    doc = json.loads(
        files("kedgespec.schemas")
        .joinpath("kedgeflow-pinned.schema.json")
        .read_text(encoding="utf-8")
    )
    return Draft202012Validator({**doc, "$ref": f"#/$defs/{_DEFINITIONS[kind]}"})


def validate_payload(kind: str, payload: dict) -> None:
    canonical(payload)
    error = next(_validator(kind).iter_errors(payload), None)
    if error is not None:
        raise ValidationError(f"KedgeFlow {kind} {error.json_path}: {error.message}")


def proposal_digest(payload: dict) -> str:
    validate_payload("proposal", payload)
    return wire_digest(
        "proposal", {"schema": f"{SCHEMA}#/$defs/Proposal", "payload": payload}
    )


def stage_restart(
    operation: Operation,
    contract: dict,
    registration: dict,
    *,
    delegation: dict,
    baseline: dict,
    created_at_ms: int,
) -> dict:
    """Map one explicit registered action reference and one Boolean freshness predicate."""
    operation = load_operation(operation.document)
    verify_contract(contract)
    if operation.document["contract"] != contract["id"]:
        raise ValidationError("operation does not bind the supplied NEC")
    required = {
        "tenant",
        "principal",
        "workload",
        "subject",
        "action",
        "resource",
        "local_audience",
        "gateway_audience",
        "scope",
        "policy",
        "ownership_epoch",
        "evidence",
    }
    if set(registration) != required:
        raise ValidationError("explicit KedgeFlow registration mappings are required")
    freshness = [
        item for item in contract["requirements"] if item["kind"] == "fresh_evidence"
    ]
    if len(freshness) != 1 or not isinstance(freshness[0]["payload"], dict):
        raise ValidationError(
            "the offline bridge supports one typed freshness requirement"
        )
    requirement = freshness[0]["payload"]
    actor = operation.document["actor"]
    resource = operation.document["resource"]
    upstream_resource = registration["resource"]
    action = registration["action"]
    if (
        registration["principal"] != actor["principal"]
        or registration["workload"] != actor["workload"]
        or registration["local_audience"] != operation.document["audience"]
        or registration["scope"] != operation.document["scope"]
        or upstream_resource
        != {"id": resource["id"], "incarnation": resource["incarnation"]}
        or baseline.get("resource") != upstream_resource
        or baseline.get("version") != str(resource["state_version"])
        or action.get("id") != "restart_instance"
        or action.get("version") != "1.0"
        or requirement.get("fact") != "instance_unhealthy"
        or requirement.get("subject") != "action_resource"
    ):
        raise ValidationError(
            "proposed operation does not match the restricted KedgeFlow binding"
        )
    evidence = registration["evidence"]
    if set(evidence) != {
        "profile",
        "provider_id",
        "provider_version",
        "question",
        "result_schema",
        "obligation_id",
    } or evidence["profile"] != requirement.get("source_profile"):
        raise ValidationError(
            "KedgeFlow evidence registration does not bind the required source profile"
        )
    for name in ("question", "result_schema"):
        ref = evidence[name]
        if (
            not isinstance(ref, dict)
            or set(ref) != {"id", "schema", "digest"}
            or not isinstance(ref["digest"], str)
            or not _DIGEST.fullmatch(ref["digest"])
        ):
            raise ValidationError(
                "KedgeFlow registration needs exact external evidence reference pins"
            )
    policy = registration["policy"]
    if (
        not isinstance(policy, dict)
        or set(policy) != {"id", "epoch", "digest"}
        or not isinstance(policy["id"], str)
        or not policy["id"]
        or type(policy["epoch"]) is not int
        or not 0 <= policy["epoch"] <= _BOUND
        or not isinstance(policy["digest"], str)
        or not _DIGEST.fullmatch(policy["digest"])
    ):
        raise ValidationError(
            "an exact external policy identity and epoch are required"
        )
    epoch = registration["ownership_epoch"]
    if type(epoch) is not int or not 0 <= epoch <= _BOUND:
        raise ValidationError("invalid ownership epoch")
    if (
        type(created_at_ms) is not int
        or not baseline["observed_at"] <= created_at_ms < baseline["expires_at"]
    ):
        raise ValidationError("the staged baseline must cover the proposal timestamp")
    payload = {
        "qid": operation.id,
        "tenant": registration["tenant"],
        "subject": registration["subject"],
        "workload_id": registration["workload"],
        "delegation": delegation,
        "intent": "Restart the registered instance.",
        "action": action,
        "resources": [upstream_resource],
        "parameters": operation.document["parameters"],
        "dependencies": [],
        "baseline_state": [baseline],
        "requested_completion": "commit_bound",
        "created_at": created_at_ms,
        "workflow": None,
    }
    pid = proposal_digest(payload)
    age = requirement["max_age_seconds"] * 1000
    canonical(age)
    return {
        "status": "UNQUALIFIED",
        "kedgeflow_commit": COMMIT,
        "operation": operation.digest,
        "contract": contract["id"],
        "proposal": payload,
        "proposal_digest": pid,
        "parameters_digest": wire_digest("parameters", payload["parameters"]),
        "registration": {
            "policy": registration["policy"],
            "ownership_epoch": epoch,
            "gateway_audience": registration["gateway_audience"],
            "rule": freshness[0]["rule"],
            "requirement": freshness[0]["id"],
            "evidence": {
                "provider_id": evidence["provider_id"],
                "provider_version": evidence["provider_version"],
                "obligation_id": evidence["obligation_id"],
                "question": evidence["question"],
                "result_schema": evidence["result_schema"],
                "max_age_ms": age,
                "predicate": {
                    "kind": "boolean_equals",
                    "field": "instance_unhealthy",
                    "expected": True,
                },
            },
        },
        "gaps": [
            "protected_restart_descriptor_and_target_unqualified",
            "upstream_evidence_and_policy_registration_unverified",
            "protected_dispatch_and_lineage_unverified",
        ],
    }


def _envelope(raw: str, kind: str) -> dict:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValidationError("duplicate KedgeFlow JSON property")
            result[key] = value
        return result

    try:
        value = json.loads(raw, object_pairs_hook=unique)
    except (ValueError, TypeError) as exc:
        raise ValidationError("invalid external record JSON") from exc
    if (
        not isinstance(value, dict)
        or set(value) != {"profile", "kind", "schema", "key_id", "payload", "signature"}
        or value["kind"] != kind
        or value["profile"] != WIRE
        or value["schema"] != f"{SCHEMA}#/$defs/{_DEFINITIONS[kind]}"
    ):
        raise ValidationError("KedgeFlow envelope must match the exact upstream shape")
    canonical(value)
    validate_payload(kind, value["payload"])
    return value


def admit_frame(
    staged: dict,
    *,
    request_id: str,
    proposal: str,
    descriptor: str,
    manifest: str,
    witnesses: tuple[str, ...],
) -> dict:
    """Format the real admit wire request. Signature verification belongs to upstream."""
    signed_proposal = _envelope(proposal, "proposal")
    ctd = _envelope(descriptor, "ctd")
    witness_manifest = _envelope(manifest, "manifest")["payload"]
    plan = staged["registration"]
    digest = proposal_digest(signed_proposal["payload"])
    if (
        digest != staged["proposal_digest"]
        or witness_manifest["proposal_digest"] != digest
        or witness_manifest["policy"] != plan["policy"]
        or wire_digest("ctd", ctd) != staged["proposal"]["action"]["digest"]
        or ctd["payload"]["ownership_epoch"] != plan["ownership_epoch"]
        or ctd["payload"]["gateway_audience"] != plan["gateway_audience"]
        or len(witnesses) != 1
        or len(witness_manifest["witnesses"]) != 1
    ):
        raise ValidationError(
            "external admission records do not bind the staged proposal and registration"
        )
    witness = _envelope(witnesses[0], "evidence")
    rule = plan["evidence"]
    value = witness["payload"]
    if (
        value["proposal_digest"] != digest
        or value["provider_id"] != rule["provider_id"]
        or value["provider_version"] != rule["provider_version"]
        or value["question_ref"] != rule["question"]
        or value["result_schema"] != rule["result_schema"]
        or value["state_scope"] != staged["proposal"]["resources"]
        or value["state_digest"]
        != staged["proposal"]["baseline_state"][0]["state_digest"]
        or not any(
            entry["obligation_id"] == rule["obligation_id"]
            and entry["execution_relevant"] is True
            and entry["witness"]["id"] == value["wid"]
            and entry["witness"]["schema"] == witness["schema"]
            and entry["expires_at"] == value["expires_at"]
            and entry["witness"]["digest"] == wire_digest("evidence", witness)
            for entry in witness_manifest["witnesses"]
        )
    ):
        raise ValidationError(
            "external witness does not match the staged requirement references"
        )
    return {
        "profile": CONTROL,
        "operation": "admit",
        "request_id": request_id,
        "proposal": proposal,
        "descriptor": descriptor,
        "manifest": manifest,
        "witnesses": list(witnesses),
    }


def issue_frame(
    staged: dict, *, request_id: str, proposal: str, certificate: str
) -> dict:
    upstream_proposal = _envelope(proposal, "proposal")["payload"]
    admission = _envelope(certificate, "certificate")["payload"]
    if (
        proposal_digest(upstream_proposal) != staged["proposal_digest"]
        or admission["proposal_digest"] != staged["proposal_digest"]
        or admission["policy"] != staged["registration"]["policy"]
        or admission["ownership_epoch"] != staged["registration"]["ownership_epoch"]
    ):
        raise ValidationError(
            "external issuance records do not bind the staged proposal"
        )
    return {
        "profile": CONTROL,
        "operation": "issue",
        "request_id": request_id,
        "proposal": proposal,
        "certificate": certificate,
    }
