"""Build the portable NEC, then bind it to a separately versioned provider."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from typing import TYPE_CHECKING

from ..adapters.kedgeflow import m22, reservation
from ..compiler.analysis import MandatoryRule
from ..expressions import expression_data
from ..nir import HardPolicy, requirement_payload_data
from ..serialization import ValidationError, bytes_digest, validate_structure
from .contracts import EC_ARTIFACT
from .profiles import VERSION, identity, select

if TYPE_CHECKING:
    from ..compiler.pipeline import Compilation

DESCRIPTOR = "action.descriptor.json"
BINDING = "provider.binding.json"
COMPOSITION = "execution.composition.json"


def _mandatory(rule: MandatoryRule) -> dict:
    result = {"rule": rule.id, "when": expression_data(rule.when)}
    if isinstance(rule, HardPolicy):
        result.update(
            modality=rule.modality.value, condition=expression_data(rule.condition)
        )
    else:
        result["modality"] = "MAY"
    return result


def extend(compiled: Compilation, config: dict, unit: str) -> Compilation:
    from ..compiler.pipeline import _json_bytes

    validate_structure("external-provider-config", config, VERSION)
    profile = select(VERSION, config)
    spec = compiled.spec
    descriptor = profile.descriptor()
    manifest = deepcopy(compiled.manifest)
    artifacts = dict(compiled.artifacts)
    unsupported: list[dict] = []

    def gap(rule: str, code: str, detail: str) -> None:
        unsupported.append({"rule": rule, "code": code, "detail": detail})

    enrollment = None
    if "external_composition" in config:
        try:
            enrollment = m22.register(config)
        except ValidationError as exc:
            gap("$provider", "UNSUPPORTED_JOINT_PROFILE", str(exc))
    if spec.budgets and not enrollment:
        gap(
            "$provider",
            "UNSUPPORTED_AGGREGATE_PROFILE",
            "The SQL leaf sets a single row value without shared accounting.",
        )
    if spec.version not in (("0.2", "0.6") if enrollment else ("0.2",)):
        gap(
            "$execution",
            "TYPED_REQUIREMENTS_REQUIRED",
            "Portable execution requires typed NIR v0.2.",
        )
    action = reservation.scoped_action(config)
    mandatory_rules: tuple[MandatoryRule, ...] = (*spec.mandates, *spec.hard_policies)
    rules = sorted(
        (rule for rule in mandatory_rules if rule.selector.matches(action)),
        key=lambda rule: rule.id,
    )
    native_mappings = m22.coverage(spec, enrollment, rules, gap) if enrollment else {}
    requirements = [
        {
            "rule": rule.id,
            "id": value.id,
            "kind": value.kind.value,
            "payload": requirement_payload_data(value.payload)
            if value.payload is not None
            else None,
        }
        for rule in rules
        for value in sorted(rule.requirements, key=lambda item: item.id)
    ]
    duties = sorted(
        (rule for rule in spec.obligations if rule.trigger.matches(action)),
        key=lambda rule: rule.id,
    )
    duty_ids = [rule.id for rule in duties]
    distributed = "target_audience" in config
    triggers = (
        [
            {
                "rule": rule.id,
                "responsible": rule.responsible_principal or action["principal"],
                "outcome": rule.outcome,
                "deadline_seconds": rule.deadline_seconds,
                "violation_disposition": rule.violation_disposition,
            }
            for rule in duties
        ]
        if distributed
        else None
    )
    mandatory = identity(
        "mandatory-semantics",
        {
            "action": action,
            "rules": [_mandatory(rule) for rule in rules],
            "requirements": requirements,
            "obligations": triggers if distributed else duty_ids,
            **({"target_audience": config["target_audience"]} if distributed else {}),
            **({"external_enrollment": enrollment["id"]} if enrollment else {}),
        },
    )
    composition = (
        {"mandatory_digest": mandatory, "triggers": triggers} if distributed else None
    )
    policy, registration, source_map, covered = reservation.project(
        spec,
        config,
        profile,
        descriptor,
        gap,
        composition=composition,
        native_mappings=native_mappings,
    )
    if enrollment:
        registration.update(upstream_commit=enrollment["artifact"])
    body = {
        "version": VERSION,
        "action_descriptor": descriptor["id"],
        "governance": {
            "unit": unit,
            "revision": spec.revision,
            "source_digest": spec.digest,
            "mandatory_digest": mandatory,
        },
        "rules": [rule.id for rule in rules],
        "requirements": requirements,
        "obligations": duty_ids,
        "required_capabilities": descriptor["required_capabilities"],
        "effect_boundary": profile.boundary,
        "reconciliation": profile.outcome,
    }
    contract = {"id": identity("execution-contract", body), **body}
    validate_structure("execution-contract", contract, VERSION)
    enforcement = identity(
        "external-enforcement",
        {
            "unit": unit,
            "descriptor": descriptor["id"],
            "mandatory": mandatory,
            "registration": registration,
        },
    )
    binding_body = {
        "version": VERSION,
        "profile": registration["profile"],
        "upstream_commit": registration["upstream_commit"],
        "action_descriptor": descriptor["id"],
        "configuration": config,
        "authority": "native_control_admission_issuance_gateway_and_broker",
        "effect_boundary": "fenced_conditional_postgresql_transaction",
        "revocation": "acknowledged_target_commit"
        if distributed
        else "current_control_before_protected_dispatch",
        "idempotency": "native_attempt_identity_and_per_resource_fence",
        "recovery": "authenticated_original_attempt_outcome_query",
        "qualification": "UNQUALIFIED",
        "evidence": "registered_ed25519_witness_with_server_predicate",
        "enforcement_digest": enforcement,
    }
    binding = {"id": identity("provider-binding", binding_body), **binding_body}
    validate_structure("provider-binding", binding, VERSION)

    emitted = {
        DESCRIPTOR: _json_bytes(descriptor),
        EC_ARTIFACT: _json_bytes(contract),
        BINDING: _json_bytes(binding),
    }
    if composition is not None:
        record = {
            "profile": "external-postgres-composition/0.1",
            "governance": body["governance"],
            "contract": contract["id"],
            "coverage": {
                "admission": "native scoped Cedar and signed evidence current at admission",
                "effect": "exact enrolled target; authority, resource mutation, receipt and event share a transaction",
                "delivery": "at-least-once provider cursor and durable downstream trigger creation",
                "reconciliation": "original attempt only; missing receipt keeps liability unknown",
                "shared_consumption": "unsupported",
                "shared_accounting": "unsupported",
                "terminal_noncommit_and_reissue": "unsupported",
            },
            **composition,
        }
        if enrollment:
            record.update(
                profile="external-postgres-composition/0.2",
                enrollment=enrollment,
                native_requirements=[
                    {"rule": rule, "requirement": requirement, "member": member}
                    for (rule, requirement), member in sorted(native_mappings.items())
                ],
                coverage={
                    **record["coverage"],
                    "reconciliation": enrollment["recovery"],
                    "shared_consumption": enrollment["consumption"] or "unsupported",
                    "shared_accounting": enrollment["accounting"] or "unsupported",
                    "terminal_noncommit_and_reissue": enrollment["outcome"],
                },
            )
        emitted[COMPOSITION] = _json_bytes(record)
    if not unsupported:
        emitted.update(
            {
                reservation.POLICY: policy.encode("utf-8"),
                reservation.REGISTRATION: _json_bytes(registration),
            }
        )
    artifacts.update(emitted)
    manifest["artifacts"].extend(
        {
            "name": name,
            "digest": bytes_digest(data),
            "status": "analysis_only" if unsupported else "validated",
        }
        for name, data in emitted.items()
    )
    manifest["artifacts"].sort(key=lambda item: item["name"])
    manifest["rule_mappings"].extend(
        {"rule": item, "artifact": EC_ARTIFACT, "target": item}
        for item in (*body["rules"], *duty_ids)
    )
    manifest["rule_mappings"].extend(
        {"rule": rule, "artifact": COMPOSITION, "target": rule}
        for rule in duty_ids
        if distributed and not unsupported
    )
    if not unsupported:
        manifest["rule_mappings"].extend(
            {"rule": rule, "artifact": reservation.POLICY, "target": target}
            for rule, target in source_map.items()
        )
        manifest["rule_mappings"].extend(
            {"rule": rule, "artifact": COMPOSITION, "target": f"{member}/{requirement}"}
            for (rule, requirement), member in sorted(native_mappings.items())
        )
        manifest["rule_mappings"].extend(
            {
                "rule": rule,
                "artifact": reservation.REGISTRATION,
                "target": f"{config['evidence']['obligation_id']}/{requirement}",
            }
            for rule, requirement in sorted(covered)
        )
    manifest["rule_mappings"].sort(
        key=lambda row: (row["rule"], row["artifact"], row["target"])
    )
    mandatory_ids = set(body["rules"]) | set(duty_ids)
    for row in manifest["assignments"]:
        if row["rule"] in mandatory_ids and not unsupported:
            row.update(
                provider=config["id"],
                boundary="durable_effect_consumer"
                if distributed and row["rule"] in duty_ids
                else "native_kedgeflow_control",
                assumptions=[
                    "Exact registered tenant, actor, workload, resource and CTD scope."
                ],
                limitations=[
                    "The deployment requires exact installed enrollment and scoped native observation."
                    if enrollment
                    else "Single SQL leaf and one verified evidence discharge."
                ],
                status="static_compatible",
                gap=None,
            )
    manifest.update(
        version=VERSION,
        compiler_version="0.5.0",
        unsupported=unsupported,
        deployment_status="ANALYSIS_ONLY"
        if unsupported
        else "READY_FOR_EXTERNAL_STATIC_PROFILE",
        execution={
            "configuration": config,
            "unit": unit,
            "contract": contract["id"],
            "enforcement_digest": enforcement,
            "action_descriptor": descriptor["id"],
            "binding": binding["id"],
            "qualification": "UNQUALIFIED",
        },
    )
    manifest["assurance"].update(
        static_validation="EXTERNAL_PROJECTION_GAPS"
        if unsupported
        else "NATIVE_KEDGEFLOW_CEDAR_ABI",
        behavioral_conformance="UNQUALIFIED",
    )
    validate_structure("compilation-manifest", manifest, VERSION)
    return replace(compiled, manifest=manifest, artifacts=artifacts)
