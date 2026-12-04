"""Plan and exercise a public-SDK registration in a disposable workspace."""

import json
import platform
import sqlite3
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from importlib import metadata
from pathlib import Path
from secrets import token_bytes
from threading import Barrier
from time import perf_counter

from kedgespec.sdk import Harness
from kedgespec.serialization import ValidationError

from . import provider, registration


def installed_origin(expected_version="0.9.0a2"):
    package = metadata.distribution("kedgespec")
    direct = json.loads(package.read_text("direct_url.json") or "{}")
    archive = direct.get("url", "").rsplit("/", 1)[-1]
    if package.version != expected_version or "archive_info" not in direct:
        raise RuntimeError(
            f"Install KedgeSpec {expected_version} from its wheel or source archive"
        )
    return {
        "package": package.version,
        "local_archive": archive,
        "python": platform.python_version(),
    }


def require_code(result, code):
    assert result.get("code") == code, (code, result)


def restore_request(compiled, document):
    actor = document["actor"]
    resource = document["resource"]
    original = compiled.operation(
        id=document["id"],
        principal=actor["principal"],
        workload=actor["workload"],
        resource=resource["id"],
        incarnation=resource["incarnation"],
        state_version=resource["state_version"],
        scope=document["scope"],
        parameters=document["parameters"],
    )
    if original.document != document:
        raise ValueError(
            "The original registration is required to reconstruct the request"
        )
    return original


def run(
    out, approved_pin, expected_version="0.9.0a2", *, composed=False, reviewed=None
):
    start = perf_counter()
    origin = installed_origin(expected_version)
    declaration = registration.read(
        "composition-governance" if composed else "governance"
    )
    records = registration.review(composed, declaration=declaration)
    registry = registration.register(records, approved_pin, reviewed)
    timing = {"first_registration_seconds": perf_counter() - start}
    out.mkdir()
    compiled = registry.compile(
        registration.PROVIDER,
        "trial",
        declaration,
        registration.read("projections"),
    )
    timing["first_compilation_seconds"] = perf_counter() - start
    projections = out / "projections"
    compiled.compilation.write(projections)
    harness = Harness.from_file(projections / "harness.bundle.json")

    actors = {
        name: (f"trial://{name}", token_bytes(32))
        for name in ("scheduler-a", "scheduler-b")
    }
    operator = token_bytes(32)
    target = provider.Target(out / "allocation.sqlite")
    target.initialize(actors)
    composition = compiled.composition
    if composed:
        target.activate(compiled)
    freshness = next(
        (
            row["payload"]
            for row in compiled.contract["requirements"]
            if row["kind"] == "fresh_evidence"
        ),
        None,
    )
    observed = provider.Witness(
        freshness["source_profile"] if freshness else "pool-observer",
        "live-pool-observation",
        token_bytes(32),
        max_age=freshness["max_age_seconds"] if freshness else provider.OBSERVATION_TTL,
    )
    recovered = provider.Witness(
        "job-completion-verifier", "verified-job-completion", token_bytes(32)
    )
    observer = provider.FixtureObserver(target, observed, recovered)
    application = provider.AllocationProvider(
        target, compiled, harness, operator, observed, recovered
    )

    def candidate(name, resource, units, message_id):
        state = observer.state(resource)
        workload, credential = actors[name]
        operation = compiled.operation(
            id=message_id,
            principal=name,
            workload=workload,
            resource=resource,
            incarnation=state["incarnation"],
            state_version=state["version"],
            scope="trial",
            parameters={
                "units": units,
                **(
                    {"authority_epoch": observer.authority_epoch(name)}
                    if composed
                    else {}
                ),
            },
        )
        return operation, credential, observer.observe(operation)

    preferred = candidate("scheduler-a", "priority", 4, "preferred-job")
    alternative = candidate("scheduler-a", "standard", 2, "alternative-job")
    cases = {
        "preferred": provider.proposal(preferred[0], preferred[2], composition),
        "alternative": provider.proposal(alternative[0], alternative[2], composition),
    }
    discovery = harness.capabilities(cases["preferred"])
    comparison = harness.compare_candidates(cases)
    assert "high-impact-allocation" in discovery["mandates"]
    assert comparison["pairs"][0]["right"] == "preferred"
    assert comparison["pairs"][0]["verdict"] == "RIGHT_PREFERRED"

    invalid = application.allocate(
        *candidate("scheduler-a", "standard", 5, "over-limit-job")
    )
    require_code(invalid, "NATIVE_CEDAR_DENIED")
    assert any(
        item.get("rule") == "pool-hard-limit"
        and item["code"] == "CEDAR_DETERMINING_POLICY"
        for item in invalid["decision"]["justification"]["diagnostics"]
    )
    blocked = application.allocate(*preferred)
    require_code(blocked, "APPROVAL_OUTSTANDING")
    revised = deepcopy(declaration)
    revised["revision"] = "changed-mandatory-binding"
    revised["hard_policies"][0]["id"] = "reviewed-pool-hard-limit"
    new_binding = registry.compile(
        registration.PROVIDER, "trial", revised, registration.read("projections")
    )
    new_binding.validate_operation(alternative[0])
    revised_harness = harness
    if composed:
        revised_projections = out / "revised-projections"
        new_binding.compilation.write(revised_projections)
        revised_harness = Harness.from_file(revised_projections / "harness.bundle.json")
    revised_provider = provider.AllocationProvider(
        target, new_binding, revised_harness, operator, observed, recovered
    )
    old_mandatory = revised_provider.allocate(*alternative)
    require_code(old_mandatory, "STALE_GOVERNANCE")
    assert observer.inspect()["allocations"] == []
    first = application.allocate(*alternative)
    timing["first_protected_effect_seconds"] = perf_counter() - start
    assert first["status"] == "COMMITTED"
    assert observer.state("standard")["used"] == 2

    rival = candidate("scheduler-b", "reserve", 4, "concurrent-job")
    contenders = [preferred, rival]
    requests = [application.request(*item) for item in contenders]
    assert all(request["state"] == "REQUESTED" for request in requests)
    grants = [application.grant(item[0], operator) for item in contenders]

    mismatched = application.allocate(*rival, grant=grants[0])
    require_code(mismatched, "APPROVAL_BINDING_MISMATCH")
    expired = observer.observe(preferred[0], at=provider.now() - observed.max_age)
    stale = application.allocate(preferred[0], preferred[1], expired, grant=grants[0])
    require_code(stale, "OBSERVATION_INVALID_OR_STALE")
    wrong_actor = application.allocate(
        rival[0], preferred[1], rival[2], grant=grants[1]
    )
    require_code(wrong_actor, "ACTOR_NOT_ENROLLED")

    before_fault = observer.inspect()
    with target.connect(write=True) as db:
        db.execute("""CREATE TRIGGER fixture_interrupt_commit BEFORE INSERT ON duty
                      BEGIN SELECT RAISE(ABORT, 'fixture interrupted duty insertion'); END""")
    try:
        application.allocate(*preferred, grant=grants[0])
    except sqlite3.IntegrityError as exc:
        assert str(exc) == "fixture interrupted duty insertion"
        rollback = {
            "fault": str(exc),
            "target_unchanged": observer.inspect() == before_fault,
        }
        assert rollback["target_unchanged"]
        assert application.reconcile(preferred[0], preferred[1])["status"] == (
            "OUTCOME_UNKNOWN" if composed else "NO_RECEIPT"
        )
    else:
        raise AssertionError("duty failure did not abort the allocation")
    finally:
        with target.connect(write=True) as db:
            db.execute("DROP TRIGGER fixture_interrupt_commit")

    start_contention = Barrier(len(contenders))

    def send(index):
        start_contention.wait(timeout=10)
        result = application.allocate(*contenders[index], grant=grants[index])
        # The caller sees uncertainty after the successful independent database transaction.
        if result["status"] == "COMMITTED":
            return {"status": "OUTCOME_UNKNOWN", "code": "FIXTURE_DROPPED_RESPONSE"}
        return result

    with ThreadPoolExecutor(max_workers=len(contenders)) as clients:
        results = list(clients.map(send, range(len(contenders))))
    winner_index = next(
        pos
        for pos, result in enumerate(results)
        if result["status"] == "OUTCOME_UNKNOWN"
    )
    require_code(results[1 - winner_index], "APP_CAPACITY_EXHAUSTED")
    before_recovery = observer.inspect()
    assert sum(row["used"] for row in before_recovery["pools"].values()) == 6
    assert sorted(before_recovery["approval"].values()) == ["CONSUMED", "GRANTED"]
    assert len(before_recovery["duties"]) == 2

    winner = contenders[winner_index]
    original_path = out / "original-operation.json"
    original_path.write_text(json.dumps(winner[0].document, indent=2) + "\n")
    original_record = json.loads(original_path.read_bytes())
    original = (
        compiled.restore_original(original_record)
        if composed
        else restore_request(compiled, original_record)
    )
    winner = original, winner[1], winner[2]
    reopened = provider.AllocationProvider(
        target, compiled, harness, operator, observed, recovered
    )
    history = reopened.reconcile(winner[0], winner[1])
    assert history["status"] == "HISTORICAL_RESULT"
    assert history["receipt"]["operation"] == winner[0].digest
    assert reopened.allocate(*winner)["receipt"] == history["receipt"]
    assert reopened.reconcile(
        contenders[1 - winner_index][0], contenders[1 - winner_index][1]
    ) == {
        "status": "OUTCOME_UNKNOWN" if composed else "NO_RECEIPT",
    }
    substituted = candidate(
        winner[0].action["principal"], winner[0].action["resource"], 1, winner[0].id
    )
    substitution = reopened.reconcile(substituted[0], substituted[1])
    require_code(substitution, "ORIGINAL_OPERATION_MISMATCH")
    receipt_id = history["receipt"]["id"]
    held = reopened.release(winner[0], winner[1], receipt_id, None)
    require_code(held, "RECOVERY_EVIDENCE_REQUIRED")
    assert observer.inspect() == before_recovery
    recovery = observer.finish_test_job(winner[0], receipt_id)
    wrong_recovery = deepcopy(recovery)
    wrong_recovery["terms"]["outcome"] = "other_job"
    require_code(
        reopened.release(winner[0], winner[1], receipt_id, wrong_recovery),
        "RECOVERY_EVIDENCE_REQUIRED",
    )
    other_recovery = observer.finish_test_job(alternative[0], first["receipt"]["id"])
    unrelated_completion = reopened.release(
        winner[0], winner[1], receipt_id, other_recovery
    )
    require_code(unrelated_completion, "RECOVERY_EVIDENCE_REQUIRED")
    release = reopened.release(winner[0], winner[1], receipt_id, recovery)
    assert release["status"] == "RELEASED"
    assert (
        reopened.release(winner[0], winner[1], receipt_id, recovery)["status"]
        == "ALREADY_RELEASED"
    )
    assert reopened.reconcile(winner[0], winner[1])["receipt"] == history["receipt"]
    after_recovery = observer.inspect()
    assert sum(row["used"] for row in after_recovery["pools"].values()) == 2
    assert (
        next(
            row for row in after_recovery["duties"] if row["receipt_id"] == receipt_id
        )["state"]
        == "SATISFIED"
    )
    assert len(after_recovery["allocations"]) == 2

    if composed:
        unqualified = deepcopy(declaration)
        unqualified["budgets"][0]["limit"] += 1
        gaps = {
            "unqualified_accounting": registration.refusal(
                lambda: registry.compile(
                    registration.PROVIDER,
                    "trial",
                    unqualified,
                    registration.read("projections"),
                )
            ),
            "missing_independent_review": registration.refusal(
                lambda: registration.register(records, approved_pin)
            ),
        }
    else:
        gaps = registration.probe_gaps(registry, records)
        assert "accounting model" in gaps["normative_combination"]
        assert "unqualified requirement" in gaps["normative_freshness"]
    return {
        "trial": "MAINTAINER_RUN_INDEPENDENT_CODEBASE",
        "environment": origin,
        "timings_from_run_start": timing,
        "registration": records,
        "registered_coverage": compiled.compatibility(),
        "discovery": discovery,
        "preference": comparison["pairs"],
        "native_denial": invalid,
        "preferred_without_approval": blocked,
        "stale_mandatory_binding": old_mandatory,
        "alternative": first,
        "late_observation": stale,
        "different_actor_credential": wrong_actor,
        "different_operation_grant": mismatched,
        "atomic_duty_failure": rollback,
        "competing_allocations": results,
        "before_recovery": before_recovery,
        "reconstructed_operation_digest": original.digest,
        "reconciled": history,
        "same_id_different_digest": substitution,
        "release_without_proof": held,
        "release_with_other_operations_proof": unrelated_completion,
        "release": release,
        "after_recovery": after_recovery,
        "unsupported": gaps,
        "normative_evaluator_changes": 0,
        "compiler_changes": 0,
        "built_in_action_changes": 0,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--expected-version", default="0.9.0a2")
    parser.add_argument("--composition", action="store_true")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "plan", help="Show the manifest, qualification and operator pin for review"
    )
    execute = commands.add_parser(
        "run", help="Run only the explicitly approved fixture"
    )
    execute.add_argument(
        "--out", type=Path, required=True, help="Fresh output directory"
    )
    execute.add_argument("--approved-pin", required=True)
    execute.add_argument("--reviewed-composition")
    args = parser.parse_args()
    try:
        if args.command == "plan":
            installed_origin(args.expected_version)
            report = registration.review(args.composition)
        else:
            report = run(
                args.out,
                args.approved_pin,
                args.expected_version,
                composed=args.composition,
                reviewed=args.reviewed_composition,
            )
            (args.out / "trial.json").write_text(json.dumps(report, indent=2) + "\n")
    except ValidationError as error:
        parser.exit(2, f"Registration or policy rejected: {error}\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
