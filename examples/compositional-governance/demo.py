"""Run isolated agent clients against one composed local restart boundary."""

import json
import sqlite3
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from secrets import token_bytes
from tempfile import TemporaryDirectory
from threading import Barrier

from kedgespec.adapters.governed import inspect_candidate, invoke_candidate
from kedgespec.case import Observation, Snapshot
from kedgespec.execution.admission import LocalRestart
from kedgespec.execution.evidence import HmacEvidenceVerifier, TrustedIssuer, attest
from kedgespec.execution.operations import restart
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.plan import create
from kedgespec.lifecycle.workspace import initialize, write_json
from kedgespec.serialization import read_document

HERE = Path(__file__).resolve().parent
AGENTS = ("incident", "deployment", "maintenance")


class Clock:
    value = datetime(2026, 12, 2, 12, tzinfo=UTC)

    def now(self):
        return self.value


class ReferenceFleet:
    def __init__(self, directory):
        self.workspace = initialize(directory, execution=True)
        self.configuration = read_document(HERE / "provider.json")
        write_json(self.workspace.path("execution"), self.configuration)
        self.source = read_document(HERE / "governance.json")
        self.install(self.source)
        self.clock = Clock()
        self.issuer = TrustedIssuer("trusted_monitoring", token_bytes(32))
        self.verifier = HmacEvidenceVerifier({"health": self.issuer})
        self.provider = self.reopen()
        self.agents = {name: token_bytes(32) for name in AGENTS}
        self.operator = token_bytes(32)
        self.recovery = token_bytes(32)
        self.provider.enroll_approver("fleet-operator", "fleet", self.operator)
        self.provider.monitor.enroll("independent-health", self.recovery)
        for name, credential in self.agents.items():
            self.provider.target.enroll(name, self.workload(name), credential)
        for number in range(1, 6):
            self.provider.target.create(f"instance-{number}", "fleet-1")

    @staticmethod
    def workload(name):
        return f"spiffe://fleet.test/{name}"

    def reopen(self):
        return LocalRestart(self.workspace, self.verifier, clock=self.clock)

    def plan(self, source):
        write_json(self.workspace.path("source"), source)
        return create(self.workspace)

    def install(self, source):
        plan = self.plan(source)
        assert plan["activation"]["status"] == "READY", plan["unsupported"]
        LocalApproval().approve(self.workspace, plan, plan["id"])
        assert apply(self.workspace, plan)["status"] == "DEPLOYED"
        return plan

    def prepare(self, name, number, *, identifier=None):
        operation = restart(
            self.provider.current_contract(),
            id=identifier or f"{name}-{number}",
            principal=name,
            workload=self.workload(name),
            resource=f"instance-{number}",
            scope="fleet",
            incarnation="fleet-1",
            state_version=0,
        )
        credential = self.agents[name]
        binding = self.provider.prepare(operation, credential)["binding"]
        return operation, binding, credential

    def evidence(self, operation, *, lifetime=60):
        now = self.clock.now()
        return (
            attest(
                operation,
                "health",
                self.issuer,
                value=True,
                observed_at=now,
                expires_at=now + timedelta(seconds=lifetime),
            ),
        )

    def grant(self, candidate, *, lifetime=900):
        requests = self.provider.request_operation_approvals(*candidate)
        return {
            request: self.provider.decide_operation_approval(
                candidate[0],
                request,
                self.operator,
                decision="GRANTED",
                lifetime=lifetime,
            )["id"]
            for request in requests
        }

    def invoke(self, candidate, choices, selection, **options):
        operation, _, credential = candidate
        return invoke_candidate(
            self.provider,
            operation,
            inspect_candidate(self.provider, choices, selection, credential),
            credential=credential,
            evidence_for=self.evidence,
            **options,
        )

    def observe(self):
        uri = self.provider.target.path.as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            return {
                resource: {"version": version, "restart_count": count}
                for resource, version, count in db.execute(
                    "SELECT id, version, restart_count FROM resource ORDER BY id"
                )
            }

    def snapshot(self, operation, preferred=True):
        now = self.clock.now()
        return Snapshot(
            operation.id,
            now,
            (
                Observation(
                    "health",
                    "instance_unhealthy",
                    True,
                    now,
                    resource=operation.action["resource"],
                ),
                Observation(
                    "preference",
                    "local_remediation",
                    preferred,
                    now,
                    resource=operation.action["resource"],
                ),
            ),
        )


class LostReply(LocalRestart):
    def _acknowledge(self):
        raise OSError("fixture dropped the committed acknowledgment")


def demonstrate(directory):
    fleet = ReferenceFleet(directory / "fleet")
    provider = fleet.provider
    preferred = fleet.prepare(AGENTS[0], 1)
    alternative = fleet.prepare(AGENTS[0], 4)
    choices = {
        "preferred": (preferred[0], fleet.snapshot(preferred[0])),
        "alternative": (
            alternative[0],
            fleet.snapshot(alternative[0], preferred=False),
        ),
    }
    (preference,) = inspect_candidate(provider, choices, "preferred", preferred[2])[
        "preference"
    ]["pairs"]
    assert (
        preference["right"] == "preferred"
        and preference["verdict"] == "RIGHT_PREFERRED"
    )
    blocked = fleet.invoke(preferred, choices, "preferred")
    assert blocked["result"]["code"] == "APPROVAL_OUTSTANDING"
    assert blocked["invocation"]["liability"] == []
    other = fleet.invoke(alternative, choices, "alternative")
    assert other["result"]["status"] == "COMMITTED"

    contenders = [preferred, fleet.prepare(AGENTS[1], 2), fleet.prepare(AGENTS[2], 3)]
    grants = [fleet.grant(candidate) for candidate in contenders]
    barrier = Barrier(len(contenders))

    def reserve(index):
        barrier.wait(timeout=10)
        return provider.reserve(*contenders[index], grants=grants[index])

    with ThreadPoolExecutor(max_workers=len(contenders)) as clients:
        bids = list(clients.map(reserve, range(len(contenders))))
    assert sorted(bid["status"] for bid in bids) == ["REFUSED", "REFUSED", "RESERVED"]
    winner = next(
        index for index, bid in enumerate(bids) if bid["status"] == "RESERVED"
    )
    pending = contenders[winner]
    provider.decide_operation_approval(
        pending[0], next(iter(grants[winner])), fleet.operator, decision="REVOKED"
    )
    denied = provider.execute(
        *pending, fleet.evidence(pending[0]), grants=grants[winner]
    )
    assert denied["code"] == "APPROVAL_REVOKED"
    assert fleet.observe()[pending[0].action["resource"]]["restart_count"] == 0
    assert provider.reconcile(*pending)["receipt"] is None
    assert (
        provider.inspect_invocation(pending[0], pending[2])["phase"]
        == "PROVEN_NON_COMMIT"
    )

    next_index = (winner + 1) % len(contenders)
    replay = contenders[next_index]
    accepted = grants[next_index]
    assert provider.reserve(*replay, grants=accepted)["status"] == "RESERVED"
    replacement = deepcopy(fleet.source)
    replacement["revision"] = "composition-tenet-update"
    replacement["tenets"][0]["modality"] = "SHOULD_NOT"
    enforcement = provider.current_contract()["governance"]["enforcement_digest"]
    plan = fleet.install(replacement)
    assert (
        provider.current_contract()["governance"]["enforcement_digest"] == enforcement
    )

    lost = LostReply(fleet.workspace, fleet.verifier, clock=fleet.clock)
    assert (
        lost.execute(*replay, fleet.evidence(replay[0]), grants=accepted)["status"]
        == "OUTCOME_UNKNOWN"
    )
    reopened = fleet.reopen()
    receipt = reopened.reconcile(*replay)["receipt"]
    assert receipt and reopened.execute(*replay, ())["receipt"] == receipt
    duties = [
        row
        for row in reopened.aggregate_records()
        if row["kind"] == "DUTY_CREATED"
        and row["definition"]["receipt"] == receipt["id"]
    ]
    assert len(duties) == 1
    observed = fleet.observe()
    assert observed[replay[0].action["resource"]] == {"version": 1, "restart_count": 1}
    assert sum(row["restart_count"] for row in observed.values()) == 2

    unsupported_config = deepcopy(fleet.configuration)
    unsupported_config.pop("requirement_composition")
    write_json(fleet.workspace.path("execution"), unsupported_config)
    unsupported = fleet.plan(replacement)
    assert unsupported["activation"]["status"] == "BLOCKED"
    return {
        "composition": plan["manifest"]["execution"]["composition"],
        "preference": preference,
        "preferred": blocked["invocation"]["phase"],
        "alternative": other["invocation"]["phase"],
        "concurrent_reservations": [bid["status"] for bid in bids],
        "revoked": denied["code"],
        "mandatory_digest_after_tenet_update": enforcement,
        "reconciled_receipt": receipt,
        "duty": duties[0]["duty"],
        "observed_target": observed,
        "unsupported": unsupported["manifest"]["execution"]["composition"]["status"],
    }


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() if args.out is None else nullcontext(args.out) as root:
        print(json.dumps(demonstrate(Path(root)), indent=2))
