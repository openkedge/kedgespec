"""Author, lock, deploy, enforce, explain and reconcile one governance declaration."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from runpy import run_path
from shutil import copyfile, copytree
from tempfile import TemporaryDirectory
from threading import Barrier

from kedgespec.adapters.harness import GUIDANCE
from kedgespec.case import Proposal
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.language import LOCK, resolve
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.plan import create
from kedgespec.lifecycle.runtime import active_harness, observe
from kedgespec.lifecycle.workspace import initialize, write_json
from kedgespec.reasoning.ingest import project
from kedgespec.reasoning.ledger import (
    Context,
    Ledger,
    Present,
    View,
    Writer,
    make_record,
    support,
)
from kedgespec.serialization import digest, read_document

HERE = Path(__file__).resolve().parent
Fleet = run_path(str(HERE.parent / "multi-agent-governance" / "demo.py"))["Fleet"]
subject = run_path(str(HERE.parent / "shared-normative-reasoning" / "demo.py"))[
    "subject"
]


def demo(directory: Path) -> dict:
    workspace = initialize(directory / "workspace", execution=True, unit="fleet")
    source = workspace.path("source")
    copyfile(HERE / "governance.yaml", source)
    copytree(HERE / "modules", workspace.root / "modules")
    lock_path = workspace.root / LOCK
    raw = read_document(source)

    def adopt(label, policy=None, *, lock=False):
        if policy is not None:
            write_json(source, policy)
        options = {
            "providers": workspace.providers(),
            "execution": workspace.execution(),
        }
        if lock:
            lock_document = resolve(source, update_lock=True, **options).lock
            write_json(lock_path, lock_document)
        authored = resolve(source, **options)
        compilation = compile_governance(
            authored.document,
            options["providers"],
            execution=options["execution"],
            unit="fleet",
        )
        authored.check_capabilities(compilation.manifest)
        compilation.write(directory / "compiled" / label)
        write_json(
            directory / "compiled" / label / "source.map.json",
            authored.source_map(compilation.manifest),
        )
        plan = create(workspace, finite=True)
        assert plan["activation"]["status"] == "READY", plan["unsupported"]
        write_json(directory / f"{label}.plan.json", plan)
        LocalApproval().approve(workspace, plan, plan["id"])
        adopted = apply(workspace, plan)
        assert adopted["status"] == "DEPLOYED", adopted
        assert observe(workspace, persist=True)["status"] == "IN_SYNC"
        return plan

    initial = adopt("initial", lock=True)
    fleet = Fleet(workspace.root, workspace=workspace)
    harness, _ = active_harness(workspace)
    ready = [
        fleet.operation(actor, index)
        for index, actor in enumerate(("incident", "deployment", "maintenance"), 1)
    ]
    denied = harness.preflight(
        {**ready[0][0].action, "type": "delete_customer_data"},
        fleet.snapshot(ready[0][0]),
    ).to_dict()
    assert denied["verdict"] == "INFEASIBLE_AT_SNAPSHOT"
    assert "sre.preserve-customer-data" in denied["rule_references"]
    gate = Barrier(3)

    def bid(candidate):
        op = candidate[0]
        snapshot = fleet.snapshot(op)
        assert harness.preflight(op.action, snapshot).verdict == "FEASIBLE_AT_SNAPSHOT"
        gate.wait(10)
        return fleet.runtime.reserve(*candidate)

    with ThreadPoolExecutor(max_workers=3) as clients:
        bids = list(clients.map(bid, ready))
    assert [row["status"] for row in bids].count("RESERVED") == 1
    winner = next(i for i, row in enumerate(bids) if row["status"] == "RESERVED")
    refused = next(i for i, row in enumerate(bids) if row["status"] == "REFUSED")
    choice = fleet.operation(ready[refused][0].action["principal"], 4)
    preferred = ready[refused][0]
    discovered = harness.capabilities(
        Proposal(preferred.action, fleet.snapshot(preferred))
    )
    ranked = harness.compare(
        preferred.action,
        choice[0].action,
        (fleet.snapshot(preferred), fleet.snapshot(choice[0], local=False)),
    )
    assert ranked.verdict == "LEFT_PREFERRED"
    assert fleet.runtime.reserve(*choice)["status"] == "RESERVED"
    fleet.runtime.lose_reply = True
    assert fleet.execute(ready[winner])["status"] == "OUTCOME_UNKNOWN"
    reconciled = fleet.runtime.reconcile(*ready[winner])
    assert reconciled["receipt"]
    assert fleet.execute(choice)["status"] == "COMMITTED"

    ledger = Ledger(directory / "reasoning.sqlite")
    governance = {
        key: initial["declared"][key] for key in ("unit", "digest", "revision")
    }
    operator = View("sandbox", "reviewer", frozenset({"fleet"}), privileged=True)
    ref_writer = Writer("sandbox", "reference", "reference")
    old_hash = digest(raw["tenets"][0])
    preference = make_record(
        claim="preference",
        verdict=ranked.verdict,
        issuer=ref_writer.issuer,
        tenant=operator.tenant,
        owner=preferred.action["principal"],
        plane="reference",
        subject=subject(preferred),
        governance=governance,
        at=fleet.clock.now().isoformat(),
        assurance="FORMAL_REFERENCE",
        summary="Reference preference favored the local option.",
        coverage="COMPLETE",
        support_sets=((support("tenet", "local-during-incident", old_hash),),),
        source={"domain": "kedgespec/judgment/v0.2", "id": ranked.id},
    )
    ledger.append(preference, ref_writer)
    writer = Writer("sandbox", "local_sqlite_aggregate", "provider")
    unavailable = project(
        bids[refused]["judgment"],
        writer,
        subject=subject(preferred),
        governance=governance,
        owner=preferred.action["principal"],
    )
    ledger.append(unavailable, writer)
    explanation = ledger.why_not(preferred.digest, operator)
    assert explanation["grounds"][0]["reason"] == "BUDGET_UNAVAILABLE"

    changed = deepcopy(raw)
    changed["revision"] = "incident-response-2"
    tenet = changed["tenets"][0]
    tenet["avoid"] = tenet.pop("prefer")
    update = adopt("tenet", changed)
    next_pin = Context(
        fleet.clock.now(),
        subject(preferred),
        update["declared"]["digest"],
        frozenset({"reference"}),
        {("tenet", "local-during-incident"): Present(digest(tenet))},
    )
    assert ledger.revalidate(preference["id"], next_pin, operator)["status"] == "STALE"
    mandatory = deepcopy(changed)
    mandatory["revision"] = "incident-response-3"
    mandatory["imports"][0]["inputs"]["limit"] = 6
    policy = adopt("capacity", mandatory, lock=True)
    assignment = policy["changes"]["changes"]
    assert assignment["budgets"]["modified"] == ["disruption"]

    state = observe(workspace, persist=False)
    pointer = state["observed"]["pointer"]
    guidance = workspace.release_dir(pointer["release"]) / GUIDANCE
    guidance.write_text("injected fixture drift\n", encoding="utf-8")
    drift = observe(workspace, persist=True)
    assert drift["status"] == "DRIFT"
    repaired = adopt("reconciled")
    assert repaired["disposition"] == "REPAIR"
    assert repaired["expected_generation"] > initial["expected_generation"]
    clean = create(workspace, include_review=True)
    assert clean["disposition"] == "NO_CHANGES"
    write_json(directory / "clean.plan.json", clean)
    unchanged = apply(workspace, clean)
    assert unchanged["status"] == "NO_CHANGES"
    assert unchanged["generation"] == repaired["expected_generation"] + 1

    result = {
        "status": "PASSED_LOCAL_FLAGSHIP",
        "denied_preflight": denied,
        "final_plan": unchanged,
        "capacity_limit": 6,
        "requests": 3,
        "capacity_refusals": 2,
        "preference": ranked.verdict,
        "capabilities": discovered,
        "why_not": explanation,
        "reconciled_receipt": reconciled["receipt"]["id"],
        "duties": sum(
            row["kind"] == "DUTY_CREATED" for row in fleet.runtime.aggregate_records()
        ),
        "drift": [finding["kind"] for finding in drift["findings"]],
        "repaired": observe(workspace, persist=False)["status"],
    }
    write_json(directory / "demonstration.json", result)
    print(
        "Harness preflight rejected delete_customer_data under sre.preserve-customer-data."
    )
    print(
        "Locked modules deployed. Three agents requested capacity. Two received authoritative refusals."
    )
    print(
        "Protected effects produced two duties. A lost reply resolved through the original receipt."
    )
    print(
        "A tenet edit changed preference support. A budget edit expanded the shared limit to six."
    )
    print(
        "The local deployment reported artifact drift. An approved redeployment restored synchronization."
    )
    print(f"Recovered receipt {result['reconciled_receipt']}")
    print(f"NO_CHANGES  Verified generation {unchanged['generation']} remains active.")
    return result


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() if args.out is None else nullcontext(args.out) as output:
        demo(Path(output))
