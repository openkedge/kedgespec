"""Project the bounded SQL leaf profile into KedgeFlow's native admission ABI."""

from __future__ import annotations

from cedarpy import Schema, validate_policies

from ...compiler.analysis import analyze_rule
from ...execution.profiles import ActionProfile, pinned_schema
from ...expressions import UNKNOWN
from ...nir import Action, FreshEvidence, HardModality, HardPolicy
from ...serialization import ValidationError, canonical_json
from . import COMMIT, canonical, wire_digest

PROFILE = "KF-POSTGRES-LEAF-0.1-draft"
DISTRIBUTED_PROFILE = "KF-POSTGRES-ACK-AUTHORITY-0.1-draft"
DISTRIBUTED_COMMIT = "493989c606a0e51b81c2d0af36b86a26ade47e6f"
CEDAR_PROFILE = "KF-CEDAR-LEAF-0.1-draft"
POLICY = "kedgeflow.policy.cedar"
REGISTRATION = "kedgeflow.registration.json"
RESULT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "available_slots": {"type": "integer"},
        "minimum_after": {"type": "integer"},
        "version": {"type": "string"},
        "satisfied": {"type": "boolean"},
    },
    "required": ["available_slots", "minimum_after", "version", "satisfied"],
}
PREDICATES = [{"kind": "integer_at_least", "field": "available_slots", "minimum": 2}]


def scoped_action(configuration: dict) -> Action:
    return Action(
        principal=configuration["principal"],
        type=configuration["action"]["id"],
        resource=configuration["resource"]["id"],
        scope=configuration["scope"],
    )


def evidence_definition(config: dict, max_age_ms: int) -> dict:
    evidence = config["evidence"]
    return {
        "obligation": {
            "predicate_digest": wire_digest("evidence-predicate", PREDICATES),
            "stage": "jit",
            "execution_relevant": True,
        },
        "provider_id": evidence["provider_id"],
        "provider_version": evidence["provider_version"],
        "keys": {evidence["signer"]["key_id"]: evidence["signer"]["public_key_hex"]},
        "question": evidence["question"],
        "result_schema_ref": evidence["result_schema_ref"],
        "result_schema": RESULT_SCHEMA,
        "max_age_ms": max_age_ms,
        "predicates": PREDICATES,
    }


def project(
    spec,
    config: dict,
    profile: ActionProfile,
    descriptor: dict,
    gap,
    *,
    composition=None,
    native_mappings=(),
) -> tuple:
    """Lower only rules decidable from this scope and a globally required verified fact."""
    action = scoped_action(config)
    covered = set()
    ages: set[int] = set()
    policies: dict[str, bool | None] = {}
    has_permit = False

    def fact(name):
        return True if name == profile.fact else UNKNOWN

    for rule in (*spec.mandates, *spec.hard_policies):
        if not rule.selector.matches(action):
            continue
        if set(analyze_rule(rule).facts) - {profile.fact}:
            gap(
                rule.id,
                "UNTRUSTED_MANDATORY_PREDICATE",
                "A mandatory predicate uses a fact outside the native discharge.",
            )
        fresh = False
        for requirement in rule.requirements:
            if (rule.id, requirement.id) in native_mappings:
                continue
            payload = requirement.payload
            if (
                isinstance(payload, FreshEvidence)
                and payload.fact == profile.fact
                and payload.subject == "action_resource"
                and payload.source_profile == config["evidence"]["source_profile"]
                and payload.max_age_seconds <= 9007199254740
            ):
                fresh = True
                ages.add(payload.max_age_seconds)
                covered.add((rule.id, requirement.id))
            else:
                gap(
                    rule.id,
                    "EXECUTION_REQUIREMENT_UNSUPPORTED",
                    f"Requirement {requirement.id!r} has no exact SQL leaf mapping.",
                )
        guard = rule.when.evaluate(fact, action)
        if isinstance(rule, HardPolicy):
            if guard is False:
                policies[rule.id] = None
                continue
            condition = rule.condition.evaluate(fact, action)
            if guard is UNKNOWN or condition is UNKNOWN:
                gap(
                    rule.id,
                    "UNTRUSTED_MANDATORY_PREDICATE",
                    "The hard rule cannot be decided by the mapped scope and verified discharge.",
                )
                continue
            denied = (
                condition if rule.modality == HardModality.MUST_NOT else not condition
            )
            policies[rule.id] = False if denied else None
            continue
        if not fresh or rule.when.evaluate(lambda _: False, action) is not False:
            gap(
                rule.id,
                "FRESHNESS_COVERAGE_REQUIRED",
                "Each matching mandate must depend on the same exact positive fresh evidence discharge.",
            )
        if guard is UNKNOWN or rule.when.evaluate(lambda _: UNKNOWN, action) is True:
            gap(
                rule.id,
                "UNTRUSTED_MANDATORY_PREDICATE",
                "The mandate cannot be preserved by the single verified discharge.",
            )
        elif guard is True:
            has_permit = True
            policies[rule.id] = True

    for rule in spec.obligations:
        if rule.trigger.matches(action) and (composition is None or rule.durable):
            gap(
                rule.id,
                "UNSUPPORTED_DURABLE_DUTY",
                "The selected profile has no verified fulfillment or escalation adapter for this duty."
                if rule.durable
                else "This leaf does not discharge post-effect duties.",
            )
    if spec.facts.get(profile.fact) != "boolean" or not has_permit or len(ages) != 1:
        gap(
            "$execution",
            "INCOMPATIBLE_DISCHARGE",
            "SQL readiness requires an applicable mandate and one exact Boolean fact and freshness limit.",
        )
    if config["revocation"] != (
        "at_target_commit" if composition else "before_protected_dispatch"
    ):
        gap(
            "$provider",
            "REVOCATION_BOUNDARY_UNSUPPORTED",
            "Native control revalidates before dispatch; PostgreSQL enforces expiry, incarnation, version and fence at commit.",
        )
    if config["parameter_schema_digest"] != wire_digest(
        "parameter-schema", descriptor["parameter_schema"]
    ):
        gap(
            "$provider",
            "PARAMETER_SCHEMA_MISMATCH",
            "The pinned CTD must use the exact SQL parameter schema.",
        )
    if config["evidence"]["result_schema_ref"]["digest"] != wire_digest(
        "result-schema", RESULT_SCHEMA
    ):
        gap(
            "$provider",
            "EVIDENCE_SCHEMA_MISMATCH",
            "The evidence reference must carry the exact registered capacity result schema.",
        )

    obligation_id = config["evidence"]["obligation_id"]
    obligations = (
        {obligation_id: evidence_definition(config, min(ages) * 1000)} if ages else {}
    )
    obligation_pin = wire_digest(
        "obligation-manifest", {"profile": CEDAR_PROFILE, "obligations": obligations}
    )
    tenant, subject, resource = config["tenant"], config["subject"], config["resource"]
    principal_uid = wire_digest("cedar-subject", {"tenant": tenant, "subject": subject})
    resource_uid = wire_digest(
        "cedar-resource", {"tenant": tenant, "resource": resource}
    )
    scope = (
        f'principal == KedgeFlow::Subject::"{principal_uid}", '
        'action == KedgeFlow::Action::"admit", '
        f'resource == KedgeFlow::Resource::"{resource_uid}"'
    )
    context = {
        "tenant": tenant,
        "subject_issuer": subject["iss"],
        "subject_id": subject["sub"],
        "workload_id": config["workload"],
        "action_id": action["type"],
        "action_version": profile.version,
        "descriptor_digest": config["descriptor_digest"],
        "resource_id": resource["id"],
        "resource_incarnation": resource["incarnation"],
        "audience": config["audience"],
        "conflict_domain": config["conflict_domain"],
        "policy_epoch": config["policy_epoch"],
        "ownership_epoch": config["ownership_epoch"],
        "obligation_manifest_digest": obligation_pin,
    }
    checks = [
        f"context.{key} == {canonical(value).decode()}"
        for key, value in context.items()
    ]
    checks.append(f"context.obligation_ids.contains({canonical_json(obligation_id)})")
    matches = " &&\n    ".join(checks)
    schema = pinned_schema("cedar-leaf")
    # Stable policy annotations trace source rule IDs without injecting Cedar syntax.
    source_map = {}
    statements = []
    for rule_id, permit in sorted(policies.items()):
        if permit is None:
            source_map[rule_id] = "verified_scope_and_discharge"
            continue
        annotation = wire_digest("source-rule", rule_id)
        source_map[rule_id] = annotation
        keyword = "permit" if permit else "forbid"
        statements.append(
            f'@id("{annotation}")\n{keyword}({scope}) when {{\n    {matches}\n}};\n'
        )
    policy = "\n".join(statements)
    if composition:
        # KedgeFlow hashes the exact Cedar text in its policy definition.
        policy = f"// KedgeSpec scoped mandatory semantics {composition['mandatory_digest']}\n{policy}"
    try:
        validation = validate_policies(
            policy, Schema.from_json_str(canonical_json(schema))
        )
    except (ValueError, RuntimeError) as exc:
        raise ValidationError(
            f"invalid native KedgeFlow Cedar projection: {exc}"
        ) from exc
    if not validation.validation_passed:
        raise ValidationError(
            f"invalid native KedgeFlow Cedar projection: {validation}"
        )
    definition = {
        "tenant": tenant,
        "policy_id": config["policy_id"],
        "cedar": policy,
        "obligation_manifest_digest": obligation_pin,
        "max_certificate_lifetime_ms": config["max_certificate_lifetime_ms"],
    }
    policy_pin = wire_digest(
        "policy", {"profile": CEDAR_PROFILE, "definition": definition, "schema": schema}
    )
    registration = {
        "upstream_commit": DISTRIBUTED_COMMIT if composition else COMMIT,
        "profile": DISTRIBUTED_PROFILE if composition else PROFILE,
        "policy_definition": definition,
        "policy": {
            "id": config["policy_id"],
            "epoch": config["policy_epoch"],
            "digest": policy_pin,
        },
        "obligation_manifest": {"profile": CEDAR_PROFILE, "obligations": obligations},
        "scope": {
            "tenant": tenant,
            "subject": subject,
            "workload": config["workload"],
            "required_scope": config["required_scope"],
            "resource": resource,
            "expected_version": str(config["registered_expected_version"]),
            "action": {**descriptor["action"], "digest": config["descriptor_digest"]},
            "parameter_schema_digest": config["parameter_schema_digest"],
            "audience": config["audience"],
            "conflict_domain": config["conflict_domain"],
            "ownership_epoch": config["ownership_epoch"],
        },
    }
    return policy, registration, source_map, covered


def stage_proposal(
    compiled, document: dict, *, delegation: dict, baseline: dict, created_at_ms: int
) -> dict:
    """Bind exact native proposal inputs for an enrolled Agent Adapter to sign."""
    import json

    from ...execution.portable_operations import validate_operation
    from . import proposal_digest

    op = validate_operation(compiled, document)
    registration = json.loads(compiled.artifacts[REGISTRATION])
    scope = registration["scope"]
    payload = {
        "qid": op["id"],
        "tenant": scope["tenant"],
        "subject": scope["subject"],
        "workload_id": scope["workload"],
        "delegation": delegation,
        "intent": "Set the reservation on one registered resource.",
        "action": scope["action"],
        "resources": [scope["resource"]],
        "parameters": op["parameters"],
        "dependencies": [],
        "baseline_state": [baseline],
        "requested_completion": "dispatch_bound",
        "created_at": created_at_ms,
        "workflow": None,
    }
    proposal = proposal_digest(payload)
    if (
        baseline["resource"] != scope["resource"]
        or baseline["version"] != str(op["resource"]["expected_version"])
        or not baseline["observed_at"] <= created_at_ms < baseline["expires_at"]
        or not created_at_ms < delegation["expires_at"]
        or scope["required_scope"] not in delegation["scopes"]
    ):
        raise ValidationError(
            "delegation and baseline do not bind the staged SQL operation"
        )
    return {
        "operation": op["digest"],
        "proposal": payload,
        "proposal_digest": proposal,
        "parameters_digest": wire_digest("parameters", op["parameters"]),
    }
