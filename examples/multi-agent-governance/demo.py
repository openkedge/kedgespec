"""Concurrent protected restarts, conserved occupancy and durable follow-up duties."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from secrets import token_bytes
from tempfile import TemporaryDirectory
from threading import Barrier

from kedgespec.case import Observation, Proposal, Snapshot
from kedgespec.execution.admission import LocalRestart
from kedgespec.execution.evidence import HmacEvidenceVerifier, TrustedIssuer, attest
from kedgespec.execution.operations import restart
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.plan import create
from kedgespec.lifecycle.runtime import active_harness
from kedgespec.lifecycle.workspace import initialize, write_json
from kedgespec.serialization import read_document

HERE = Path(__file__).resolve().parent
AGENTS = ("incident", "deployment", "maintenance")


class Clock:
    def __init__(self):
        self.value = datetime(2026, 11, 30, 12, tzinfo=UTC)

    def now(self):
        return self.value


class LostReplyRestart(LocalRestart):
    lose_reply = False

    def _acknowledge(self):
        if self.lose_reply:
            self.lose_reply = False
            raise OSError("fixture dropped the committed response")


class Fleet:
    def __init__(self, directory, *, workspace=None):
        self.workspace = workspace or initialize(directory, execution=True)
        self.source = read_document(HERE / "governance.json")
        if workspace is None:
            self.install(self.source)
        self.clock = Clock()
        self.issuer = TrustedIssuer("trusted_monitoring", token_bytes(32))
        self.evidence = HmacEvidenceVerifier({"health": self.issuer})
        self.runtime = LostReplyRestart(self.workspace, self.evidence, clock=self.clock)
        self.credentials = {actor: token_bytes(32) for actor in AGENTS}
        for actor, credential in self.credentials.items():
            self.runtime.target.enroll(actor, self.workload(actor), credential)
        for index in range(1, 11):
            self.runtime.target.create(f"instance-{index}", "fleet-1")
        self.recovery = token_bytes(32)
        self.runtime.monitor.enroll("independent-health", self.recovery)

    @staticmethod
    def workload(actor):
        return f"spiffe://fleet.test/{actor}"

    def plan(self, document):
        write_json(self.workspace.path("source"), document)
        return create(self.workspace)

    def install(self, document):
        plan = self.plan(document)
        assert plan["activation"]["status"] == "READY", plan["unsupported"]
        LocalApproval().approve(self.workspace, plan, plan["id"])
        assert apply(self.workspace, plan)["status"] == "DEPLOYED"
        return plan

    def operation(self, actor, resource, *, id=None):
        credential = self.credentials[actor]
        op = restart(
            self.runtime.current_contract(),
            id=id or f"{actor}-{resource}",
            principal=actor,
            workload=self.workload(actor),
            resource=f"instance-{resource}",
            incarnation="fleet-1",
            state_version=0,
            scope="fleet",
        )
        binding = self.runtime.prepare(op, credential)["binding"]
        return op, binding, credential

    def execute(self, operation):
        op, binding, credential = operation
        stamp = self.clock.now()
        health = attest(
            op,
            "health",
            self.issuer,
            value=True,
            observed_at=stamp,
            expires_at=stamp + timedelta(minutes=1),
        )
        return self.runtime.execute(op, binding, credential, (health,))

    def snapshot(self, op, local=True):
        stamp = self.clock.now()
        return Snapshot(
            op.id,
            stamp,
            (
                Observation(
                    "unhealthy",
                    "instance_unhealthy",
                    True,
                    stamp,
                    resource=op.action["resource"],
                ),
                Observation(
                    "local",
                    "local_remediation",
                    local,
                    stamp,
                    resource=op.action["resource"],
                ),
            ),
        )


def demo(directory: Path):
    fleet = Fleet(directory / "workspace")
    harness, _ = active_harness(fleet.workspace)
    large = [fleet.operation(actor, i) for i, actor in enumerate(AGENTS, 1)]
    barrier = Barrier(len(AGENTS))

    def bid(candidate):
        op, _, _ = candidate
        assert (
            harness.preflight(op.action, fleet.snapshot(op)).verdict
            == "FEASIBLE_AT_SNAPSHOT"
        )
        barrier.wait(timeout=10)
        return fleet.runtime.reserve(*candidate)

    with ThreadPoolExecutor(max_workers=3) as clients:
        bids = list(clients.map(bid, large))
    winner = next(i for i, result in enumerate(bids) if result["status"] == "RESERVED")
    refusals = [i for i, result in enumerate(bids) if result["status"] == "REFUSED"]
    assert len(refusals) == 2
    print(
        "Three viable requests, nine units requested, three reserved, two capacity refusals."
    )
    primary = large[winner]
    first_small = fleet.operation(AGENTS[refusals[0]], 4)
    second_small = fleet.operation(AGENTS[refusals[1]], 5)
    preference = harness.compare_candidates(
        {
            "local": Proposal(primary[0].action, fleet.snapshot(primary[0])),
            "alternative": Proposal(
                first_small[0].action, fleet.snapshot(first_small[0], local=False)
            ),
        }
    )
    assert fleet.runtime.reserve(*first_small)["status"] == "RESERVED"
    assert fleet.runtime.reserve(*second_small)["status"] == "RESERVED"
    assert (
        fleet.runtime.budget_status(primary[0], primary[2])["budgets"][0]["reserved"]
        == 5
    )

    fleet.runtime.lose_reply = True
    assert fleet.execute(primary)["status"] == "OUTCOME_UNKNOWN"
    assert (
        fleet.runtime.budget_status(primary[0], primary[2])["budgets"][0]["committed"]
        == 3
    )
    receipt = fleet.runtime.reconcile(*primary)["receipt"]
    print(
        "Lost reply retained three committed units and reconciled the original receipt."
    )
    assert fleet.execute(first_small)["status"] == "COMMITTED"
    released = fleet.runtime.monitor.recover(
        primary[0], receipt["id"], "independent-health", fleet.recovery
    )
    assert released["duties"][0]["kind"] == "DUTY_SATISFIED"
    new_candidate = fleet.operation(AGENTS[winner], 6)
    assert fleet.runtime.reserve(*new_candidate)["status"] == "RESERVED"

    replacement = deepcopy(fleet.source)
    replacement["revision"] = "fleet-tenet-update"
    replacement["tenets"][0]["modality"] = "SHOULD_NOT"
    before = fleet.runtime.current_contract()["governance"]["enforcement_digest"]
    fleet.install(replacement)
    assert (
        fleet.runtime.current_contract()["governance"]["enforcement_digest"] == before
    )
    assert fleet.execute(second_small)["status"] == "COMMITTED"
    fleet.clock.value += timedelta(seconds=20)
    assert fleet.runtime.monitor.tick(lambda _: False)["delivery_failed"] == 2
    assert fleet.runtime.monitor.tick(lambda _: True)["delivered"] == 2
    print(
        "Verified recovery released occupancy. A tenet revision preserved pending authority. Two missed duties escalated."
    )
    write_json(
        directory / "aggregate-judgments.json",
        {
            "bids": bids,
            "preference": preference,
            "records": fleet.runtime.aggregate_records(),
            "execution": fleet.runtime.records(),
        },
    )


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() if args.out is None else nullcontext(args.out) as output:
        demo(Path(output))
