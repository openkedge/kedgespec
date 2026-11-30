"""Exercise native Cedar, the deployed harness, and the complete local lifecycle."""

import argparse
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from kedgespec.case import load_case
from kedgespec.importers import cedar, harness
from kedgespec.importers.consistency import analyze
from kedgespec.lifecycle.apply import apply
from kedgespec.lifecycle.approval import LocalApproval
from kedgespec.lifecycle.plan import create
from kedgespec.lifecycle.runtime import active_harness, authorize, observe
from kedgespec.lifecycle.state import StateStore
from kedgespec.lifecycle.workspace import initialize, write_json
from kedgespec.serialization import read_document

HERE = Path(__file__).resolve().parent
CROSS = HERE.parent / "cross-plane-sre"


def demo(output: Path) -> None:
    workspace = initialize(output / "workspace", environment="sre-lifecycle-demo")
    if StateStore(workspace).read()["generation"]:
        raise ValueError("use a new output directory for the lifecycle demo")
    source = read_document(CROSS / "governance.yaml")
    raw = read_document(CROSS / "case.yaml")
    proposal = load_case(raw).proposal
    assert proposal is not None
    write_json(workspace.path("source"), source)
    approval = LocalApproval()
    judgments = {}

    def deploy(label, plan):
        write_json(output / f"{label}.plan.json", plan)
        approval.approve(workspace, plan, plan["id"])
        result = apply(workspace, plan)
        assert result["status"] == "DEPLOYED", result
        return result

    def gateway(action, revision=None):
        output = authorize(workspace, action, planning_revision=revision)
        decision = output["judgments"][0]
        judgments[decision["id"]] = decision
        return decision["verdict"]

    def preflight(action):
        sdk, deployed = active_harness(workspace)
        for judgment in sdk.assess(action.action, action.snapshot):
            judgments[judgment.id] = judgment.to_dict()
        return deployed["declared"]["revision"]

    initial = create(workspace)
    deployed = deploy("initial", initial)
    revision = preflight(proposal)
    admitted = gateway(proposal)
    prohibited = replace(
        proposal, action={**proposal.action, "type": "delete_customer_data"}
    )
    denied = gateway(prohibited)
    assert (admitted, denied) == ("CEDAR_AUTHORIZED", "CEDAR_DENIED")
    print(
        f"A Initial | {deployed['status']} generation {deployed['generation']} | {admitted} | {denied}"
    )

    tenets = deepcopy(source)
    tenets["revision"] = "cross-plane-sre-fastest-recovery"
    tenets["tenets"][0]["modality"] = "SHOULD_NOT"
    tenets["tenets"][0]["advisory"] = (
        "Prefer the intervention that restores service fastest."
    )
    write_json(workspace.path("source"), tenets)
    discretionary = create(workspace)
    changed = discretionary["changes"]["changes"]
    assert "harness.guidance.txt" in changed["artifacts"]["modified"]
    assert "cedar.policies.cedar" not in changed["artifacts"]["modified"]
    assert (
        discretionary["changes"]["authority"]["relationship"]
        == "SAME_IMMEDIATE_AUTHORIZATION"
    )
    deployed = deploy("tenets", discretionary)
    assert observe(workspace, persist=True)["status"] == "IN_SYNC"
    assert gateway(proposal, revision) == "CEDAR_AUTHORIZED"
    print(
        f"B Tenet update | generation {deployed['generation']} | harness changed | Cedar authorization preserved"
    )

    restricted = deepcopy(tenets)
    restricted["revision"] = "cross-plane-sre-lower-limit"
    restricted["hard_policies"][0]["condition"]["args"][0]["args"][1]["value"] = 2
    write_json(workspace.path("source"), restricted)
    mandatory = create(workspace, witnesses=(raw,))
    assert (
        "h-disruption" in mandatory["changes"]["changes"]["hard_policies"]["modified"]
    )
    assert {"cedar.policies.cedar", "harness.bundle.json"} <= set(
        mandatory["changes"]["changes"]["artifacts"]["modified"]
    )
    deploy("restriction", mandatory)
    tightened = gateway(proposal, revision)
    assert tightened == "CEDAR_DENIED"
    print(
        f"C Hard-policy update | {revision} proposal | current {restricted['revision']} | {tightened}"
    )

    current = StateStore(workspace).read()
    guidance = (
        workspace.release_dir(current["deployed"]["pointer"]["release"])
        / "harness.guidance.txt"
    )
    guidance.write_text("Externally modified advisory guidance.\n", encoding="utf-8")
    refreshed = observe(workspace, persist=True)
    assert any(
        item["kind"] == "ARTIFACT_DRIFT" and item["artifact"] == guidance.name
        for item in refreshed["findings"]
    )
    write_json(output / "drift.json", refreshed)
    restored = deploy("reconciliation", create(workspace))
    assert observe(workspace, persist=True)["status"] == "IN_SYNC"
    print(
        f"D Drift | ARTIFACT_DRIFT {guidance.name} | reviewed reconciliation generation {restored['generation']}"
    )

    left = {**restricted, "revision": "first-plan"}
    right = {**restricted, "revision": "second-plan"}
    write_json(workspace.path("source"), left)
    first = create(workspace)
    write_json(workspace.path("source"), right)
    second = create(workspace)
    assert first["expected_generation"] == second["expected_generation"]
    write_json(workspace.path("source"), left)
    deploy("first", first)
    write_json(workspace.path("source"), right)
    approval.approve(workspace, second, second["id"])
    rejected = apply(workspace, second)
    assert rejected["status"] == "STALE_PLAN"
    print(f"E Stale plan | {rejected['status']} | generation {rejected['generation']}")

    full = read_document(HERE.parent / "autonomous-sre" / "governance.yaml")
    write_json(workspace.path("source"), full)
    blocked = create(workspace)
    write_json(output / "unsupported.plan.json", blocked)
    approval.approve(workspace, blocked, blocked["id"])
    unsupported = apply(workspace, blocked)
    assert (
        unsupported["status"] == "UNSUPPORTED"
        and unsupported["generation"] == rejected["generation"]
    )
    print("F Unsupported | UNSUPPORTED | preparation and activation skipped")

    imported = cedar.read(
        HERE / "existing.cedar", read_document(HERE / "bindings.yaml")
    )
    tools = harness.read(HERE / "structured-tools.yaml")
    consistency = analyze(imported, tools)
    kinds = {(item["kind"], item["assurance"]) for item in consistency["findings"]}
    assert ("AUTHORITY_DRIFT", "POTENTIAL_AUTHORITY_DRIFT") in kinds
    assert ("DISCRETION_LOSS", "POTENTIAL_AUTONOMY_LOSS") in kinds
    write_json(output / "brownfield.json", consistency)
    write_json(
        output / "reasoning.json",
        {
            "judgments": list(judgments.values()),
            "records": StateStore(workspace).records(),
        },
    )
    print(
        f"G Brownfield | {consistency['cases']} cases | POTENTIAL_AUTHORITY_DRIFT | POTENTIAL_AUTONOMY_LOSS"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.out:
        demo(args.out)
    else:
        with TemporaryDirectory() as directory:
            demo(Path(directory))
