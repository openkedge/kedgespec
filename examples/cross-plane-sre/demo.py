"""Run real Cedar and harness judgments from one compiled SRE declaration."""

import argparse
import json
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from kedgespec.adapters.cedar import CedarAdapter
from kedgespec.case import load_case
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.compiler.planning import transition
from kedgespec.judgments import Verdict
from kedgespec.sdk import Harness
from kedgespec.serialization import read_document

ROOT = Path(__file__).resolve().parent


def demo(output: Path) -> None:
    source = read_document(ROOT / "governance.yaml")
    providers = read_document(ROOT / "providers.yaml")
    raw_case = read_document(ROOT / "case.yaml")
    case = load_case(raw_case).proposal
    assert case is not None
    compiled = compile_governance(source, providers)
    assert compiled.ready, compiled.manifest["unsupported"]
    compiled.write(output / "compiled")
    harness = Harness.from_file(output / "compiled" / "harness.bundle.json")
    cedar = CedarAdapter.from_directory(
        output / "compiled", expected_source_digest=compiled.spec.digest
    )

    restart = replace(
        case,
        action={**case.action, "type": "restart_instance", "resource": "instance-42"},
    )
    deletion = replace(case, action={**case.action, "type": "delete_customer_data"})
    preference = harness.compare(restart.action, case.action, case.snapshot)
    evidence, authorization, requirements, preflight = harness.assess(
        case.action, case.snapshot
    )
    allowed = cedar.authorize(case)
    denied = cedar.authorize(deletion)
    rationale = harness.report_rationale(
        case,
        "Use zone failover after the customer-data action was denied.",
        (denied, preference),
    )
    missing = replace(
        case,
        snapshot=replace(
            case.snapshot,
            observations=tuple(
                item for item in case.snapshot.observations if item.fact != "unhealthy"
            ),
        ),
    )
    rejected = cedar.authorize(missing)
    actual = (
        evidence.verdict,
        preference.verdict,
        preflight.verdict,
        allowed.verdict,
        denied.verdict,
        rationale.verdict,
        rejected.verdict,
    )
    assert actual == (
        Verdict.VALID,
        Verdict.LEFT_PREFERRED,
        Verdict.FEASIBLE,
        Verdict.CEDAR_AUTHORIZED,
        Verdict.CEDAR_DENIED,
        Verdict.RATIONALE_REPORTED,
        Verdict.EXECUTION_REJECTED,
    ), actual

    comparison = harness.compare_candidates({"restart": restart, "failover": case})
    all_judgments = {item["id"]: item for item in comparison["judgments"]}
    all_judgments.update(
        {
            item.id: item.to_dict()
            for item in (
                evidence,
                preference,
                authorization,
                requirements,
                preflight,
                allowed,
                denied,
                rationale,
                rejected,
            )
        }
    )
    (output / "reasoning.json").write_text(
        json.dumps({"judgments": list(all_judgments.values())}, indent=2) + "\n"
    )

    no_tenets = {**source, "revision": "cross-plane-sre-2", "tenets": []}
    changed_tenets = compile_governance(no_tenets, providers)
    assert (
        compiled.artifacts["cedar.policies.cedar"]
        == changed_tenets.artifacts["cedar.policies.cedar"]
    )
    assert (
        compiled.artifacts["harness.guidance.txt"]
        != changed_tenets.artifacts["harness.guidance.txt"]
    )

    tighter = deepcopy(no_tenets)
    tighter["revision"] = "cross-plane-sre-3"
    tighter["hard_policies"][0]["condition"]["args"][0]["args"][1]["value"] = 2
    tightened = compile_governance(tighter, providers)
    tightened.write(output / "hard-change")
    revised = CedarAdapter.from_directory(output / "hard-change").authorize(case)
    revised_harness = Harness.from_file(output / "hard-change" / "harness.bundle.json")
    assert revised.verdict is Verdict.CEDAR_DENIED
    assert (
        revised_harness.preflight(case.action, case.snapshot).verdict
        is Verdict.INFEASIBLE
    )

    report = transition(source, tighter, providers, witnesses=(raw_case,))
    (output / "plan.json").write_text(json.dumps(report, indent=2) + "\n")

    full = read_document(ROOT.parent / "autonomous-sre" / "governance.yaml")
    negative = compile_governance(full, providers)
    negative.write(output / "full-sre-analysis")
    assert not negative.ready
    assert any(
        item["capability"] == "coordinated_additive_budgets" and item["gap"]
        for item in negative.manifest["assignments"]
    )
    assert any(
        item["capability"] == "durable_obligation_tracking" and item["gap"]
        for item in negative.manifest["assignments"]
    )

    for label, item in zip(
        (
            "J1 Evidence",
            "J2 Preference",
            "J3 Preflight",
            "J4 Native Cedar allow",
            "J5 Native Cedar deny",
            "J6 Agent rationale",
            "J7 Missing mandatory fact",
        ),
        (evidence, preference, preflight, allowed, denied, rationale, rejected),
        strict=True,
    ):
        rules = ", ".join(item.rule_references) or "(none)"
        print(f"{label} | {item.verdict} | {item.plane} | {rules}")
    print(f"Shared evidence | {preflight.context_references[0].digest}")
    print(
        "Tenet-only revision | Cedar policy bytes unchanged | harness guidance changed"
    )
    print(
        f"Hard-policy revision | {revised.verdict} | {report['authority']['witnesses'][0]['direction']} witness"
    )
    print(
        f"Full SRE | {negative.manifest['deployment_status']} | coordination and durable duties uncovered"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        type=Path,
        help="directory for compiled artifacts, reasoning.json and plan.json",
    )
    args = parser.parse_args()
    if args.out:
        demo(args.out)
    else:
        with TemporaryDirectory() as directory:
            demo(Path(directory))
