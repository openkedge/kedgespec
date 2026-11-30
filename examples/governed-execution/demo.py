"""Run native Cedar and an actual protected SQLite restart from one declaration."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from secrets import token_bytes
from tempfile import TemporaryDirectory

from kedgespec.case import Observation, Proposal, Snapshot
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.execution.admission import LocalRestart
from kedgespec.execution.evidence import HmacEvidenceVerifier, TrustedIssuer, attest
from kedgespec.execution.operations import load_operation, restart
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.plan import create
from kedgespec.lifecycle.runtime import active_harness, authorize
from kedgespec.lifecycle.workspace import initialize, write_json
from kedgespec.reasoning.execution import dependency, execution_record, revalidate
from kedgespec.serialization import digest, read_document

HERE = Path(__file__).resolve().parent
WORKLOAD = "spiffe://example.test/sre-agent"


class DemoClock:
    current = datetime(2026, 11, 29, 16, tzinfo=UTC)

    def now(self):
        return self.current

    def advance(self, seconds):
        self.current += timedelta(seconds=seconds)


def demo(output: Path) -> None:
    workspace = initialize(
        output / "workspace", environment="governed-execution", execution=True
    )
    source = read_document(HERE / "governance.yaml")
    approval = LocalApproval()

    def install(document):
        write_json(workspace.path("source"), document)
        plan = create(workspace)
        approval.approve(workspace, plan, plan["id"])
        result = apply(workspace, plan)
        assert result["status"] == "DEPLOYED", result
        return plan

    plan = install(source)
    clock = DemoClock()
    issuer = TrustedIssuer("trusted_monitoring", token_bytes(32))
    credential = token_bytes(32)
    runtime = LocalRestart(
        workspace, HmacEvidenceVerifier({"local-monitor": issuer}), clock=clock
    )
    runtime.target.enroll("sre-agent", WORKLOAD, credential)
    decisions = {}
    stage_records = {}

    def record_decisions(op):
        snapshot = Snapshot(
            f"snapshot-{op.id}",
            clock.now(),
            (Observation("health", "instance_unhealthy", True),),
        )
        harness, _ = active_harness(workspace)
        for judgment in harness.assess(op.action, snapshot):
            decisions[judgment.id] = judgment.to_dict()
        preference = harness.compare(
            op.action, {**op.action, "type": "escalate_incident"}, snapshot
        )
        decisions[preference.id] = preference.to_dict()
        native = authorize(workspace, Proposal(op.action, snapshot))
        judgment = native["judgments"][0]
        decisions[judgment["id"]] = judgment
        for item in native["records"]:
            stage_records[item["id"]] = item
        return preference, judgment

    def attempt(label, *, consider=False):
        instance = f"instance-{label.lower()}"
        runtime.target.create(instance, "incarnation-1")
        operation = restart(
            runtime.current_contract(),
            id=f"restart-{label.lower()}",
            principal="sre-agent",
            workload=WORKLOAD,
            resource=instance,
            incarnation="incarnation-1",
            state_version=0,
            scope="production",
        )
        references = ()
        if consider:
            preference, judgment = record_decisions(operation)
            assert judgment["verdict"] == "CEDAR_AUTHORIZED"
            references = (preference.id, judgment["id"])
        binding = runtime.prepare(
            operation, credential, proposal_dependencies=references
        )["binding"]
        return (
            operation,
            binding,
            (
                attest(
                    operation,
                    "local-monitor",
                    issuer,
                    value=True,
                    observed_at=clock.now(),
                    expires_at=clock.now() + timedelta(minutes=2),
                ),
            ),
        )

    op, binding, evidence = attempt("A", consider=True)
    committed = runtime.execute(op, binding, credential, evidence)
    assert committed["status"] == "COMMITTED"
    target = runtime.target.resource(op.action["resource"])
    assert target["version"] == target["restart_count"] == 1
    write_json(output / "receipt.json", committed["receipt"])
    write_json(output / "execution.contract.json", runtime.current_contract())
    print(
        f"A Success | {committed['status']} | target version {target['version']} | restarts {target['restart_count']}"
    )

    stale, stale_binding, stale_evidence = attempt("B", consider=True)
    clock.advance(31)
    rejected = runtime.execute(stale, stale_binding, credential, stale_evidence)
    assert rejected["code"] == "EVIDENCE_TOO_OLD"
    print(
        f"B Stale evidence | {rejected['code']} | restarts {runtime.target.resource(stale.action['resource'])['restart_count']}"
    )

    revoked, revoked_binding, revoked_evidence = attempt("C", consider=True)
    runtime.target.revoke_authority("sre-agent", WORKLOAD)
    rejected = runtime.execute(revoked, revoked_binding, credential, revoked_evidence)
    assert rejected["code"] == "AUTHORITY_REVOKED"
    runtime.target.enroll("sre-agent", WORKLOAD, credential)
    print(f"C Revocation | {rejected['code']} | restarts 0")

    changed, change_binding, change_evidence = attempt("D", consider=True)
    runtime.target.change(changed.action["resource"], unhealthy=True)
    rejected = runtime.execute(changed, change_binding, credential, change_evidence)
    assert rejected["code"] == "TARGET_VERSION_CHANGED"
    print(f"D Target state | {rejected['code']} | restarts 0")

    bound, exact, signed = attempt("E")
    new = restart(
        runtime.current_contract(),
        id=bound.id,
        principal="sre-agent",
        workload=WORKLOAD,
        resource=bound.action["resource"],
        incarnation="incarnation-1",
        state_version=0,
        scope="production",
        mode="force",
    )
    rejected = runtime.execute(load_operation(new.document), exact, credential, signed)
    assert rejected["code"] == "OPERATION_SUBSTITUTION"
    print(f"E Parameters | {rejected['code']} | restarts 0")

    replay_op, replay_binding, replay_evidence = attempt("F")
    with ThreadPoolExecutor(max_workers=3) as pool:
        outcomes = list(
            pool.map(
                lambda _: runtime.execute(
                    replay_op, replay_binding, credential, replay_evidence
                ),
                range(3),
            )
        )
    assert sorted(item["status"] for item in outcomes) == [
        "COMMITTED",
        "REPLAYED",
        "REPLAYED",
    ]
    assert len({item["receipt"]["id"] for item in outcomes}) == 1
    print("F Replay | COMMITTED + 2 REPLAYED | one receipt | restarts 1")

    pending, pending_binding, pending_evidence = attempt("G")
    before, _ = record_decisions(pending)
    old_contract = runtime.current_contract()
    tenet = execution_record(
        old_contract,
        pending,
        "DEPENDENCIES_REVALIDATED",
        clock.now(),
        assurance="REFERENCE_DERIVED",
        dependencies=(before.id,),
        typed=(dependency("tenet", "local-remediation", digest(source["tenets"][0])),),
        explanation={"scope": "preference_dependency", "judgment": before.id},
    )
    stage_records[tenet["id"]] = tenet
    discretionary = deepcopy(source)
    discretionary["revision"] = "governed-restart-preference"
    discretionary["tenets"][0]["modality"] = "SHOULD_NOT"
    updated = install(discretionary)
    current = runtime.current_contract()
    after, _ = record_decisions(pending)
    renewed = revalidate(
        tenet,
        current,
        pending,
        {("tenet", "local-remediation"): digest(discretionary["tenets"][0])},
        clock.now(),
    )
    stage_records[renewed["id"]] = renewed
    assert before.verdict != after.verdict
    assert (
        plan["manifest"]["execution"]["enforcement_digest"]
        == updated["manifest"]["execution"]["enforcement_digest"]
    )
    assert (
        runtime.execute(pending, pending_binding, credential, pending_evidence)[
            "status"
        ]
        == "COMMITTED"
    )
    print(
        f"G Tenets | {before.verdict} → {after.verdict} | pending operation committed"
    )

    unsupported = deepcopy(source)
    unsupported["mandates"][0]["requirements"].append(
        {
            "id": "reserve",
            "kind": "reservation",
            "payload": {
                "budget": "fleet",
                "unit": "instance",
                "quantity": {"op": "literal", "type": "integer", "value": 1},
                "scope": "action_resource",
            },
        }
    )
    providers = workspace.providers()
    profile = workspace.execution()
    assert profile is not None
    result = compile_governance(
        unsupported, providers, execution=profile, unit=workspace.config["unit"]
    )
    assert not result.ready
    write_json(output / "unsupported-manifest.json", result.manifest)
    print("H Unsupported reservation | ANALYSIS_ONLY")

    external = compile_governance(
        source,
        providers,
        execution={**profile, "provider": "kedgeflow"},
        unit=workspace.config["unit"],
    )
    assert not external.ready
    write_json(output / "kedgeflow-qualification.json", external.manifest)
    print(
        "I KedgeFlow restart | UNQUALIFIED | protected registration and external adoption missing"
    )
    write_json(
        output / "reasoning.json",
        {
            "judgments": list(decisions.values()),
            "records": [*stage_records.values(), *runtime.records()],
        },
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.out:
        demo(args.out)
    else:
        with TemporaryDirectory() as directory:
            demo(Path(directory))
