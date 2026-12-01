"""Measure matched SQLite coordination and separate native end-to-end operations."""

from __future__ import annotations

import argparse
import json
import platform
import sqlite3
import statistics
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import timedelta
from importlib.metadata import version
from pathlib import Path
from secrets import token_bytes

from pin_loader import PINNED_COMMIT
from run_e3_aggregate import SimClock, build_governance

from kedgespec.execution import aggregate as ks_aggregate
from kedgespec.execution.admission import LocalRestart
from kedgespec.execution.evidence import HmacEvidenceVerifier, TrustedIssuer, attest
from kedgespec.execution.operations import restart
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.plan import create as create_plan
from kedgespec.lifecycle.workspace import initialize, write_json

OPERATORS = ("alice", "bob")
CAPACITY = 3
QUANTITIES = (3, 2)
ROUNDS = 12


def milliseconds(start):
    return (time.perf_counter() - start) * 1000


def distribution(values):
    ordered = sorted(values)
    return {"samples": len(values), "median_ms": statistics.median(values),
            "p95_ms": ordered[min(len(ordered) - 1, int(len(ordered) * .95))]}


def contended(worker):
    barrier = threading.Barrier(len(QUANTITIES))

    def start(index):
        barrier.wait(timeout=10)
        return worker(index)

    with ThreadPoolExecutor(max_workers=len(QUANTITIES)) as pool:
        rows = list(pool.map(start, range(len(QUANTITIES))))
    if sum(row["admitted"] for row in rows) != 1:
        raise AssertionError("One transaction must win a shared 3-unit budget")
    return rows


def benchmark(root: Path, rounds: int) -> dict:
    workspace = initialize(root / "native", execution=True)
    write_json(workspace.path("source"), build_governance(CAPACITY, list(OPERATORS), rounds * 6))
    plan = create_plan(workspace)
    LocalApproval().approve(workspace, plan, plan["id"])
    if apply(workspace, plan)["status"] != "DEPLOYED":
        raise RuntimeError("Native benchmark fixture deployment failed")
    clock = SimClock()
    issuer = TrustedIssuer("trusted_monitoring", token_bytes(32))
    runtime = LocalRestart(workspace, HmacEvidenceVerifier({"health": issuer}), clock=clock)
    credentials = [token_bytes(32) for _ in OPERATORS]
    recovery_key = token_bytes(32)
    runtime.monitor.enroll("independent-health", recovery_key)
    contract = runtime.current_contract()
    active = runtime._active()
    for actor, key in zip(OPERATORS, credentials, strict=True):
        runtime.target.enroll(actor, f"spiffe://coordination/{actor}", key)

    def operation(rd, idx, domain):
        resource = f"instance-{rd * 6 + (0 if domain == 'coord' else 3) + idx + 1}"
        runtime.target.create(resource, "fleet-1")
        actor = OPERATORS[idx]
        return restart(contract, id=f"{domain}-{rd}-{idx}", principal=actor,
                       workload=f"spiffe://coordination/{actor}", resource=resource,
                       incarnation="fleet-1", state_version=0, scope="fleet")

    db_path = root / "independent.sqlite"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("PRAGMA journal_mode=DELETE")
        db.execute("CREATE TABLE holds (operation TEXT PRIMARY KEY, principal TEXT, quantity INTEGER NOT NULL)")
        db.execute("CREATE TABLE journal (operation TEXT PRIMARY KEY, admitted INTEGER, quantity INTEGER)")

    native_samples, independent_samples, end_to_end = [], [], []
    for rd in range(rounds):
        operations = [operation(rd, idx, "coord") for idx in range(2)]
        for op, key in zip(operations, credentials, strict=True):
            runtime.prepare(op, key)
        with runtime.target.transaction() as db:
            bound = [db.execute("SELECT * FROM operation WHERE id=?", (op.id,)).fetchone() for op in operations]
        epoch = active.epoch
        spec = active.compiled.spec

        def native(idx):
            start = time.perf_counter()
            with runtime.target.transaction() as db:
                entered = milliseconds(start)
                response = ks_aggregate.reserve(
                    db, spec, operations[idx], bound[idx], policy_epoch=epoch, authority_epoch=1,
                    amounts={"disruption": QUANTITIES[idx]}, now=clock.now(),
                )
            return {"admitted": response["status"] == "RESERVED", "transaction_ms": milliseconds(start),
                    "open_and_begin_ms": entered}

        def independent(idx):
            start = time.perf_counter()
            op = operations[idx]
            qty = QUANTITIES[idx]
            with closing(sqlite3.connect(db_path, timeout=30, isolation_level=None)) as db:
                db.execute("PRAGMA synchronous=FULL")
                db.execute("BEGIN IMMEDIATE")
                entered = milliseconds(start)
                occupancy = db.execute("SELECT COALESCE(SUM(quantity),0) FROM holds").fetchone()[0]
                admitted = occupancy + qty <= CAPACITY
                if admitted:
                    db.execute("INSERT INTO holds VALUES (?,?,?)", (op.id, OPERATORS[idx], qty))
                db.execute("INSERT INTO journal VALUES (?,?,?)", (op.id, admitted, qty))
                db.commit()
            return {"admitted": admitted, "transaction_ms": milliseconds(start), "open_and_begin_ms": entered}

        native_samples.extend(contended(native))
        independent_samples.extend(contended(independent))
        # Reset isolated coordination benchmark occupancy between paired bursts.
        with runtime.target.transaction() as db:
            db.execute("DELETE FROM capacity_hold")
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("DELETE FROM holds")

        first, second = [operation(rd, idx, "governed") for idx in range(2)]

        def govern(idx):
            op = (first, second)[idx]
            key = credentials[idx]
            start = time.perf_counter()
            binding = runtime.prepare(op, key)["binding"]
            hold = runtime.reserve(op, binding, key)
            admitted = hold["status"] == "RESERVED"
            if admitted:
                now = clock.now()
                proof = attest(op, "health", issuer, value=True,
                               observed_at=now, expires_at=now + timedelta(minutes=1))
                effect = runtime.execute(op, binding, key, (proof,))
                if effect["status"] != "COMMITTED" or not effect["receipt"]:
                    raise AssertionError("Expected a protected effect receipt")
            return {"admitted": admitted, "operation_ms": milliseconds(start),
                    "receipt": effect["receipt"]["id"] if admitted else None, "index": idx}

        rows = contended(govern)
        end_to_end.extend(rows)
        effect = next(row for row in rows if row["admitted"])
        runtime.monitor.recover((first, second)[effect["index"]], effect["receipt"],
                                "independent-health", recovery_key)
    return {
        "profile": "historical M7 local SQLite, rollback journal and FULL synchronous",
        "implementation_commit": PINNED_COMMIT,
        "environment": {"python": platform.python_version(), "platform": platform.platform(),
                        "sqlite": sqlite3.sqlite_version, "cedarpy": version("cedarpy")},
        "workload": {"rounds": rounds, "clients_per_round": 2, "budget": CAPACITY, "quantities": QUANTITIES},
        "coordination_only": {
            label: {"transaction": distribution([r["transaction_ms"] for r in values]),
                    "open_and_begin": distribution([r["open_and_begin_ms"] for r in values]),
                    "raw": values}
            for label, values in (("native", native_samples), ("independent", independent_samples))
        },
        "native_end_to_end": {"committed": distribution([r["operation_ms"] for r in end_to_end if r["admitted"]]),
                              "refused": distribution([r["operation_ms"] for r in end_to_end if not r["admitted"]]),
                              "raw": end_to_end},
        "limitations": [
            "Both coordination measurements start before connection and end after durable transaction",
            "Native coordination journals exact bound terms and principal ceilings; the baseline journals paired workload decisions",
            "End-to-end measures prepare, reserve, evidence, effect and receipt; setup and later recovery are outside the timed window",
            "The independent accounting baseline supplies no end-to-end governance comparison",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="matched-coordination-") as tmp:
        result = benchmark(Path(tmp), ROUNDS)
    with options.output.open("x") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")


if __name__ == "__main__":
    main()
