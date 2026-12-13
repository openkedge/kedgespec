"""Reviewed M22 registrations and exact mappings for the PostgreSQL adapter."""

from ...execution.profiles import identity
from ...nir import Approval, FreshEvidence, Reservation, requirement_payload_data
from ...serialization import ValidationError, validate_structure

COMMIT = "80be19d12e60b9727db367807d460f9d7495894d"
REVIEW = "sha256:b34296e9bb6f504dcc67cde167124ce5e6d36415b3286e6a68b5a8c4d706a1e1"
TERMINAL = "KF-POSTGRES-TERMINAL-RESOLUTION-0.1-draft"
WITNESSES = "KF-POSTGRES-WITNESS-SET-0.1-draft"
OCCUPANCY = "KF-POSTGRES-SHARED-OCCUPANCY-0.1-draft"
OBSERVED_VERSION = "KF-POSTGRES-OPERATION-WITNESS-0.1-draft"
SUCCESSOR_PREFIX = "kf-postgres-terminal-v1:"

# Each closed tier refers to its executed joint issuer/target campaign, rather
# than combining separately qualified entries in the upstream manifest.
TIERS = {
    "terminal": (
        (TERMINAL,),
        "sha256:0e71ebc417ec1e4a6a0a66e2b19f12a36a044d03ca29aadefd1c3debd129bd3d",
    ),
    "witnesses": (
        (TERMINAL, WITNESSES),
        "sha256:9c3715303ac641fd5172a75714eb190d2fecbcba763e7f399df90294f2b29dee",
    ),
    "occupancy": (
        (TERMINAL, WITNESSES, OCCUPANCY),
        "sha256:0dbb08c547701fb9d4079560a98bb69dc5b0f2a543d9dc93a7b91d9200ef443c",
    ),
}


def catalog():
    return {
        "id": "kedgeflow-postgresql-m22",
        "artifact": COMMIT,
        "review": REVIEW,
        "action": {"id": "postgres.reservation.set.v1", "version": "1.0"},
        "installed": "adapter_only",
        "compatibility": "requires_explicit_scoped_enrollment_and_compilation",
        "qualification": "DISPOSABLE_UPSTREAM",
        "hosted": "NOT_RUN",
        "cross_host": "BLOCKED_REMOTE_ENVIRONMENT",
        "boundary": "one acknowledged PostgreSQL writer; independent etcd issuance and consumer journal",
        "profiles": {
            name: {"native_profiles": list(profiles), "joint_evidence": evidence}
            for name, (profiles, evidence) in TIERS.items()
        },
        "consumer": "signed historical fulfillment and deduplicated escalation outbox",
        "required_enrollment": [
            "exact action descriptor, resource incarnation and target audience",
            "scoped source, resolver and terminal reader",
            "peer issuer roles and current epochs for witnesses",
            "provider budget, resource weight, accounting epoch and delegated ceiling for occupancy",
        ],
        "unsupported": [
            "split-store effect and consumption",
            "normative reservation lease expiry at the protected boundary",
            "independent-host qualification",
            "native exactly-once escalation delivery",
        ],
    }


def register(config):
    value = config["external_composition"]
    validate_structure("external-composition-enrollment", value, "0.5")
    if (
        value["artifact"] != COMMIT
        or value["review"] != REVIEW
        or value["tier"] not in TIERS
        or "target_audience" not in config
    ):
        raise ValidationError(
            "external composition requires an exact reviewed joint profile and acknowledged target"
        )
    profiles, evidence = TIERS[value["tier"]]
    if ("witnesses" in value) != (WITNESSES in profiles) or (
        ("budget" in value) != (OCCUPANCY in profiles)
    ):
        raise ValidationError(
            "enrollment fields differ from the reviewed joint profile"
        )
    if "witnesses" in value and (
        value["witnesses"]["approval"]["issuer"]
        == value["witnesses"]["evidence"]["issuer"]
    ):
        raise ValidationError("approval and evidence require distinct enrolled issuers")
    budget = value.get("budget")
    if budget and (
        budget["resource"] != config["resource"]
        or budget["scope"] != config["scope"]
        or config["principal"] not in budget["allocations"]
        or any(
            item["ceiling"] > budget["ceiling"]
            for item in budget["allocations"].values()
        )
        or len({item["login"] for item in budget["allocations"].values()})
        != len(budget["allocations"])
    ):
        raise ValidationError(
            "accounting enrollment differs from the exact resource and delegation"
        )
    record = {
        **value,
        "native_profiles": list(profiles),
        "joint_evidence": evidence,
        "qualification": "DISPOSABLE_UPSTREAM",
        "composition": "external_atomic_effect"
        if WITNESSES in profiles
        else "external_terminal_recovery",
        "boundary": "acknowledged-postgres-resource",
        "authority": "independent_native_admission_issuance_and_broker",
        "consumption": "postgresql_effect_transaction"
        if WITNESSES in profiles
        else None,
        "accounting": "provider_owned_weighted_occupancy"
        if OCCUPANCY in profiles
        else None,
        "outcome": ["COMMITTED", "TERMINAL_NON_COMMIT", "UNKNOWN"],
        "recovery": "authenticated_target_read_and_durable_single_successor_selection",
        "scope": {
            key: config[key]
            for key in (
                "id",
                "tenant",
                "scope",
                "resource",
                "target_audience",
                "descriptor_digest",
            )
        },
    }
    return {"id": identity("external-composition-enrollment", record), **record}


def coverage(spec, enrollment, rules, gap):
    """Match exact requirements; Cedar continues to verify admission evidence."""
    mapped = {}
    witnesses = enrollment.get("witnesses")
    budget = enrollment.get("budget")
    for budget_id, declared in spec.budgets.items():
        detail = "No enrolled provider budget matches the declaration."
        if budget and declared.to_dict() | {"ttl_seconds": None} == {
            "id": budget["id"],
            "scope": budget["scope"],
            "unit": budget["unit"],
            "limit": budget["ceiling"],
            "accounting": "concurrent_occupancy",
            "ttl_seconds": None,
            "release": "verified_target_recovery",
            "ceilings": {p: x["ceiling"] for p, x in budget["allocations"].items()},
        }:
            detail = "The provider enforces occupancy but has no protected reservation lease deadline."
        gap(budget_id, "EXTERNAL_BUDGET_NOT_EQUIVALENT", detail)
    for rule in rules:
        per_rule = set()
        for requirement in rule.requirements:
            payload = requirement.payload
            mapping = None
            if isinstance(payload, Approval) and witnesses:
                approved = witnesses["approval"]
                if (payload.approval_type, payload.authority, payload.binding) == (
                    approved["type"],
                    approved["issuer"],
                    "exact_action",
                ):
                    mapping = "approval"
            elif (
                isinstance(payload, FreshEvidence)
                and payload.source_profile == OBSERVED_VERSION
            ):
                if witnesses:
                    observed = witnesses["evidence"]
                    if (
                        payload.fact == observed["fact"]
                        and spec.facts.get(payload.fact) == "integer"
                        and payload.subject == "action_resource"
                        and observed["max_lifetime_ms"]
                        <= payload.max_age_seconds * 1000
                    ):
                        mapping = "observed_version"
            elif isinstance(payload, Reservation) and budget and not spec.budgets:
                if requirement_payload_data(payload) == {
                    "budget": budget["id"],
                    "unit": budget["unit"],
                    "scope": "action_resource",
                    "quantity": {
                        "op": "literal",
                        "type": "integer",
                        "value": budget["quantity"],
                    },
                }:
                    mapping = "occupancy"
            if mapping:
                if mapping in per_rule:
                    gap(
                        rule.id,
                        "DUPLICATE_NATIVE_REQUIREMENT",
                        f"{requirement.id} duplicates {mapping}.",
                    )
                mapped[(rule.id, requirement.id)] = mapping
                per_rule.add(mapping)
        # This tier always requires both members even when no policy mentions one.
        # A narrower scope can ask for the terminal-only enrollment instead.
        if (
            witnesses
            and rule in spec.mandates
            and not {"approval", "observed_version"} <= per_rule
        ):
            gap(
                rule.id,
                "INCOMPLETE_NATIVE_WITNESS_SET",
                "The reviewed witness set needs exact approval and effect-bound version evidence.",
            )
        if budget and rule in spec.mandates and "occupancy" not in per_rule:
            gap(
                rule.id,
                "UNBOUND_PROVIDER_OCCUPANCY",
                "This tier requires one exact provider occupancy requirement.",
            )
    return mapped
