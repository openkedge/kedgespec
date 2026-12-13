#!/usr/bin/env python3
"""Exercise the installed adapter against the native fixture's authenticated issuer."""

import json
import sys

from run import inputs

from kedgespec.adapters.kedgeflow import native
from kedgespec.adapters.kedgeflow.reservation import REGISTRATION, stage_proposal
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.execution.portable_operations import operation


def declaration(request):
    proposal = request["proposal"]
    doc, providers, config = inputs(proposal["resources"][0]["id"])
    config.update(request["configuration"])
    enrollment = config["external_composition"]
    enrollment["gateway_workload"] = "spiffe://test/gateway"
    enrollment["witnesses"]["approval"].update(
        issuer="enr_220b04_exec", max_lifetime_ms=30000
    )
    enrollment["witnesses"]["evidence"].update(
        issuer="enr_220b05_exec", max_lifetime_ms=30000
    )
    for member in doc["mandates"][0]["requirements"]:
        if member["kind"] == "approval":
            member["payload"]["authority"] = "enr_220b04_exec"
        elif member["id"] == "fresh-version":
            member["payload"]["max_age_seconds"] = 30
        elif member["kind"] == "reservation":
            member["payload"]["budget"] = "native-budget"
    enrollment["budget"].update(
        id="native-budget",
        resource=config["resource"],
        empty_value="unreserved",
        allocations={
            config["principal"]: {"login": "enr_220c11_exec", "epoch": 1, "ceiling": 1}
        },
    )
    return doc, providers, config


def prepare(request):
    doc, providers, config = declaration(request)
    compiled = compile_governance(
        doc, providers, execution=config, unit="m22d-signed-composition"
    )
    assert compiled.external_compatible, compiled.manifest["unsupported"]
    return compiled


def stage(compiled, proposal):
    op = operation(
        compiled,
        id=proposal["qid"],
        expected_version=proposal["parameters"]["expected_version"],
        parameters=proposal["parameters"],
    )
    staged = stage_proposal(
        compiled,
        op,
        delegation=proposal["delegation"],
        baseline=proposal["baseline_state"][0],
        created_at_ms=proposal["created_at"],
    )
    return op, staged


def issue(request):
    compiled = prepare(request["source"])
    original_op, _ = stage(compiled, request["source"]["proposal"])
    registration = json.loads(compiled.artifacts[REGISTRATION])
    q, ctx = request["original"], request["context"]
    graph = {
        "contract": original_op["contract"],
        "policy": registration["policy"],
        "operation": original_op["digest"],
        "native_execution": {
            "upstream_commit": registration["upstream_commit"],
            "grant": q["grant_digest"],
            "root": q["root_id"],
            "attempt": q["attempt_id"],
            "proposal": ctx["proposal_digest"],
        },
    }
    original = native.bind_original(compiled, original_op, q, graph)
    proposal = request["signed_successor"]
    certificate = request["certificate"]
    op, staged = stage(compiled, json.loads(proposal)["payload"])
    p = request["peer"]
    from pathlib import Path

    def db(login):
        return native.LocalPeer(
            Path(p["psql"]), Path(p["socket"]), p["owner"], "postgres", login
        )

    # This callback transports a request frame to the already authenticated
    # mTLS/DPoP client in the upstream test and reads its actual issuer response.
    def issue_native(frame):
        print(json.dumps({"request": frame}), flush=True)
        return json.loads(sys.stdin.readline())

    inspector = db("enr_220b02_exec")
    issued = native.issue_successor(
        original,
        staged,
        compiled,
        op,
        request["proof"],
        proposal,
        certificate,
        reader=inspector,
        resolver=inspector,
        original_reader=db("kf_reader"),
        issue=issue_native,
    )
    assert issued["state"] == "ISSUED"
    print(
        json.dumps(
            {
                "state": issued["state"],
                "lineage": issued["lineage"],
                "grant_digest": native.wire_digest(
                    "grant", json.loads(issued["native"]["grant"])
                ),
            }
        )
    )


if __name__ == "__main__":
    request = json.loads(sys.stdin.readline())
    if sys.argv[1] == "compile":
        compiled = prepare(request)
        _, staged = stage(compiled, request["proposal"])
        print(
            json.dumps(
                {
                    "registration": json.loads(compiled.artifacts[REGISTRATION]),
                    "proposal": staged["proposal"],
                }
            )
        )
    elif sys.argv[1] == "gateway":
        from gateway_bridge import exercise

        exercise(request, declaration(request["source"]), prepare(request["source"]))
    else:
        issue(request)
