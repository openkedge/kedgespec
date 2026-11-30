"""Compile and inspect the protected reservation example with illustrative public pins."""

import json
from datetime import UTC, datetime
from pathlib import Path

from kedgespec.adapters.cedar import CedarAdapter
from kedgespec.adapters.kedgeflow import wire_digest
from kedgespec.adapters.kedgeflow.reservation import (
    REGISTRATION,
    RESULT_SCHEMA,
    scoped_action,
)
from kedgespec.case import Case, Observation, Proposal, Snapshot
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.evaluation import evaluate
from kedgespec.execution.portable_operations import operation
from kedgespec.execution.profiles import POSTGRES_PROFILE
from kedgespec.serialization import read_document

ROOT = Path(__file__).resolve().parent


def fixture_config() -> dict:
    return {
        "version": "0.5",
        "id": "disposable-sql",
        "provider": "kedgeflow",
        "action": {"id": "postgres.reservation.set.v1", "version": "1.0"},
        "tenant": "sandbox",
        "principal": "reservation-agent",
        "subject": {"iss": "https://issuer.example.test", "sub": "reservation-owner"},
        "workload": "spiffe://example.test/agent",
        "scope": "isolated-reservation",
        "required_scope": "capacity.reserve",
        "resource": {
            "id": "disposable-reservation",
            "incarnation": "disposable-incarnation-1",
        },
        "audience": "https://gateway.example.test/mcp",
        "conflict_domain": "disposable-bookings",
        "registered_expected_version": 241,
        "parameter_schema_digest": wire_digest(
            "parameter-schema", POSTGRES_PROFILE.descriptor()["parameter_schema"]
        ),
        "descriptor_digest": "1" * 64,
        "policy_id": "reservation-policy",
        "policy_epoch": 7,
        "ownership_epoch": 5,
        "revocation": "before_protected_dispatch",
        "max_certificate_lifetime_ms": 5000,
        "evidence": {
            "source_profile": "external-capacity-v1",
            "obligation_id": "capacity",
            "provider_id": "local-capacity-observer",
            "provider_version": "1.0",
            "signer": {"key_id": "demo-observer", "public_key_hex": "2" * 64},
            "question": {
                "id": "capacity-question",
                "schema": "urn:demo:capacity-question",
                "digest": "3" * 64,
            },
            "result_schema_ref": {
                "id": "capacity-result",
                "schema": "urn:demo:capacity-result",
                "digest": wire_digest("result-schema", RESULT_SCHEMA),
            },
        },
    }


def assess_candidates(compiled, candidates: list[dict], observed_at: datetime) -> list:
    config = compiled.manifest["execution"]["configuration"]
    action = scoped_action(config)
    proposals = []
    for candidate, lower in zip(candidates, (True, False), strict=True):
        snapshot = Snapshot(
            candidate["id"],
            observed_at,
            tuple(
                Observation(
                    f"{name}-at-snapshot",
                    name,
                    value,
                    observed_at,
                    resource=action["resource"],
                    source="illustrative-agent-snapshot",
                )
                for name, value in (
                    ("capacity_available", True),
                    ("lower_resource_consumption", lower),
                )
            ),
        )
        proposals.append(Proposal(action, snapshot))
    judgments = list(evaluate(compiled.spec, Case(*proposals, version="0.2")))
    if compiled.projection is not None and compiled.cedar is not None:
        adapter = CedarAdapter(
            compiled.spec,
            compiled.cedar,
            compiled.projection,
            ready=compiled.external_compatible,
            decision_only=True,
        )
        judgments.extend(adapter.authorize(proposal) for proposal in proposals)
    return judgments


def main() -> None:
    config = fixture_config()
    result = compile_governance(
        read_document(ROOT / "governance.yaml"),
        read_document(ROOT / "providers.yaml"),
        execution=config,
        unit="disposable-reservation",
    )
    assert result.external_compatible, result.manifest["unsupported"]
    native = json.loads(result.artifacts[REGISTRATION])
    proposals = [
        operation(
            result,
            id=f"candidate-{name}",
            expected_version=241,
            parameters={
                "resource_id": config["resource"]["id"],
                "expected_version": 241,
                "reservation": name,
            },
        )
        for name in ("booking:small", "booking:large")
    ]
    judgments = assess_candidates(result, proposals, datetime.now(UTC))
    print(
        json.dumps(
            {
                "status": result.manifest["deployment_status"],
                "qualification": result.manifest["execution"]["qualification"],
                "action_descriptor": result.manifest["execution"]["action_descriptor"],
                "capability_and_preference_guidance": result.artifacts[
                    "harness.guidance.txt"
                ].decode(),
                "native_policy": native["policy"],
                "candidates": proposals,
                "snapshot_judgments": [
                    {
                        "type": row.type,
                        "plane": row.plane,
                        "verdict": row.verdict,
                        "rules": row.rule_references,
                    }
                    for row in judgments
                ],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
