"""Compile a provider-neutral NEC and check one exact local capability profile."""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import replace
from typing import TYPE_CHECKING

from ..adapters import cedar
from ..compiler.analysis import MandatoryRule, analyze_rule, walk
from ..nir import (
    AGGREGATE_VERSION,
    MAX_QUANTITY,
    Approval,
    FreshEvidence,
    HardModality,
    HardPolicy,
    RequirementKind,
    Reservation,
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
from .profiles import RESTART_PROFILE, select

if TYPE_CHECKING:
    from ..compiler.pipeline import Compilation

VERSION = "0.4"
EC_ARTIFACT = "execution.contract.json"
ACTION = {"type": RESTART_PROFILE.action, "version": RESTART_PROFILE.version}
FACT = RESTART_PROFILE.fact
ATOMIC_APPROVAL = "local_atomic_approval"


def _covers(trigger, selector) -> bool:
    return all(
        "*" in outer or inner <= outer
        for outer, inner in (
            (trigger.principals, selector.principals),
            (trigger.actions, selector.actions),
            (trigger.resources, selector.resources),
            (trigger.scopes, selector.scopes),
        )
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
    profile = select(VERSION, configuration)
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
    aggregate = spec.version == AGGREGATE_VERSION and local
    composition = configuration.get("requirement_composition") == ATOMIC_APPROVAL
    approval_rules = []
    if aggregate:
        for budget in spec.budgets.values():
            if budget.accounting != "concurrent_occupancy":
                gap(
                    budget.id,
                    "UNSUPPORTED_ACCOUNTING_MODEL",
                    f"{budget.accounting} needs its own qualified accounting profile.",
                )
        for duty in spec.obligations:
            if duty.trigger.actions != {profile.action} or duty.durable is None:
                gap(
                    duty.id,
                    "UNSUPPORTED_DURABLE_DUTY",
                    "This provider tracks duties triggered by committed restarts.",
                )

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
    if spec.facts.get(profile.fact) != "boolean":
        gap(
            "$execution",
            "HEALTH_FACT_UNSUPPORTED",
            "The restart profile needs a declared Boolean instance_unhealthy fact.",
        )
    for item in rules:
        facts = set(analyze_rule(item).facts)
        restart_matches = (
            profile.action in item.selector.actions or "*" in item.selector.actions
        )
        if restart_matches and facts - {profile.fact}:
            gap(
                item.id,
                "UNSUPPORTED_EFFECT_FACT",
                "Only instance_unhealthy can be established at this target.",
            )
        if item in spec.mandates and item.selector.actions != {profile.action}:
            gap(
                item.id,
                "ACTION_SCHEMA_UNSUPPORTED",
                "The effect profile handles only restart_instance@1 mandates.",
            )
        has_fresh = False
        has_reservation = False
        has_approval = False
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
                    payload.fact == profile.fact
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
                    and names <= {profile.fact}
                    and restart_matches
                )
            elif isinstance(payload, Reservation) and aggregate:
                bound_budget = spec.budgets.get(payload.budget)
                supported = (
                    bound_budget is not None
                    and bound_budget.accounting == "concurrent_occupancy"
                    and payload.unit == bound_budget.unit
                    and payload.scope == "action_resource"
                    and item.selector.scopes == {bound_budget.scope}
                    and restart_matches
                    and payload.quantity.op == "literal"
                    and type(payload.quantity.operand) is int
                    and 0 < payload.quantity.operand <= MAX_QUANTITY
                    and (
                        not isinstance(item, HardPolicy)
                        or item.modality is HardModality.MUST
                    )
                )
                has_reservation = has_reservation or supported
            elif isinstance(payload, Approval) and composition:
                supported = (
                    aggregate
                    and payload.binding == "exact_action"
                    and payload.authority != "*"
                    and item in spec.mandates
                    and item.selector.actions == {profile.action}
                    and len(item.selector.scopes) == 1
                    and "*" not in item.selector.scopes
                )
                has_approval = has_approval or supported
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
        if aggregate and item in spec.mandates and not has_reservation:
            gap(
                item.id,
                "RESERVATION_COVERAGE_REQUIRED",
                "Every aggregate restart mandate requires a scoped coordinated reservation.",
            )
        if has_approval:
            approval_rules.append(item.id)
            if not (
                aggregate
                and has_fresh
                and has_reservation
                and any(
                    duty.durable is not None and _covers(duty.trigger, item.selector)
                    for duty in spec.obligations
                )
            ):
                gap(
                    item.id,
                    "COMPOSITION_BOUNDARY_UNRESOLVED",
                    "An approved mandate needs its own covered freshness and reservation requirements and a durable duty covering its selector.",
                )
    if composition and not approval_rules:
        gap(
            "$execution",
            "COMPOSITION_APPROVAL_REQUIRED",
            "The composed profile requires an exact approval on a concrete restart mandate.",
        )
    jointly_compatible = composition and local and not unsupported
    # v0.2 marks all execution requirements as unsupported. Preserve unrelated mandatory errors.
    for entry in manifest["unsupported"]:
        if entry["code"] == "UNSUPPORTED_REQUIREMENT" or (
            aggregate
            and entry["code"] in {"UNSUPPORTED_OBLIGATION", "COORDINATOR_REQUIRED"}
        ):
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

    if aggregate:
        duty_ids = {duty.id for duty in spec.obligations}
        for item in manifest["assignments"]:
            if (
                item["rule"] in duty_ids
                and item["boundary"] == "committed_effect_trace"
            ):
                item.update(
                    provider=configuration["id"],
                    boundary="sqlite_restart_commit",
                    status="static_compatible",
                    gap=None,
                    assumptions=[
                        "The authoritative clock and enrolled recovery verifier are available."
                    ],
                    limitations=["Escalation delivery requires an external consumer."],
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
            **(
                {
                    "aggregate": [
                        budget.to_dict()
                        for budget in sorted(spec.budgets.values(), key=lambda b: b.id)
                    ],
                    "durable_definitions": [
                        rule
                        for rule in sorted(
                            json.loads(artifacts["source.nir.json"])["obligations"],
                            key=lambda rule: rule["id"],
                        )
                    ],
                }
                if aggregate
                else {}
            ),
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
            set(profile.capabilities)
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
    if aggregate:
        capabilities["requirements"].append("reservation")
        capabilities["aggregate"] = {
            "accounting": "concurrent_occupancy",
            "quantity": "positive_safe_integer",
            "scope": "one_workspace_database",
            "authority": "operation_actor_and_policy_epochs",
            "coupling": "reservation_commit_target_receipt_and_duty_same_transaction",
            "release": "verified_target_recovery_or_proven_unused",
            "recovery": "reconcile_original_sqlite_operation",
        }
    if composition and approval_rules:
        capabilities["requirements"].append("approval")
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
    if composition or any(row["kind"] == "approval" for row in requirements):
        manifest["execution"]["composition"] = {
            "profile": ATOMIC_APPROVAL if composition else None,
            "status": "QUALIFIED_ATOMIC_COMPOSITION"
            if ready
            else "JOINT_COMPATIBILITY"
            if jointly_compatible
            else "UNSUPPORTED_OR_UNRESOLVED",
            "jointly_compatible": jointly_compatible,
            "boundary": "sqlite_restart_commit" if jointly_compatible else None,
            "rules": sorted(approval_rules),
            "requirements": [
                {
                    "rule": row["rule"],
                    "requirement": row["id"],
                    "kind": row["kind"],
                    "status": "INDIVIDUAL_COMPATIBILITY"
                    if (row["rule"], row["id"]) in covered
                    else "UNSUPPORTED_OR_UNRESOLVED",
                }
                for row in requirements
            ],
        }
    validate_structure("compilation-manifest", manifest, VERSION)
    return replace(compiled, manifest=manifest, artifacts=artifacts)
