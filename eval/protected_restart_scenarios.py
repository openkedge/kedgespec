"""Bounded cross-process restart checks for the pinned SQLite target."""

from __future__ import annotations

import json
import os
import runpy
import subprocess
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

from pin_loader import ensure_pinned_kedgespec

ROOT = ensure_pinned_kedgespec()

from kedgespec.execution.admission import LocalRestart
from kedgespec.execution.evidence import HmacEvidenceVerifier, TrustedIssuer, attest
from kedgespec.execution.operations import load_operation
from kedgespec.lifecycle.workspace import Workspace


def child() -> None:
    request = json.load(sys.stdin)
    operation = load_operation(request["operation"])
    credential = bytes.fromhex(request["credential"])
    issuer = TrustedIssuer("trusted_monitoring", bytes.fromhex(request["issuer"]))
    clock = runpy.run_path(str(ROOT / "examples/multi-agent-governance/demo.py"))["Clock"]()

    class Restart(LocalRestart):
        def _acknowledge(self):
            os._exit(73)

    runtime = Restart(Workspace.load(Path(request["workspace"])), HmacEvidenceVerifier({"health": issuer}), clock=clock)
    if request["stage"] == "reserve":
        if runtime.reserve(operation, request["binding"], credential)["status"] != "RESERVED":
            raise RuntimeError("Child reservation failed")
        os._exit(72)
    if request["stage"] == "recover-before-release":
        receipt = runtime.reconcile(operation, request["binding"], credential).get("receipt")
        if not receipt:
            raise RuntimeError("Recovery child could not observe the committed effect")
        os._exit(74)
    stamp = clock.now()
    evidence = attest(operation, "health", issuer, value=True, observed_at=stamp,
                      expires_at=stamp + timedelta(minutes=1))
    runtime.execute(operation, request["binding"], credential, (evidence,))
    raise RuntimeError("Child returned from the durable commit instead of exiting before acknowledgment")


def run() -> dict:
    fixture = runpy.run_path(str(ROOT / "examples/multi-agent-governance/demo.py"))
    with tempfile.TemporaryDirectory(prefix="e3-restarts-") as tmp:
        fleet = fixture["Fleet"](Path(tmp) / "workspace")
        op, binding, key = fleet.operation("incident", 1)
        # A separate issuer under the same test role is registered in both processes.
        fixture_key = fleet.issuer.key
        request = {"workspace": str(Path(tmp) / "workspace"), "operation": op.document, "binding": binding,
                   "credential": key.hex(), "issuer": fixture_key.hex()}
        exits = []
        for stage, code in (("reserve", 72), ("commit", 73), ("recover-before-release", 74)):
            proc = subprocess.run([sys.executable, __file__], input=json.dumps({**request, "stage": stage}),
                                  text=True, capture_output=True, timeout=30, check=False)
            if proc.returncode != code:
                raise RuntimeError(f"Child {stage} exited {proc.returncode}: {proc.stderr}")
            exits.append({"stage": stage, "exit_code": proc.returncode})
            observed = fleet.runtime.budget_status(op, key)["budgets"][0]
            field = "reserved" if stage == "reserve" else "committed"
            if observed[field] != 3:
                raise AssertionError(f"Restart after {stage} lost its liability")
            exits[-1]["observed"] = {field: observed[field]}

        fleet.clock.value += timedelta(seconds=46)
        fleet.runtime.monitor.tick()
        result = fleet.runtime.reconcile(op, binding, key)
        receipt = result["receipt"]
        same = fleet.runtime.reconcile(op, binding, key)
        replay = fleet.execute((op, binding, key))
        if not receipt or receipt != same["receipt"] or receipt != replay["receipt"]:
            raise AssertionError("Persisted receipt did not survive reconciliation and replay")
        physical = fleet.runtime.target.resource(op.action["resource"])
        if physical["restart_count"] != 1:
            raise AssertionError("Duplicate effect after process restart")
        recovery = fleet.runtime.monitor.recover(op, receipt["id"], "independent-health", fleet.recovery)
        after = fleet.runtime.budget_status(op, key)["budgets"][0]
        if after["committed"] or after["reserved"]:
            raise AssertionError("Verified recovery did not release occupancy")
        return {"subprocess_exits": exits, "restart_count": physical["restart_count"],
                "reconciliations": [result["status"], same["status"]], "replay": replay["status"],
                "expiry_after_lost_ack": "committed liability preserved",
                "recovery": [d["kind"] for d in recovery["duties"]], "remaining_occupancy": 0}


if __name__ == "__main__":
    child()
