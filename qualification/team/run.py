"""Disposable shared-journal acceptance. Requires the isolated cluster from run.sh."""

import json
import os
import runpy
import signal
import subprocess
import sys
import time
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from kedgespec.adapters.kedgeflow import wire_digest
from kedgespec.lifecycle.bindings import GatewayGroup
from kedgespec.lifecycle.external import PROFILE
from kedgespec.lifecycle.journal import SQLiteJournal
from kedgespec.lifecycle.postgres import PostgresJournal, connect
from kedgespec.lifecycle.team import TeamApproval, now_ms, sign
from kedgespec.lifecycle.team_cli import cutover, migration
from kedgespec.lifecycle.workspace import Workspace, write_json
from kedgespec.serialization import ValidationError, read_document

ROOT = Path(__file__).resolve().parents[1]
fixture = runpy.run_path(str(ROOT / "m22d/gateway.py"))["fixture"]
inputs = runpy.run_path(str(ROOT / "m22d/run.py"))["inputs"]
directory = Path(os.environ["KS_TEAM_TEMP"])
journal = PostgresJournal("dbname=deployment", "dbname=checkpoint")
restore = PostgresJournal("dbname=restored", "dbname=checkpoint")
old = PostgresJournal("dbname=older", "dbname=checkpoint")
trust = directory / "trust.json"


def send(q):
    base = {"profile": PROFILE, "request_id": q["request_id"]}
    if q["operation"] == "query":
        return {
            **base,
            "operation": "snapshot",
            **read_document(directory / "remote.json"),
        }
    value = json.loads(q["record"])
    if value["kind"] == "install":
        with (directory / "count").open("a") as stream:
            stream.write("install\n")
        write_json(directory / "remote.json", read_document(directory / "updated.json"))
        os.kill(os.getpid(), signal.SIGKILL)
    return {
        **base,
        "operation": "applied",
        "kind": value["kind"],
        "record": q["record"],
        "digest": wire_digest("enforcement-record", value),
    }


def group(db=journal, proofs=None):
    work = Workspace.load(directory)
    return GatewayGroup(
        work,
        db,
        send,
        lambda *_: read_document(directory / "target.json"),
        signed=read_document(directory / "signed.json"),
        approval=TeamApproval(trust, proofs or [])
        if work.config["approval"] == "ed25519_team"
        else lambda w, p: {"plan": p["id"]},
    )


def runner():
    plan = read_document(directory / "plan.json")
    g = group(proofs=read_document(directory / "proofs.json")["proofs"])
    assert g.propose() == plan
    (directory / f"ready-{os.getpid()}").touch()
    while not (directory / "start").exists():
        time.sleep(0.01)
    try:
        g.activate(plan)
    except ValidationError as exc:
        assert "STALE_PLAN" in str(exc)
        return
    raise AssertionError("runner unexpectedly returned")


def refused(action):
    try:
        action()
    except ValidationError:
        return
    raise AssertionError("expected refusal")


def main():
    roles = ("author", "reviewer", "deployer", "recovery")
    keys = {role: Ed25519PrivateKey.generate() for role in roles}
    config = {
        "keys": {
            role: {
                "role": role,
                "public": key.public_key().public_bytes_raw().hex(),
                "environments": ["test"],
            }
            for role, key in keys.items()
        },
        "revoked": [],
    }
    write_json(trust, config)

    def evidence(subject, selected, env="test", start=None):
        start = start or now_ms() - 1
        return [
            sign(
                keys[role].private_bytes_raw(),
                role,
                role,
                env,
                subject,
                issued=start,
                expires=start + 55000,
            )
            for role in selected
        ]

    def setup(revision):
        work, _, remote, writer = fixture(directory, inputs, revision, now_ms())
        write_json(
            directory / "target.json",
            {"status": "installed", "target_time_ms": 1, "request": writer},
        )
        if revision > 1:
            write_json(
                directory / "workspace.yaml",
                {**work.config, "approval": "ed25519_team"},
            )
        return remote

    write_json(directory / "remote.json", setup(1))
    local = SQLiteJournal(directory / "local.db")
    initial = group(local)
    assert initial.activate(initial.propose())["generation"] == 1
    snapshot = migration(local)
    assert snapshot == migration(local)
    restore_status = journal.initialize(snapshot)
    assert not restore_status["active"]
    refused(journal.token)
    work = Workspace.load(directory)
    write_json(
        directory / "workspace.yaml", {**work.config, "approval": "ed25519_team"}
    )
    inventory = {
        "at_ms": now_ms(),
        "identity": local.history()[-1]["state"]["identity"],
        "holds": ["retained-42"],
        "duties": ["pending-42"],
        "unknown": ["unknown-42"],
        "receipts": ["receipt-42"],
    }

    def switch(db):
        g = group(db)
        review = cutover(db, g.work, g, inventory)
        signatures = evidence(review["id"], ("reviewer", "recovery"))
        approval = TeamApproval(trust, signatures).authorize(
            "test", review["id"], ("reviewer", "recovery")
        )
        db.enable(review["journal"], {"review": review, "approval": approval})
        assert db.audit()["active"]

    enrolled = Workspace.load(directory).config
    write_json(
        directory / "workspace.yaml",
        {**enrolled, "targets": {**enrolled["targets"], "cedar": "different-target"}},
    )
    incompatible = group()
    refused(lambda: cutover(journal, incompatible.work, incompatible, inventory))
    write_json(directory / "workspace.yaml", enrolled)
    local.seal(snapshot["head"], restore_status["instance"])
    switch(journal)
    refused(lambda: local.append(snapshot["head"], "INTENT", {}))
    old.initialize(journal.export())
    write_json(directory / "updated.json", setup(2))
    plan = group().propose()
    assert plan["disposition"] == "UPDATE", plan
    subject = plan["id"]
    proofs = evidence(subject, roles[:3])
    for wrong in (
        evidence(subject, roles[:3], "prod"),
        evidence(subject, roles[:3], start=now_ms() - 60000),
        evidence("different", roles[:3]),
        proofs[:-1],
        proofs[:2] + [proofs[0]],
    ):
        refused(lambda wrong=wrong: group(proofs=wrong).activate(plan))
    write_json(trust, {**config, "revoked": ["reviewer"]})
    refused(lambda: group(proofs=proofs).activate(plan))
    write_json(trust, config)
    write_json(directory / "proofs.json", {"proofs": proofs})
    write_json(directory / "plan.json", plan)
    jobs = [subprocess.Popen([sys.executable, __file__, "runner"]) for _ in range(2)]
    until = time.monotonic() + 15
    while len(list(directory.glob("ready-*"))) < 2:
        assert time.monotonic() < until and all(job.poll() is None for job in jobs)
        time.sleep(0.02)
    (directory / "start").touch()
    results = sorted(job.wait(timeout=20) for job in jobs)
    assert results == [-signal.SIGKILL, 0], results
    assert (directory / "count").read_text() == "install\n"
    refused(journal.export)
    refused(lambda: group(proofs=proofs).recover())
    # Trust rotation must not allow one of the original signers to assume
    # recovery under another actor name, even after the old entry is removed.
    rotated = {
        "keys": {"standby": {**config["keys"]["reviewer"], "role": "recovery"}},
        "revoked": [],
    }
    write_json(trust, rotated)
    now = now_ms()
    alias = sign(
        keys["reviewer"].private_bytes_raw(),
        "standby",
        "recovery",
        "test",
        subject,
        issued=now,
        expires=now + 55000,
    )
    refused(lambda: group(proofs=[alias]).recover())
    write_json(trust, config)
    recovered = group(proofs=evidence(subject, ["recovery"])).recover()
    assert recovered["generation"] == 2
    assert (directory / "count").read_text() == "install\n"
    assert journal.history()[-1]["state"]["approval"]["detail"]["proofs"] == proofs
    refused(lambda: old.enable(old.audit(), {}))
    restore.initialize(journal.export())
    switch(restore)
    refused(journal.token)
    refused(
        lambda: journal.append(
            journal.audit()["head"], "INTENT", journal.history()[-1]["state"]
        )
    )
    assert group(restore).propose()["disposition"] == "NO_CHANGES"
    from kedgespec.lifecycle.monitor import monitor

    saved = restore.audit()
    diagnostics = monitor(
        group(restore),
        {
            **inventory,
            "unknown": [{"since_ms": now_ms() - 6000}],
            "duties": [{"due_at_ms": now_ms() - 1000}],
        },
        "oncall",
    )
    assert {x["code"] for x in diagnostics["findings"]} == {
        "UNKNOWN_OUTCOME",
        "PENDING_DUTY",
        "RETAINED_CAPACITY",
        "MISSED_DEADLINE",
    }
    assert not diagnostics["repair"] and saved == restore.audit()
    with connect("dbname=restored") as db:
        db.execute("CREATE ROLE auditor NOLOGIN")
        db.execute("GRANT SELECT ON public.ks_identity,public.ks_journal TO auditor")
    with connect("dbname=restored") as db:
        db.execute("SET ROLE auditor")
        from kedgespec.lifecycle.postgres import history

        assert history(db) == restore.history()
    with connect("dbname=checkpoint") as db:
        data = db.execute(
            "SELECT evidence FROM ks_cutovers WHERE instance=%s", (restore.token(),)
        ).fetchone()[0]
        assert data["review"]["retain"] == inventory
    print(
        json.dumps(
            {
                "status": "PASSED",
                "generation": 2,
                "native_install_calls": 1,
                "process_exit": results,
                "scope": "PostgreSQL journal, protocol double, operator inventory fixture",
                "restore": restore.audit(),
            }
        )
    )


if __name__ == "__main__":
    runner() if len(sys.argv) > 1 else main()
