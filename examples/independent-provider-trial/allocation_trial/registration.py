"""Translate this application's reviewed installation inputs into public SDK records."""

import json
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from kedgespec.execution.extension import Registry, descriptor, registration_pin
from kedgespec.serialization import ValidationError, digest

from . import provider

HERE = Path(__file__).resolve().parent
ARTIFACT = HERE / "provider.py"
ACTION = "resource.allocate_capacity"
PROVIDER = "local-allocation-trial"


def read(name):
    return json.loads((HERE / f"{name}.json").read_bytes())


def file_digest(path):
    return "sha256:" + sha256(path.read_bytes()).hexdigest()


def review():
    declaration = read("governance")
    capability_names = [
        "local_credential_epoch",
        "native_cedar",
        "exact_single_use_approval",
        "durable_receipt_and_duty",
    ]
    action = descriptor(
        action=ACTION,
        version="1",
        parameters={
            "type": "object",
            "additionalProperties": False,
            "required": ["units"],
            "properties": {"units": {"type": "integer", "minimum": 1, "maximum": 8}},
        },
        facts=declaration["facts"],
        capabilities=capability_names,
        outcome={
            "type": "object",
            "additionalProperties": False,
            "required": ["disposition"],
            "properties": {
                "disposition": {
                    "type": "string",
                    "enum": ["COMMITTED", "NO_EFFECT", "UNKNOWN"],
                }
            },
        },
    )
    manifest = {
        "version": "0.1",
        "provider": PROVIDER,
        "implementation": file_digest(ARTIFACT),
        "implementation_version": "1",
        "action": action["action"],
        "descriptor": action["id"],
        "profiles": ["0.6"],
        "capabilities": capability_names,
        "audience": "allocation-trial",
        "trust_boundary": "conditional_target_commit",
    }
    high_impact = declaration["mandates"][1]
    scope = high_impact["selector"]
    qualification = {
        "version": "0.1",
        "provider": digest(manifest),
        "descriptor": action["id"],
        "scopes": scope["scopes"],
        "resources": scope["resources"],
        "principals": scope["principals"],
        "facts": dict.fromkeys(action["facts"], "target_transaction"),
        "requirements": [
            {"rule": high_impact["id"], **entry}
            for entry in high_impact["requirements"]
        ],
        "contracts": {
            "bound_authority": "local_credential_epoch",
            "accounting": "none",
            "receipt": "same_transaction",
            "approval": "local_operation_single_use",
        },
        "evidence": [
            file_digest(HERE / name)
            for name in (
                "qualification-basis.json",
                "governance.json",
                "projections.json",
            )
        ],
    }
    return {
        "descriptor": action,
        "manifest": manifest,
        "qualification": qualification,
        "pin": registration_pin(manifest, qualification),
    }


def register(records, approved_pin):
    registry = Registry({approved_pin})
    registry.register_descriptor(records["descriptor"])
    registry.register_provider(ARTIFACT, records["manifest"], records["qualification"])
    return registry


def refusal(call):
    try:
        call()
    except ValidationError as error:
        return str(error)
    raise AssertionError("unsupported profile was accepted")


def probe_gaps(registry, records):
    source = read("governance")
    projections = read("projections")
    with_budget = deepcopy(source)
    with_budget["budgets"] = [
        {
            "id": "shared-trial-capacity",
            "unit": "unit",
            "scope": "trial",
            "limit": provider.SHARED_LIMIT,
            "accounting": "concurrent_occupancy",
            "ttl_seconds": 30,
            "release": "verified_target_recovery",
            "ceilings": {"scheduler-a": 4, "scheduler-b": 4},
        }
    ]
    with_budget["mandates"][1]["requirements"].append(
        {
            "id": "shared-hold",
            "kind": "reservation",
            "payload": {
                "budget": "shared-trial-capacity",
                "unit": "unit",
                "scope": "action_resource",
                "quantity": {"op": "literal", "type": "integer", "value": 4},
            },
        }
    )
    with_freshness = deepcopy(source)
    freshness = {
        "id": "current-pool",
        "kind": "fresh_evidence",
        "payload": {
            "fact": "within_pool_limit",
            "subject": "action_resource",
            "max_age_seconds": 30,
            "source_profile": "trial_observer",
        },
    }
    with_freshness["mandates"][1]["requirements"].append(freshness)
    combined = deepcopy(with_budget)
    combined["mandates"][1]["requirements"].append(freshness)

    new_accounting = deepcopy(records)
    new_accounting["qualification"]["contracts"]["accounting"] = "concurrent_occupancy"
    unqualified_witness = deepcopy(records)
    unqualified_witness["qualification"]["requirements"].append(
        {
            "rule": "high-impact-allocation",
            **freshness,
        }
    )

    def probe_install(candidate):
        pin = registration_pin(candidate["manifest"], candidate["qualification"])
        return refusal(lambda: register(candidate, pin))

    return {
        "unapproved_registration": refusal(lambda: register(records, "unapproved")),
        "normative_capacity": refusal(
            lambda: registry.compile(PROVIDER, "trial", with_budget, projections)
        ),
        "normative_freshness": refusal(
            lambda: registry.compile(PROVIDER, "trial", with_freshness, projections)
        ),
        "normative_combination": refusal(
            lambda: registry.compile(PROVIDER, "trial", combined, projections)
        ),
        "unqualified_accounting_contract": probe_install(new_accounting),
        "unqualified_witness_registration": probe_install(unqualified_witness),
    }
