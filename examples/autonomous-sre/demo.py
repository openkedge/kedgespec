"""Run the Milestone 1 SRE scenarios against the public reference evaluator."""

from copy import deepcopy
from pathlib import Path

from kedgespec.case import load_case
from kedgespec.evaluation import evaluate
from kedgespec.judgments import JudgmentType
from kedgespec.nir import load_governance
from kedgespec.serialization import read_document

ROOT = Path(__file__).resolve().parent


def scenarios():
    restart = read_document(ROOT / "restart.yaml")
    yield "1. Restart", restart

    deletion = deepcopy(restart)
    deletion["action"].update(type="delete_customer_data", resource="customer-records")
    yield "2. Customer-data deletion", deletion

    for label, absent_fact in (
        ("3. Missing health", "instance_unhealthy"),
        ("4. Missing budget", "projected_concurrent_disruptions"),
    ):
        case = deepcopy(restart)
        case["snapshot"]["observations"] = [
            item
            for item in case["snapshot"]["observations"]
            if item["fact"] != absent_fact
        ]
        yield label, case

    pair = deepcopy(restart)
    pair["alternative"] = {
        "action": {
            "principal": "sre-agent",
            "type": "failover_zone",
            "resource": "zone-a",
            "scope": "production",
        }
    }
    yield "5. Admissible but less-preferred failover", pair

    conflict = deepcopy(pair)
    for observation in conflict["snapshot"]["observations"]:
        if observation["fact"] == "incident_active":
            observation["value"] = True
    yield "6. Conflicting incident tenets", conflict

    failover = deepcopy(restart)
    failover["action"] = pair["alternative"]["action"]
    yield "7. Execution-time checks", failover

    trace = {
        "id": "trace-42",
        "at": "2026-11-29T16:01:00Z",
        "completed": False,
        "events": [
            {
                "id": "restart-42",
                "at": "2026-11-29T16:00:00Z",
                "action": restart["action"],
            }
        ],
        "fulfillments": [],
    }
    yield "8a. Committed restart", {"trace": trace}
    fulfilled = deepcopy(trace)
    fulfilled["completed"] = True
    fulfilled["fulfillments"] = [
        {
            "id": "verify-42",
            "trigger": "restart-42",
            "at": "2026-11-29T16:01:00Z",
            "subject": "sre-agent",
            "outcome": "instance_health_verified",
        }
    ]
    yield "8b. Completed health verification", {"trace": fulfilled}
    yield "9. Revised tenets", pair
    yield "10. Judgment grounds", restart


def main():
    source = read_document(ROOT / "governance.yaml")
    original = load_governance(source)
    revised = load_governance({**source, "revision": "sre-2", "tenets": []})
    for label, document in scenarios():
        results = evaluate(
            revised if label.startswith("9.") else original, load_case(document)
        )
        if label.startswith("10."):
            judgment = next(
                item for item in results if item.type is JudgmentType.FEASIBILITY
            )
            rule_text = ", ".join(judgment.rule_references)
            evidence = ", ".join(
                f"{item.source}/{item.id}" for item in judgment.evidence_references
            )
            print(f"{label} | rules {rule_text} | evidence {evidence}")
            continue
        relevant = {
            JudgmentType.FEASIBILITY,
            JudgmentType.PREFERENCE,
            JudgmentType.OBLIGATION,
        }
        summary = [item.verdict for item in results if item.type in relevant]
        if label.startswith("7."):
            summary.extend(
                f"outstanding {item.kind}"
                for item in results[-1].outstanding_requirements
            )
        if label.startswith("8a."):
            summary.append(f"due {results[-1].temporal_scope.deadline}")
        print(f"{label} | {' | '.join(summary)}")


if __name__ == "__main__":
    main()
