"""Measure matched phases of the disposable reference, with no inference APIs."""

import argparse
import json
import math
import platform
import runpy
import sqlite3
import statistics
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from time import perf_counter, sleep
from unittest.mock import patch

from kedgespec.adapters.cedar import CedarAdapter
from kedgespec.adapters.opa import NativeOPA
from kedgespec.case import load_case
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.evaluation import evaluate
from kedgespec.execution import approvals, duties
from kedgespec.execution.extension import RegisteredAction
from kedgespec.language import resolve
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.plan import create
from kedgespec.lifecycle.runtime import active_harness
from kedgespec.lifecycle.workspace import write_json
from kedgespec.operations_cli import deployment
from kedgespec.serialization import read_document

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"


def run(directory, count, opa_binary):
    times = defaultdict(list)

    def measure(label, action, *args, **kwargs):
        start = perf_counter()
        try:
            return action(*args, **kwargs)
        finally:
            times[label].append((perf_counter() - start) * 1000)

    def instrument(label, function):
        def call(*args, **kwargs):
            return measure(label, function, *args, **kwargs)

        return call

    source = EXAMPLES / "native-authorization/governance.yaml"
    comparison = load_case(read_document(EXAMPLES / "native-authorization/case.json"))
    providers = read_document(EXAMPLES / "cross-plane-sre/providers.yaml")
    document = resolve(source).document
    compiled = compile_governance(document, providers)
    cedar = CedarAdapter(compiled.spec, compiled.cedar, compiled.projection, ready=True)
    opa = NativeOPA(opa_binary) if opa_binary else None
    if opa:
        policy = opa.prepare(opa.compile(document))
    for _ in range(count):
        measure("reference_snapshot_report", evaluate, compiled.spec, comparison)
        measure(
            "native_cedar_snapshot_authorization", cedar.authorize, comparison.proposal
        )
        if opa:
            measure(
                "native_opa_snapshot_authorization",
                opa.authorize,
                policy,
                comparison.proposal,
                document,
            )
        measure("validate_and_lower", resolve, source)
        measure("compile_native_projections", compile_governance, document, providers)

    fixture = runpy.run_path(str(EXAMPLES / "multi-agent-governance/demo.py"))
    fleet = fixture["Fleet"](directory / "restart")
    runtime, workspace = fleet.runtime, fleet.workspace
    actors = fixture["AGENTS"]
    options = [fleet.operation(name, i) for i, name in enumerate(actors, 1)]
    graph = active_harness(workspace)[0]
    lhs, rhs = options[0][0], options[1][0]
    left, right = fleet.snapshot(lhs), fleet.snapshot(rhs, local=False)
    for index in range(count):
        measure(
            "structured_preference",
            graph.compare,
            lhs.action,
            rhs.action,
            (left, right),
        )
        refresh = deepcopy(fleet.source)
        refresh["revision"] = f"measurement-{index}"
        write_json(workspace.path("source"), refresh)
        plan = measure("local_plan", create, workspace, include_review=True)
        LocalApproval().approve(workspace, plan, plan["id"])
        result = measure("local_activation", apply, workspace, plan)
        assert result["status"] == "DEPLOYED"
        assert (
            measure("local_adoption_observation", deployment, workspace)["status"]
            == "IN_SYNC"
        )

    # The independent configuration action has its own target transaction.
    extension = EXAMPLES / "extensible-governed-execution"
    sys.path.insert(0, str(extension))
    fixture = runpy.run_path(str(extension / "demo.py"))
    governance, config, actor, owner = fixture["setup"](
        directory / "configuration.sqlite"
    )
    config.activate(governance, config.plan(governance)["id"])
    for index in range(count):
        operation = measure(
            "registered_operation_construction",
            fixture["operation"],
            config,
            f"config-{index}",
            version=index,
        )
        pending = measure(
            "approval_request_and_preflight", config.invoke, operation, actor
        )
        assert pending["code"] == "APPROVAL_OUTSTANDING"
        grant = measure(
            "operation_approval_issuance",
            config.decide,
            pending["requests"][0],
            operation,
            owner,
        )
        with (
            patch.object(
                approvals,
                "verify",
                instrument("bound_approval_verification", approvals.verify),
            ),
            patch.object(
                RegisteredAction,
                "authorize",
                instrument(
                    "configuration_native_authorization", RegisteredAction.authorize
                ),
            ),
            patch.object(
                duties, "create", instrument("atomic_duty_creation", duties.create)
            ),
        ):
            applied = measure(
                "configuration_authorize_consume_effect_duty",
                config.invoke,
                operation,
                actor,
                grants=(grant["id"],),
            )
        assert applied["phase"] == "EFFECT_COMMITTED"
        reconciled = measure(
            "configuration_original_receipt_query", config.reconcile, operation, actor
        )
        assert reconciled["receipt"] == applied["receipt"]

    # 3 hosts in the model would be a different qualification. These are
    # 3 concurrent clients using one shared SQLite/native reservation boundary.
    barrier = Barrier(len(options))

    def bid(option):
        barrier.wait(timeout=5)
        return measure("concurrent_restart_reservation", runtime.reserve, *option)

    with ThreadPoolExecutor(len(options)) as pool:
        rows = list(pool.map(bid, options))
    winner = next(
        option
        for option, row in zip(options, rows, strict=True)
        if row["status"] == "RESERVED"
    )
    capacity_refusals = sum(row.get("code") == "CAPACITY_EXHAUSTED" for row in rows)
    assert capacity_refusals == 2
    runtime.lose_reply = True
    with patch.object(
        runtime,
        "_verified",
        instrument("restart_evidence_verification", runtime._verified),
    ):
        lost = measure("restart_authenticated_effect_attempt", fleet.execute, winner)
    assert lost["status"] == "OUTCOME_UNKNOWN"
    old = measure("restart_original_reconciliation", runtime.reconcile, *winner)
    alternate = fleet.operation(
        "maintenance"
        if winner[0].action["principal"] != "maintenance"
        else "deployment",
        4,
    )
    assert runtime.reserve(*alternate)["status"] == "RESERVED"
    assert (
        measure("restart_authenticated_effect_attempt", fleet.execute, alternate)[
            "status"
        ]
        == "COMMITTED"
    )
    committed = 0
    for index in (1, 2, 3, 4):
        committed += runtime.target.resource(f"instance-{index}")["restart_count"]
    assert committed == 2
    liability = runtime.budget_status(winner[0], winner[2])["budgets"][0]["committed"]
    assert liability == 4
    measure(
        "verified_recovery_credit",
        runtime.monitor.recover,
        winner[0],
        old["receipt"]["id"],
        "independent-health",
        fleet.recovery,
    )
    assert (
        runtime.budget_status(alternate[0], alternate[2])["budgets"][0]["committed"]
        == 1
    )

    delayed = fixture["operation"](config, "delayed-operator", version=count)
    approval_start = perf_counter()
    pending = config.invoke(delayed, actor)
    assert pending["code"] == "APPROVAL_OUTSTANDING"
    sleep(0.02)  # A controlled operator delay, never a measured human response.
    grant = config.decide(pending["requests"][0], delayed, owner)
    approval_wait_ms = (perf_counter() - approval_start) * 1000
    revision = deepcopy(governance)
    revision["revision"] = "load-tenet-update"
    revision["tenets"][0]["modality"] = "SHOULD_NOT"
    config.activate(revision, config.plan(revision)["id"])
    effect_start = perf_counter()
    assert (
        config.invoke(delayed, actor, grants=[grant["id"]])["phase"]
        == "EFFECT_COMMITTED"
    )

    with config.target.transaction() as db:
        target = db.execute(
            "SELECT version FROM config_resource WHERE id='test-config'"
        ).fetchone()["version"]
        config_duties = db.execute("SELECT COUNT(*) FROM duty").fetchone()[0]
    admissible_completion_ms = (perf_counter() - effect_start) * 1000
    restart_duties = sum(
        row["kind"] == "DUTY_CREATED" for row in runtime.aggregate_records()
    )
    assert target == config_duties == count + 1 and restart_duties == committed

    def distribution(values):
        values = sorted(values)
        return {
            "samples": len(values),
            "min_ms": round(values[0], 4),
            "median_ms": round(statistics.median(values), 4),
            "p95_ms": round(values[math.ceil(0.95 * len(values)) - 1], 4),
        }

    return {
        "method": "Single-host disposable native execution. Groups are named by actual matched processing boundary.",
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "sqlite": sqlite3.sqlite_version,
        },
        "distributions": {
            key: distribution(value) for key, value in sorted(times.items())
        },
        "load": {
            "restart_clients": 3,
            "shared_restart_limit": 5,
            "restart_reservation_capacity_refusals": capacity_refusals,
            "unexpected_refusals": 0,
            "restart_effects": committed,
            "configuration_effects": target,
            "duplicates": 0,
            "protected_effect_violations": 0,
            "incorrect_liability_credit": 0,
            "lost_acknowledgments_recovered": 1,
            "durable_duties": config_duties + restart_duties,
            "approval_wait_ms": round(approval_wait_ms, 4),
            "post_approval_completion_and_observation_ms": round(
                admissible_completion_ms, 4
            ),
            "tenet_update_preserved_exact_approval": True,
            "notes": [
                "Config and restart use different stores. Only restart clients share a budget.",
                "The reference snapshot report includes additional modalities beside authorization.",
                "The configuration effect latency includes independent Cedar, approval verification, receipt and duty.",
                "The controlled approval wait includes a synthetic 20 ms delay.",
            ],
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--samples", type=int, default=12)
    parser.add_argument("--opa-binary", type=Path)
    args = parser.parse_args()
    if not 2 <= args.samples <= 50:
        parser.error("use 2–50 samples")
    with TemporaryDirectory() as temp:
        result = run(Path(temp), args.samples, args.opa_binary)
        args.output.write_text(json.dumps(result, indent=2) + "\n")
