"""Manage the native signed installation in the pinned, disposable test overlay."""

import json
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from run import endpoint, literal, sql

from kedgespec.adapters.kedgeflow.composition import authority_publication
from kedgespec.lifecycle.bindings import GatewayGroup
from kedgespec.lifecycle.journal import SQLiteJournal
from kedgespec.lifecycle.workspace import Workspace, write_json


def exercise(request, inputs, compiled):
    doc, providers, config = inputs
    floor = authority_publication(compiled, "a" * 64)
    migrations = Path(os.environ["KF_TEST_M22D_MIGRATIONS"])
    sql((migrations / "0003-acknowledged-authority.sql").read_text())
    sql(f"""
        WITH pub AS (SELECT {literal(floor)} AS v)
        INSERT INTO kf_reservation.resource
        SELECT v->>'tenant',v->>'conflict_domain',v->'resource'->>'id',v->'resource'->>'incarnation',241,0,'unreserved',true FROM pub;
        SELECT kf_composition.install_authority({literal(floor)});
        GRANT USAGE ON SCHEMA kf_composition TO kf_reader;
        GRANT SELECT ON kf_composition.authority TO kf_reader;
    """)
    # The upstream regression harness also owns unrelated fixture rows.
    physical = f"""
        WITH pub AS (SELECT {literal(floor)} AS v)
        SELECT version,last_fence,reservation,active FROM kf_reservation.resource,pub
        WHERE tenant=v->>'tenant' AND resource_id=v->'resource'->>'id'
          AND incarnation=v->'resource'->>'incarnation';
    """
    assert sql(physical) == "241|0|unreserved|t"
    sent = []

    def send(frame):
        sent.append(frame["operation"])
        print(json.dumps(frame), flush=True)
        reply = json.loads(sys.stdin.readline())
        if reply.get("lost"):
            raise TimeoutError("lost signed response")
        return reply

    with TemporaryDirectory() as directory:
        root = Path(directory)
        workspace = {
            "version": "0.5",
            "unit": "m22d-signed-composition",
            "owner": "gateway-operator",
            "environment": "test",
            "activation": "kedgeflow_gateway",
            "approval": "local_explicit",
            "state_dir": ".kedgespec",
            "targets": {p["adapter"]: p["id"] for p in providers["providers"]},
            "execution": "execution.json",
            "providers": "providers.json",
            "source": "governance.json",
            "binding": {
                "address": "test/reservation/gateway",
                "component": "gateway-test",
                "publication": floor["id"],
            },
        }
        for name, data in [
            ("workspace.yaml", workspace),
            ("execution.json", config),
            ("providers.json", providers),
            ("governance.json", doc),
        ]:
            write_json(root / name, data)

        def group(signed=None, offset=0):
            return GatewayGroup(
                Workspace.load(root),
                SQLiteJournal(root / "journal.sqlite"),
                send,
                endpoint("kf_reader").authority,
                signed=signed,
                clock=lambda: request["now"] + offset,
                approval=lambda w, p: {"plan": p["id"]},
            )

        first = group(request["signed"])
        plan = first.propose(adopt_only=True)
        assert plan["disposition"] == "ADOPT", plan.get("reason")
        assert first.activate(plan)["generation"] == 1
        assert group().propose()["disposition"] == "NO_CHANGES" and set(sent) == {
            "query"
        }
        assert group(offset=61000).verify()["status"] == "DRIFT"
        revised = {**doc, "revision": "reviewed-reinstallation"}
        signed = {**request["signed"], "install": request["next"]}
        extra = {}
        if os.getenv("KF_TEST_M22D_TEAM") == "1":
            from team_gateway import exercise as team_race

            extra["team"] = team_race(
                root, first.journal, send, request["now"], signed, revised
            )
        else:
            write_json(root / "governance.json", revised)
            change = group(signed)
            plan = change.propose()
            assert plan["disposition"] == "UPDATE", plan.get("reason")
            assert change.activate(plan)["status"] == "RECOVERY_REQUIRED"
            mark = len(sent)
            recovered = group().recover()
            assert recovered["generation"] == 2 and sent[mark:] == ["query"]
            assert group().propose()["disposition"] == "NO_CHANGES"
        assert sql(physical) == "241|0|unreserved|t"
        print(
            json.dumps(
                {
                    "status": "RECOVERED",
                    "generation": 2,
                    "frames": sent,
                    "native_writer_version": 241,
                    **extra,
                }
            ),
            flush=True,
        )
