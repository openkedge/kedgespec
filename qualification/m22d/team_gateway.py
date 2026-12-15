"""Run two process-isolated deployment clients against the signed M22 gateway."""

import multiprocessing
import signal
from multiprocessing.connection import wait

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from run import endpoint, sql

from kedgespec.lifecycle.bindings import GatewayGroup
from kedgespec.lifecycle.postgres import PostgresJournal, connect, history
from kedgespec.lifecycle.team import TeamApproval, now_ms, sign
from kedgespec.lifecycle.team_cli import cutover, migration
from kedgespec.lifecycle.workspace import Workspace, write_json
from kedgespec.serialization import ValidationError

DEPLOY = ("author", "reviewer", "deployer")


def group(root, journal, send, clock, signed=None, proofs=None):
    return GatewayGroup(
        Workspace.load(root),
        journal,
        send,
        endpoint("kf_reader").authority,
        signed=signed,
        clock=lambda: clock,
        approval=TeamApproval(root / "trust.json", proofs or []),
    )


def runner(pipe, root, journal, clock, signed, plan, approvals):
    def send(frame):
        pipe.send(frame)
        return pipe.recv()

    client = group(root, journal, send, clock, signed, approvals)
    assert client.propose() == plan
    pipe.send("ready")
    assert pipe.recv() == "start"
    try:
        client.activate(plan)
    except ValidationError as exc:
        assert "STALE_PLAN" in str(exc), exc
    else:
        raise AssertionError("expected a fenced runner or a killed publisher")

    # Only the surviving process receives the independent recovery authorization.
    pipe.send("fenced")
    recovery = group(root, journal, send, clock, proofs=pipe.recv())
    result = recovery.recover()
    assert result["status"] == "DEPLOYED" and result["generation"] == 2
    pipe.send("recovered")


def race(send, args, recovery):
    ctx = multiprocessing.get_context("spawn")
    jobs = {}
    try:
        for _ in range(2):
            parent, child = ctx.Pipe()
            job = ctx.Process(target=runner, args=(child, *args))
            job.start()
            child.close()
            jobs[parent] = job
        ready = set()
        winner = survivor = None
        writes = []
        while not winner or not survivor:
            active = [p for p in jobs if p not in (winner, survivor)]
            events = wait(active, timeout=30)
            assert events, "deployment clients stalled"
            for pipe in events:
                frame = pipe.recv()
                if frame == "ready":
                    ready.add(pipe)
                    if len(ready) == 2:
                        for peer in jobs:
                            peer.send("start")
                elif frame == "fenced":
                    assert survivor is None
                    survivor = pipe
                else:
                    if frame["operation"] == "apply":
                        writes.append(pipe)
                    try:
                        reply = send(frame)
                    except TimeoutError:
                        # The native bridge withholds the response only after
                        # installation and acknowledgement have both succeeded.
                        assert frame["operation"] == "apply" and winner is None
                        winner = pipe
                        jobs[pipe].kill()
                        jobs[pipe].join(10)
                        assert jobs[pipe].exitcode == -signal.SIGKILL
                    else:
                        pipe.send(reply)
        assert writes == [winner] * 3 and survivor != winner
        survivor.send(recovery)
        assert survivor.poll(30)
        query = survivor.recv()
        assert query["operation"] == "query"
        survivor.send(send(query))
        assert survivor.poll(30) and survivor.recv() == "recovered"
        jobs[survivor].join(10)
        assert jobs[survivor].exitcode == 0
        return sorted(job.exitcode for job in jobs.values())
    finally:
        for pipe, job in jobs.items():
            if job.is_alive():
                job.kill()
            job.join(10)
            pipe.close()


def exercise(root, local, send, clock, signed, revised):
    # All databases belong to this disposable peer-authenticated test cluster.
    sql("CREATE DATABASE ks_deployment")
    sql("CREATE DATABASE ks_checkpoint")
    sql("CREATE DATABASE ks_restore")
    journal = PostgresJournal("dbname=ks_deployment", "dbname=ks_checkpoint")
    restore = PostgresJournal("dbname=ks_restore", "dbname=ks_checkpoint")
    keys = {role: Ed25519PrivateKey.generate() for role in (*DEPLOY, "recovery")}
    trust = root / "trust.json"
    write_json(
        trust,
        {
            "keys": {
                role: {
                    "role": role,
                    "public": key.public_key().public_bytes_raw().hex(),
                    "environments": ["test"],
                }
                for role, key in keys.items()
            },
            "revoked": [],
        },
    )

    def evidence(subject, roles):
        now = now_ms()
        return [
            sign(
                keys[role].private_bytes_raw(),
                role,
                role,
                "test",
                subject,
                issued=now,
                expires=now + 120000,
            )
            for role in roles
        ]

    work = Workspace.load(root)
    write_json(root / "workspace.yaml", {**work.config, "approval": "ed25519_team"})
    snapshot = migration(local)
    inventory = {
        "at_ms": now_ms(),
        "identity": snapshot["history"][-1]["state"]["identity"],
        "holds": [],
        "duties": [],
        "receipts": [],
        "unknown": [],
    }

    def switch(db, backup):
        assert not db.initialize(backup)["active"]
        client = group(root, db, send, clock)
        review = cutover(db, client.work, client, inventory)
        roles = ("reviewer", "recovery")
        approval = TeamApproval(trust, evidence(review["id"], roles)).authorize(
            "test", review["id"], roles
        )
        if db is journal:
            local.seal(backup["head"], review["journal"]["instance"])
        assert db.enable(review["journal"], {"review": review, "approval": approval})[
            "active"
        ]
        assert client.propose()["disposition"] == "NO_CHANGES"

    switch(journal, snapshot)
    write_json(root / "governance.json", revised)
    plan = group(root, journal, send, clock, signed).propose()
    assert plan["disposition"] == "UPDATE" and plan["generation"] == 1
    deploy = evidence(plan["id"], DEPLOY)
    recovery = evidence(plan["id"], ("recovery",))
    exits = race(send, (root, journal, clock, signed, plan, deploy), recovery)
    switch(restore, journal.export())
    assert not journal.audit()["active"]
    try:
        journal.token()
    except ValidationError as exc:
        assert "inactive or stale" in str(exc), exc
    else:
        raise AssertionError("superseded writer still holds its lease")
    with connect(restore.dsn) as db:
        db.execute("CREATE ROLE ks_auditor NOLOGIN")
        db.execute("GRANT SELECT ON public.ks_journal TO ks_auditor")
        db.execute("SET ROLE ks_auditor")
        rows = history(db)
    assert [r["event"] for r in rows] == ["INTENT", "VERIFIED"] * 2
    state = rows[-1]["state"]
    assert state["generation"] == 2 and state["pending"] is None
    assert state["approval"]["detail"]["proofs"] == deploy
    assert state["recovery"]["proofs"] == recovery
    assert state["verified"]["installed"] == plan["gateway"]["installation_digest"]
    return {
        "process_exit": exits,
        "recovery_queries": 1,
        "native_installs": 1,
        "restored_events": len(rows),
        "prior_writer_fenced": True,
    }
