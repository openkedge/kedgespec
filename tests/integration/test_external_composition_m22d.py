"""Registration, evidence correlation and review boundaries for M22D."""

import json
from copy import deepcopy
from pathlib import Path
from runpy import run_path

import pytest

from kedgespec.adapters.kedgeflow import m22, native
from kedgespec.compiler.pipeline import compile_governance, read_compilation
from kedgespec.execution.portable import COMPOSITION
from kedgespec.serialization import ValidationError, canonical_json

FIXTURE = run_path(
    str(Path(__file__).resolve().parents[2] / "qualification/m22d/run.py")
)


def compile_fixture(document, providers, execution):
    return compile_governance(
        document, providers, execution=execution, unit="m22d-test"
    )


def test_exact_joint_registration_and_deterministic_rebuild(tmp_path):
    compiled = compile_fixture(*FIXTURE["inputs"]("m22d-alpha"))
    assert compiled.external_compatible
    assert compiled.manifest["execution"]["qualification"] == "UNQUALIFIED"
    artifact = json.loads(compiled.artifacts[COMPOSITION])
    assert artifact["profile"] == "external-postgres-composition/0.2"
    assert {req["member"] for req in artifact["native_requirements"]} == {
        "approval",
        "observed_version",
        "occupancy",
    }
    assert artifact["enrollment"]["joint_evidence"] == m22.TIERS["occupancy"][1]
    compiled.write(tmp_path)
    assert read_compilation(tmp_path).artifacts == compiled.artifacts


def test_mandatory_requirement_or_joint_evidence_gap_fails_compilation():
    document, providers, execution = FIXTURE["inputs"]("m22d-alpha")
    changed = deepcopy(document)
    changed["mandates"][0]["requirements"][1]["payload"]["authority"] = (
        "different_issuer"
    )
    result = compile_fixture(changed, providers, execution)
    assert not result.external_compatible
    assert any(
        gap["rule"] == "delegate-reservation" and "approval" in gap["detail"]
        for gap in result.manifest["unsupported"]
    )
    assert "kedgeflow.registration.json" not in result.artifacts
    for fields in (
        {"artifact": "0" * 40},
        {"review": "sha256:" + "0" * 64},
        {"tier": "split-store"},
        {"tier": "terminal"},
    ):
        rejected = {
            **execution,
            "external_composition": {**execution["external_composition"], **fields},
        }
        result = compile_fixture(document, providers, rejected)
        assert not result.external_compatible
        assert any(
            gap["code"] == "UNSUPPORTED_JOINT_PROFILE"
            for gap in result.manifest["unsupported"]
        )


def test_declarative_local_lease_requires_unsupported_native_deadline():
    document, providers, execution = FIXTURE["inputs"]("m22d-alpha")
    configured = execution["external_composition"]["budget"]
    document["version"] = "0.6"
    document["obligations"] = []
    document["budgets"] = [
        {
            "id": configured["id"],
            "scope": configured["scope"],
            "unit": configured["unit"],
            "limit": configured["ceiling"],
            "accounting": "concurrent_occupancy",
            "release": "verified_target_recovery",
            "ttl_seconds": 30,
            "ceilings": {"reservation-agent": 1},
        }
    ]
    result = compile_fixture(document, providers, execution)
    assert not result.external_compatible
    assert any(
        gap["rule"] == "native-slots" and "lease deadline" in gap["detail"]
        for gap in result.manifest["unsupported"]
    )


def test_terminal_proof_requires_authenticated_reread_and_exact_original():
    q = {"attempt_id": "attempt-1", "tenant": "fixture", "expected_version": 3}
    ctx = {"target": "https://native.invalid/dispatch"}
    original = native.Original(
        canonical_json(
            {
                "original": q,
                "context": ctx,
                "enrollment": {"boundary": "acknowledged-postgres-resource"},
            }
        ).encode()
    )
    proof = {
        "profile": m22.TERMINAL,
        "original": q,
        "context": ctx,
        "issuer": ctx,
        "boundary": "acknowledged-postgres-resource",
        "disposition": "terminal_non_commit",
        "id": "a" * 64,
        "authority_publication": "b" * 64,
        "native_receipt": None,
    }

    class Target:
        retained = None

        def resolve(self, *_):
            return proof

        def inspect(self, *_):
            return self.retained

        def lookup(self, *_):
            return None

    target = Target()
    assert (
        native.outcome(original, target, target, resolver=target)["disposition"]
        == "UNKNOWN"
    )
    target.retained = {**proof, "original": {**q, "attempt_id": "other"}}
    with pytest.raises(ValidationError, match="misbound"):
        native.outcome(original, target, target)
    target.retained = proof
    assert (
        native.outcome(original, target, target)["disposition"] == "TERMINAL_NON_COMMIT"
    )
