"""Reproduce a deliberately colocated governance deployment and recovery drill."""

import argparse
import json
import runpy
import subprocess
import sys
from contextlib import nullcontext
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from kedgespec.adapters.governed import inspect_candidate, invoke_candidate
from kedgespec.execution.evidence import attest
from kedgespec.lifecycle.plan import create
from kedgespec.lifecycle.workspace import Workspace, write_json
from kedgespec.operations_cli import deployment, original, runtime
from kedgespec.serialization import ValidationError

HERE = Path(__file__).resolve().parent


def control(root, *args):
    result = subprocess.run(
        [sys.executable, str(HERE / "manage.py"), str(root), *map(str, args)],
        capture_output=True,
        check=True,
        text=True,
    )
    return json.loads(result.stdout)


def configuration(root):
    initial = control(root, "init")
    declared = initial["plan"]
    assert control(root, "deployment")["status"] == "UNKNOWN"
    control(root, "activate", "--plan-id", declared["id"])
    adoption = control(root, "deployment")
    assert adoption["status"] == "OBSERVED_LOCAL"
    pending = control(root, "invoke", "configuration-change", "--value", "reviewed")
    assert pending["code"] == "APPROVAL_OUTSTANDING"
    request = pending["requests"][0]
    review = control(root, "review", request)
    assert review["operation"]["parameters"] == {"value": "reviewed"}
    grant = control(root, "decide", request, "GRANTED")
    result = control(root, "invoke", "configuration-change", "--approval", grant["id"])
    assert result["phase"] == "EFFECT_COMMITTED" and len(result["obligations"]) == 1
    recovered = control(root, "reconcile", "configuration-change")
    assert recovered["receipt"] == result["receipt"]
    assert control(root, "review", "absent")["status"] == "UNKNOWN"
    return {
        "activation": declared,
        "adoption": adoption,
        "approval": control(root, "approvals"),
        "receipt": recovered["receipt"]["id"],
        "duty": recovered["obligations"][0],
    }


def restart(root):
    fixture = runpy.run_path(str(HERE.parent / "multi-agent-governance" / "demo.py"))
    fleet = fixture["Fleet"](root)
    actors = fixture["AGENTS"]
    authority = lambda principal: {
        "principal": principal,
        "workload": fleet.workload(principal),
    }
    provider = fleet.runtime
    first, first_binding, incident = fleet.operation(actors[0], 1)
    delayed, delayed_binding, deployment_token = fleet.operation(actors[1], 4)

    def evidence(op):
        now = fleet.clock.now()
        return (
            attest(
                op,
                "health",
                fleet.issuer,
                value=True,
                observed_at=now,
                expires_at=now + timedelta(seconds=60),
            ),
        )

    candidates = {
        "first": (first, fleet.snapshot(first)),
        "delayed": (delayed, fleet.snapshot(delayed, local=False)),
    }
    discovered = inspect_candidate(provider, candidates, "first", incident)
    assert discovered["preference"]["pairs"]
    fleet.runtime.lose_reply = True
    lost = invoke_candidate(
        provider, first, discovered, credential=incident, evidence_for=evidence
    )
    assert lost["invocation"]["phase"] == "OUTCOME_UNKNOWN"
    restarted_workspace = Workspace.load(root)
    retrieved = original(
        restarted_workspace,
        first.id,
        authority(actors[0]),
        "fleet",
        incident,
        recover=True,
    )
    assert retrieved["status"] == "RECONCILED" and retrieved["receipt"]

    assert (
        provider.reserve(delayed, delayed_binding, deployment_token)["status"]
        == "RESERVED"
    )
    assert (
        provider.mark_dispatch(delayed, delayed_binding, deployment_token)
        == "DISPATCH_CLAIMED"
    )
    fleet.clock.value += timedelta(seconds=46)
    failed_delivery = provider.monitor.tick(lambda _: False)
    assert failed_delivery["delivery_failed"] == 1
    delivered = provider.monitor.tick(lambda _: True)
    assert delivered["delivered"] == 1
    assert provider.monitor.tick(lambda _: True)["delivered"] == 0
    provider.budget_status(
        delayed, deployment_token
    )  # Expiry must preserve the marked, unresolved hold.
    unknown = runtime(
        restarted_workspace, authority(actors[1]), "fleet", deployment_token
    )
    assert unknown["operations"][0]["phase"] == "DISPATCH_PENDING"
    assert unknown["budgets"][0]["reserved"] == 1

    preferred = deepcopy(fleet.source)
    preferred["revision"] = "operator-tenet-update"
    preferred["tenets"][0]["modality"] = "SHOULD_NOT"
    fleet.plan(preferred)
    tenet_plan = create(restarted_workspace, finite=True, include_review=True)
    review = runtime(
        restarted_workspace,
        authority(actors[1]),
        "fleet",
        deployment_token,
        plan=tenet_plan,
    )
    assert (
        review["operations"][0]["potential_revalidation"]
        == "CURRENT_MANDATORY_IDENTITY"
    )
    fleet.install(preferred)

    mandatory = deepcopy(preferred)
    mandatory["revision"] = "operator-hard-policy-update"
    mandatory["hard_policies"] = [
        {
            "id": "protected-console",
            "modality": "MUST_NOT",
            "selector": {
                "principals": ["*"],
                "actions": ["restart_instance"],
                "resources": ["instance-10"],
                "scopes": ["fleet"],
            },
            "condition": {"op": "literal", "type": "boolean", "value": True},
        }
    ]
    fleet.plan(mandatory)
    change = create(restarted_workspace, include_review=True)
    affected = runtime(
        restarted_workspace,
        authority(actors[1]),
        "fleet",
        deployment_token,
        plan=change,
    )
    assert (
        affected["operations"][0]["potential_revalidation"]
        == "REVALIDATE_POTENTIALLY_AFFECTED"
    )
    fleet.install(mandatory)
    assert deployment(restarted_workspace)["status"] == "IN_SYNC"

    contracted = deepcopy(mandatory)
    contracted["revision"] = "operator-capacity-contraction"
    contracted["budgets"][0]["limit"] = 2
    contracted["budgets"][0]["ceilings"] = dict.fromkeys(actors, 2)
    reject = fleet.plan(contracted)
    assert reject["activation"]["status"] == "BLOCKED"
    write_json(
        restarted_workspace.path("execution"),
        {**restarted_workspace.execution(), "capacity_contraction": "drain"},
    )
    drain = fleet.install(contracted)
    assert (
        drain["changes"]["changes"]["budget_impacts"][0]["capacity_mode"] == "DRAINING"
    )
    draining = runtime(
        restarted_workspace, authority(actors[1]), "fleet", deployment_token
    )["budgets"][0]
    assert (draining["mode"], draining["liability"], draining["available"]) == (
        "DRAINING",
        4,
        0,
    )
    denied = fleet.operation("maintenance", 5)
    assert provider.reserve(*denied)["code"] == "CAPACITY_EXHAUSTED"
    try:
        original(
            restarted_workspace,
            delayed.id,
            authority(actors[1]),
            "fleet",
            incident,
            recover=True,
        )
    except ValidationError:
        pass
    else:
        raise AssertionError("wrong workload could read or recover the operation")
    fenced = original(
        restarted_workspace,
        delayed.id,
        authority(actors[1]),
        "fleet",
        deployment_token,
        recover=True,
    )
    assert fenced["current"]["phase"] == "PROVEN_NON_COMMIT"
    reconciled = provider.reconcile(first, first_binding, incident)
    releases = provider.monitor.recover(
        first, reconciled["receipt"]["id"], "independent-health", fleet.recovery
    )
    assert releases == provider.monitor.recover(
        first, reconciled["receipt"]["id"], "independent-health", fleet.recovery
    )
    healthy = runtime(
        restarted_workspace, authority(actors[1]), "fleet", deployment_token
    )["budgets"][0]
    assert (healthy["mode"], healthy["liability"], healthy["available"]) == (
        "NORMAL",
        0,
        2,
    )
    retry = fleet.operation("maintenance", 6)
    assert provider.reserve(*retry)["status"] == "RESERVED"

    return {
        "adoption": deployment(restarted_workspace),
        "lost_ack": lost["invocation"]["phase"],
        "original_outcome": retrieved["receipt"],
        "retained_uncertainty": unknown["operations"][0],
        "tenet_only": review["operations"][0]["potential_revalidation"],
        "mandatory_change": affected["operations"][0]["potential_revalidation"],
        "contraction_rejected": reject["activation"]["status"],
        "draining": draining,
        "fenced": fenced["current"]["phase"],
        "delivery": {"first": failed_delivery, "second": delivered},
        "after_verified_recovery": healthy,
    }


def demo(root):
    return {
        "configuration": configuration(root / "configuration"),
        "restart": restart(root / "restart"),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.out:
        args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    with TemporaryDirectory() if args.out is None else nullcontext(args.out) as root:
        print(json.dumps(demo(Path(root)), indent=2))
