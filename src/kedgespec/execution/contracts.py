"""Compile a provider-neutral NEC and check one exact local capability profile."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from typing import TYPE_CHECKING

from ..adapters import cedar
from ..compiler.analysis import MandatoryRule, analyze_rule, walk
from ..nir import (
    FreshEvidence,
    RequirementKind,
    TargetPrecondition,
    requirement_payload_data,
)
from ..serialization import (
    ValidationError,
    bytes_digest,
    canonical_json,
    digest,
    validate_structure,
)

if TYPE_CHECKING:
    from ..compiler.pipeline import Compilation

VERSION = "0.4"
EC_ARTIFACT = "execution.contract.json"
ACTION = {"type": "restart_instance", "version": "1"}
FACT = "instance_unhealthy"
_LOCAL_CAPABILITIES = (
    "current_native_authorization",
    "authenticated_fresh_evidence",
    "exact_operation_binding",
    "local_authority_revocation",
    "target_version_precondition",
    "atomic_local_effect_and_receipt",
    "idempotent_operation_and_query",
)


def identity(domain: str, body: object) -> str:
    return digest({"domain": f"kedgespec/{domain}/v0.4", "body": body})


def verify_contract(contract: dict) -> None:
    validate_structure("execution-contract", contract, VERSION)
    if contract["id"] != identity(
        "execution-contract",
        {key: value for key, value in contract.items() if key != "id"},
    ):
        raise ValidationError("execution contract content identity mismatch")
    rules = set(contract["rules"])
    reference_keys = {(item["rule"], item["id"]) for item in contract["requirements"]}
    if (
        len(rules) != len(contract["rules"])
        or len(reference_keys) != len(contract["requirements"])
        or any(rule not in rules for rule, _ in reference_keys)
        or rules.intersection(contract["obligations"])
    ):
        raise ValidationError(
            "execution contract has duplicate or unresolved source rule identities"
        )


def extend(compiled: Compilation, configuration: dict, unit: str) -> Compilation:
    validate_structure("execution-provider-config", configuration, VERSION)
    spec = compiled.spec
    manifest = deepcopy(compiled.manifest)
    artifacts = dict(compiled.artifacts)
    rules: tuple[MandatoryRule, ...] = (*spec.mandates, *spec.hard_policies)
    requirements = []
    unsupported = []
    covered = set()

    def gap(rule: str, code: str, detail: str) -> None:
        unsupported.append({"rule": rule, "code": code, "detail": detail})

    local = configuration["provider"] == "local_sqlite"
    if not local:
        gap(
            "$provider",
            "KEDGEFLOW_UNQUALIFIED",
            "The pinned upstream has no qualified registered restart and trusted health provider.",
        )
    if not spec.mandates:
        gap(
            "$execution",
            "NO_RESTART_MANDATE",
            "No delegated restart action can be installed.",
        )
    if spec.facts.get(FACT) != "boolean":
        gap(
            "$execution",
            "HEALTH_FACT_UNSUPPORTED",
            "The restart profile needs a declared Boolean instance_unhealthy fact.",
        )
    for item in rules:
        facts = set(analyze_rule(item).facts)
        restart_matches = (
            "restart_instance" in item.selector.actions or "*" in item.selector.actions
        )
        if restart_matches and facts - {FACT}:
            gap(
                item.id,
                "UNSUPPORTED_EFFECT_FACT",
                "Only instance_unhealthy can be established at this target.",
            )
        if item in spec.mandates and item.selector.actions != {"restart_instance"}:
            gap(
                item.id,
                "ACTION_SCHEMA_UNSUPPORTED",
                "The effect profile handles only restart_instance@1 mandates.",
            )
        has_fresh = False
        for requirement in item.requirements:
            payload = requirement.payload
            data = requirement_payload_data(payload) if payload is not None else None
            requirements.append(
                {
                    "rule": item.id,
                    "id": requirement.id,
                    "kind": requirement.kind.value,
                    "payload": data,
                }
            )
            supported = False
            if isinstance(payload, FreshEvidence):
                supported = (
                    payload.fact == FACT
                    and payload.subject == "action_resource"
                    and payload.source_profile == configuration["evidence_profile"]
                    and restart_matches
                )
                has_fresh = has_fresh or supported
            elif isinstance(payload, TargetPrecondition):
                names = {
                    node.operand
                    for node in walk(payload.predicate)
                    if node.op == "fact"
                }
                supported = (
                    payload.scope == "action_resource"
                    and payload.boundary == "before_effect"
                    and names <= {FACT}
                    and restart_matches
                )
            if supported and local:
                covered.add((item.id, requirement.id))
            else:
                gap(
                    item.id,
                    "EXECUTION_REQUIREMENT_UNSUPPORTED",
                    f"Requirement {requirement.id!r} lacks exact {requirement.kind} coverage in this profile.",
                )
        if item in spec.mandates and not has_fresh:
            gap(
                item.id,
                "FRESHNESS_COVERAGE_REQUIRED",
                "Each restart mandate needs an exact trusted health requirement.",
            )
    # v0.2 marks all execution requirements as unsupported. Preserve unrelated mandatory errors.
    for entry in manifest["unsupported"]:
        if entry["code"] == "UNSUPPORTED_REQUIREMENT":
            continue
        unsupported.append(entry)
    for item in manifest["assignments"]:
        if (item["rule"], item.get("requirement")) in covered:
            item.update(
                provider=configuration["id"],
                boundary="sqlite_restart_commit",
                assumptions=[
                    "Trusted clock, enrolled issuer and exclusive target transaction."
                ],
                limitations=["Co-located SQLite target only."],
                status="static_compatible",
                gap=None,
            )

    requirements.sort(key=lambda item: (item["rule"], item["id"]))
    mandatory_artifacts = {
        name: bytes_digest(artifacts[name])
        for name in (cedar.POLICIES, cedar.SCHEMA, cedar.BINDINGS)
        if name in artifacts
    }
    enforcement = identity(
        "enforcement-projection",
        {
            "unit": unit,
            "configuration": configuration,
            "action": ACTION,
            "cedar_artifacts": mandatory_artifacts,
            "requirements": requirements,
            "obligations": sorted(item.id for item in spec.obligations),
        },
    )
    body = {
        "version": VERSION,
        "governance": {
            "unit": unit,
            "revision": spec.revision,
            "source_digest": spec.digest,
            "enforcement_digest": enforcement,
        },
        "action": ACTION,
        "provider": configuration["id"],
        "audience": configuration["audience"],
        "principal_binding": "authenticated_principal_and_workload",
        "resource_binding": "resource_incarnation_and_version",
        "parameter_binding": "restart-v1-closed",
        "required_capabilities": sorted(
            set(_LOCAL_CAPABILITIES)
            | {
                row["capability"]
                for row in manifest["assignments"]
                if row.get("requirement")
            }
        ),
        "rules": sorted(item.id for item in rules),
        "requirements": requirements,
        "obligations": sorted(item.id for item in spec.obligations),
        "coordination": "single_target_transaction",
        "outcome": "durable_receipt_and_query_by_exact_operation",
    }
    contract = {"id": identity("execution-contract", body), **body}
    verify_contract(contract)
    capabilities = {
        "nec": VERSION,
        "action": ACTION,
        "evidence_profile": configuration["evidence_profile"],
        "requirements": [
            RequirementKind.FRESH_EVIDENCE.value,
            RequirementKind.TARGET_PRECONDITION.value,
        ]
        if local
        else [],
        "authority": "enrolled_principal_workload_and_epochs"
        if local
        else "upstream_signed_grant_unqualified",
        "revocation": "serialized_before_local_mutation"
        if local
        else "unverified_for_restart",
        "boundary": "sqlite_restart_commit" if local else "unqualified",
        "idempotency": "exact_operation_per_target"
        if local
        else "unverified_for_restart",
        "recovery": "query_original_operation",
        "effect_receipts": local,
    }
    if local and not unsupported and compiled.projection is None:
        gap(
            "$cedar",
            "NO_VERIFIED_CONTROL_PROJECTION",
            "The effect profile requires native Cedar.",
        )
    ready = local and not unsupported
    artifacts[EC_ARTIFACT] = (canonical_json(contract) + "\n").encode("utf-8")
    # Keep v0.2 stateless readiness separate from the optional effect capability.
    for item in manifest["artifacts"]:
        if ready:
            item["status"] = "validated"
    manifest["artifacts"].append(
        {
            "name": EC_ARTIFACT,
            "digest": bytes_digest(artifacts[EC_ARTIFACT]),
            "status": "validated" if ready else "analysis_only",
        }
    )
    manifest["artifacts"].sort(key=lambda item: item["name"])
    manifest["rule_mappings"].extend(
        {"rule": rule, "artifact": EC_ARTIFACT, "target": rule}
        for rule in [*body["rules"], *body["obligations"]]
    )
    manifest["rule_mappings"].sort(
        key=lambda item: (item["rule"], item["artifact"], item["target"])
    )
    manifest.update(
        version=VERSION,
        compiler_version="0.4.0",
        unsupported=unsupported,
        deployment_status="READY_FOR_EFFECT_ADMISSION" if ready else "ANALYSIS_ONLY",
        execution={
            "configuration": configuration,
            "unit": unit,
            "contract": contract["id"],
            "enforcement_digest": enforcement,
            "capability_profile": capabilities,
            "qualification": "LOCAL_REFERENCE" if local else "UNQUALIFIED",
        },
    )
    validate_structure("compilation-manifest", manifest, VERSION)
    return replace(compiled, manifest=manifest, artifacts=artifacts)
