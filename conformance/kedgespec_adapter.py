"""Translate the portable CORE vectors into the KedgeSpec evaluator API."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime

from kedgespec.case import Case, Observation, Proposal, Snapshot
from kedgespec.evaluation import evaluate
from kedgespec.judgments import JudgmentType, Verdict
from kedgespec.nir import Action, load_governance

NOW = datetime(2026, 1, 1, tzinfo=UTC)
AUTHORIZATION = {
    Verdict.AUTHORIZED: "PERMITTED",
    Verdict.NOT_AUTHORIZED: "DENIED",
    Verdict.UNDETERMINED: "UNKNOWN",
    Verdict.INVALID: "INVALID_EVIDENCE",
}


def pattern(action):
    return {"op": "eq", "args": [
        {"op": "action", "field": "type"}, {"op": "literal", "type": "action_type", "value": action},
    ]}


def governance(declaration, include_tenets=True):
    doc = {"version": "0.2", "revision": "portable-conformance",
           "facts": dict.fromkeys(declaration["facts"], "boolean"),
           "mandates": [], "hard_policies": [], "tenets": [], "obligations": []}
    for rule in declaration["rules"]:
        modality = rule["modality"].replace(" ", "_")
        common = {"id": rule["id"], "modality": modality}
        if "when" in rule:
            common["when"] = {"op": "fact", "name": rule["when"]}
        if modality.startswith("SHOULD"):
            if include_tenets:
                if "advisory" in rule and "prefer" not in rule:
                    doc["tenets"].append({**common, "advisory": rule["advisory"]})
                else:
                    doc["tenets"].append({**common, "prefer": pattern(rule["prefer"]), "over": pattern(rule["over"])})
            continue
        common["selector"] = {"principals": ["operator"], "actions": rule["actions"],
                              "resources": ["*"], "scopes": ["fleet"]}
        if "requirements" in rule:
            common["requirements"] = [
                {"id": r["id"], "kind": "fresh_evidence", "description": "Verify the target health",
                 "payload": {"fact": r["fact"], "subject": "action_resource", "max_age_seconds": r["max_age_seconds"]}}
                for r in rule["requirements"]
            ]
        if modality == "MAY":
            doc["mandates"].append(common)
        else:
            doc["hard_policies"].append({**common, "condition": {"op": "fact", "name": rule["condition"]}})
    return load_governance(doc)


def evaluate_snapshot(inputs):
    def proposal(raw, identity):
        observations = tuple(Observation(fact, fact, value, NOW, resource=raw["resource"])
                             for fact, value in inputs["observations"].items())
        return Proposal(Action(**raw), Snapshot(identity, NOW, observations))

    case = Case(proposal(inputs["candidate"], "left"),
                proposal(inputs["alternative"], "right") if "alternative" in inputs else None,
                version="0.2")
    judgments = evaluate(governance(inputs["declaration"]), case)
    auth = [r for r in judgments if r.type is JudgmentType.AUTHORIZATION]
    result = {"authorization": AUTHORIZATION[auth[0].verdict],
              "justification": sorted(auth[0].rule_references),
              "outstanding_requirements": sorted(r.id for r in auth[0].outstanding_requirements)}
    if len(auth) == 2:
        result["alternative_authorization"] = AUTHORIZATION[auth[1].verdict]
        comparison = next(r for r in judgments if r.type is JudgmentType.PREFERENCE)
        result["preference"] = "UNKNOWN" if comparison.verdict is Verdict.UNDETERMINED else str(comparison.verdict)
    if inputs.get("compare_without_tenets"):
        baseline = evaluate(governance(inputs["declaration"], include_tenets=False), case)
        result["without_tenets"] = AUTHORIZATION[next(r.verdict for r in baseline if r.type is JudgmentType.AUTHORIZATION)]
    return result


def main():
    request = json.load(sys.stdin)
    if request["protocol"] != "acac-conformance/1":
        raise ValueError("Unrecognized conformance protocol")
    if request["profile"] == "CORE" and request["input"]["scenario"] == "snapshot":
        response = {"status": "OK", "observed": evaluate_snapshot(request["input"])}
    else:
        response = {"status": "UNSUPPORTED", "reason": "This adapter translates the portable CORE profile"}
    print(json.dumps(response))


if __name__ == "__main__":
    main()
