"""Fault-injection gateway fixture. The M22D SQL observer uses a real peer."""

import json
import os
import socketserver
import subprocess
import sys
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time_ns

from kedgespec.adapters.kedgeflow import canonical, wire_digest
from kedgespec.adapters.kedgeflow.composition import authority_publication
from kedgespec.adapters.kedgeflow.reservation import REGISTRATION
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.execution.profiles import pinned_schema
from kedgespec.lifecycle.external import ACK_COVERAGE, PROFILE
from kedgespec.lifecycle.workspace import Workspace, write_json
from kedgespec.serialization import read_document

FIXTURES = Path(__file__).resolve().parents[2] / "tests/integration/fixtures/kedgeflow"


def record(kind, payload):
    value = {
        "profile": PROFILE,
        "kind": kind,
        "key_id": "synthetic-fixture",
        "payload": payload,
        "signature": "A" * 86,
    }
    return {
        "record": canonical(value).decode(),
        "digest": wire_digest("enforcement-record", value),
    }


def descriptor_for(config):
    resource = config["resource"]
    ctd = read_document(FIXTURES / "ctd.json")
    payload = ctd["payload"]
    adapter = {
        **payload["adapter_contract"],
        "guard_scope": [resource["id"]],
        "guard_primitive": "FencingToken",
        "completion_mode": "dispatch_bound",
        "idempotency": {
            **payload["adapter_contract"]["idempotency"],
            "parameter": "kf_attempt_id",
        },
    }
    predicate = {
        **payload["concurrency"]["predicate_descriptor"],
        "clauses": [
            {
                "kind": "version_eq",
                "resource": resource,
                "expected_version": str(config["registered_expected_version"]),
            },
        ],
    }
    payload.update(
        action=config["action"]["id"],
        version="1.0",
        gateway_audience=config["audience"],
        parameter_schema=pinned_schema("postgres-reservation")["$defs"]["Parameters"],
        adapter_contract=adapter,
        concurrency={
            **payload["concurrency"],
            "conflict_domain": config["conflict_domain"],
            "predicate_descriptor": predicate,
        },
    )
    return ctd


def fixture(
    directory, inputs, revision=1, installed_at=100, *, gateway="gateway", floor=None
):
    doc, providers, config = inputs(floor["resource"]["id"] if floor else "m22d-alpha")
    resource = config["resource"]
    unit = "m22d-protected-occupancy" if floor else "gateway-test"
    if not floor:
        config["ownership_epoch"] += 2
        config["policy_epoch"] += revision
        config["max_certificate_lifetime_ms"] -= revision
        doc["revision"] = f"gateway-{revision}"
    ctd = descriptor_for(config)
    adapter = ctd["payload"]["adapter_contract"]
    predicate = ctd["payload"]["concurrency"]["predicate_descriptor"]
    config["descriptor_digest"] = wire_digest("ctd", ctd)
    compiled = compile_governance(doc, providers, execution=config, unit=unit)
    native = json.loads(compiled.artifacts[REGISTRATION])
    registration = {
        "tenant": config["tenant"],
        "policy": native["policy"],
        "ownership_epoch": config["ownership_epoch"],
        "trust_digest": "8" * 64,
        "obligation_manifest_digest": native["policy_definition"][
            "obligation_manifest_digest"
        ],
        "issuer_keys": {"issuer": "3" * 64},
        "acknowledger": {
            "component_id": gateway,
            "workload_id": config["external_composition"]["gateway_workload"],
            "key_id": "gateway",
            "public_key_hex": "4" * 64,
            "max_lifetime_ms": 60000,
        },
        "scope": {
            "conflict_domain": config["conflict_domain"],
            "action": native["scope"]["action"],
            "resource": resource,
            "audience": config["audience"],
            "adapter_contract": adapter,
            "predicate_descriptor": predicate,
        },
    }
    publication = record(
        "publish_policy",
        {"registration": registration, "definition": native["policy_definition"]},
    )
    descriptor = record(
        "register_descriptor",
        {"registration": registration, "descriptor": canonical(ctd).decode()},
    )
    installation = record(
        "install",
        {
            "registration": registration,
            "revision": revision,
            "expected_revision": revision - 1,
            "policy_publication_digest": publication["digest"],
            "descriptor_publication_digest": descriptor["digest"],
        },
    )
    signed = {
        kind: item["record"]
        for kind, item in (
            ("publish_policy", publication),
            ("register_descriptor", descriptor),
            ("install", installation),
        )
    }
    ack = record(
        "acknowledge",
        {
            "installation_digest": installation["digest"],
            "revision": revision,
            "component_id": gateway,
            "workload_id": config["external_composition"]["gateway_workload"],
            "coverage": ACK_COVERAGE,
            "installed_at": installed_at,
            "expires_at": installed_at
            + registration["acknowledger"]["max_lifetime_ms"],
        },
    )
    publication = floor["id"] if floor else str(revision + 2) * 64
    workspace = {
        "version": "0.5",
        "unit": unit,
        "owner": "ops",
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
            "component": gateway,
            "publication": publication,
        },
    }
    for name, data in [
        ("workspace.yaml", workspace),
        ("execution.json", config),
        ("providers.json", providers),
        ("governance.json", doc),
        ("signed.json", signed),
    ]:
        write_json(directory / name, data)
    return (
        Workspace.load(directory),
        signed,
        {"installation": installation, "acknowledgement": ack},
        authority_publication(compiled, publication),
    )


class Proxy(socketserver.StreamRequestHandler):
    def handle(self):
        request = json.loads(self.rfile.readline())
        response = self.server.send(request)
        if response:
            self.wfile.write(canonical(response) + b"\n")


def campaign(directory, inputs, endpoint, sql, literal):
    import pwd

    now = lambda: time_ns() // 1_000_000
    _, _, remote, writer = fixture(directory, inputs, installed_at=now())
    peer = endpoint("reader")
    sql(
        f"GRANT SELECT ON kf_composition.authority TO {peer.login}; SELECT kf_composition.install_authority({literal(writer)});"
    )
    write_json(
        directory / "observer.json",
        {
            "psql": str(peer.psql),
            "socket": str(peer.socket),
            "server_account": pwd.getpwuid(os.getuid()).pw_name,
            "database": peer.database,
            "login": peer.login,
        },
    )
    traffic = []

    def send(request):
        base = {"profile": PROFILE, "request_id": request["request_id"]}
        if request["operation"] == "query":
            traffic.append("query")
            return {**base, "operation": "snapshot", **remote}
        value = json.loads(request["record"])
        kind = value["kind"]
        traffic.append(kind)
        if kind == "install":
            assert request["record"] == updated["installation"]["record"]
            remote.update(updated)
            return None
        return {
            **base,
            "operation": "applied",
            "kind": kind,
            "record": request["record"],
            "digest": wire_digest("enforcement-record", value),
        }

    with TemporaryDirectory(dir="/tmp") as secret:
        sock = str(Path(secret) / "bridge")

        def cli(verb, *args, code=0):
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "kedgespec",
                    "binding",
                    verb,
                    "--workspace",
                    str(directory),
                    "--observer",
                    str(directory / "observer.json"),
                    "--control",
                    sock,
                    *args,
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=12,
            )
            assert result.returncode == code, (result.stdout, result.stderr)
            return json.loads(result.stdout)

        with socketserver.UnixStreamServer(sock, Proxy) as server:
            server.send = send
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                path = str(directory / "plan.json")
                opts = ["--signed", str(directory / "signed.json")]

                def deploy(plan, code=0):
                    return cli(
                        "apply",
                        path,
                        "--plan-id",
                        plan["id"],
                        "--operator",
                        "maintainer",
                        *opts,
                        code=code,
                    )

                plan = cli("plan", "--adopt-only", "--out", path, *opts)
                assert (
                    plan["disposition"] == "ADOPT" and deploy(plan)["generation"] == 1
                )
                assert cli("plan")["disposition"] == "NO_CHANGES" and set(traffic) == {
                    "query"
                }
                _, _, updated, next_writer = fixture(directory, inputs, 2, now())
                assert cli("plan", *opts)["disposition"] == "BLOCKED"
                sql(f"SELECT kf_composition.install_authority({literal(next_writer)});")
                plan = cli("plan", "--out", path, *opts)
                assert (
                    plan["disposition"] == "UPDATE"
                    and deploy(plan, 3)["status"] == "RECOVERY_REQUIRED"
                )
                count = len(traffic)
                assert cli("recover")["generation"] == 2 and traffic[count:] == [
                    "query"
                ]
                assert cli("plan")["disposition"] == "NO_CHANGES"
                assert traffic.count("install") == 1
                return {
                    "status": "PASSED",
                    "scope": "simulated gateway with real PostgreSQL authority reader",
                    "generation": 2,
                    "traffic": traffic,
                }
            finally:
                server.shutdown()
                thread.join()
