"""Run the same restart declaration through the real SDK and LangGraph locally."""

import json
import runpy
from argparse import ArgumentParser
from contextlib import nullcontext
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from agents import Model, ModelResponse, RunConfig, Runner, Usage
from openai.types.responses import ResponseFunctionToolCall

from kedgespec.adapters.langgraph import build_graph
from kedgespec.adapters.openai_agents import build_governed_agent
from kedgespec.execution.evidence import attest
from kedgespec.execution.operations import restart
from kedgespec.lifecycle.workspace import initialize, write_json
from kedgespec.serialization import read_document

HERE = Path(__file__).resolve().parent
BaseFleet = runpy.run_path(str(HERE.parent / "multi-agent-governance" / "demo.py"))[
    "Fleet"
]


class Fleet(BaseFleet):
    def __init__(self, directory):
        super().__init__(directory, workspace=initialize(directory, execution=True))
        self.source = read_document(HERE / "governance.json")
        self.initial_plan = self.install(self.source)

    def candidate(self, number, *, actor="incident", local=True, id=None):
        operation = restart(
            self.runtime.current_contract(),
            id=id or f"{actor}-{number}",
            principal=actor,
            workload=self.workload(actor),
            resource=f"instance-{number}",
            incarnation="fleet-1",
            state_version=0,
            scope="fleet",
        )
        return operation, self.snapshot(operation, local=local)

    def health(self, operation):
        now = self.clock.now()
        return (
            attest(
                operation,
                "health",
                self.issuer,
                value=True,
                observed_at=now,
                expires_at=now + timedelta(seconds=60),
            ),
        )


class ScriptedModel(Model):
    """Public SDK Model interface. The only generated item is a tool selection."""

    def __init__(self, name, arguments):
        self.name = name
        self.arguments = arguments
        self.instructions = None

    async def get_response(self, system_instructions, *_args, **_kwargs):
        self.instructions = json.loads(system_instructions)
        return ModelResponse(
            output=[
                ResponseFunctionToolCall(
                    type="function_call",
                    name=self.name,
                    arguments=json.dumps(self.arguments),
                    call_id=f"call_{uuid4().hex}",
                    status="completed",
                )
            ],
            usage=Usage(),
            response_id=None,
        )

    async def stream_response(self, *_args, **_kwargs):
        raise RuntimeError("This fixture invokes the synchronous Runner interface")


def sdk_run(
    fleet,
    candidates,
    name,
    *,
    actor="incident",
    mode="graceful",
    evidence=True,
    review=(),
    records=None,
):
    model = ScriptedModel(name, {"mode": mode})
    agent = build_governed_agent(
        fleet.runtime,
        candidates,
        credential=fleet.credentials[actor],
        evidence_for=fleet.health if evidence else lambda _: (),
        review_required=frozenset(review),
        model=model,
        publish=records.append if records is not None else None,
    )
    result = Runner.run_sync(
        agent,
        "Select a registered fixture tool.",
        max_turns=2,
        run_config=RunConfig(tracing_disabled=True),
    )
    assert "delegation" in model.instructions and "tenets" in model.instructions
    assert name in model.instructions["registered_capabilities"]
    if result.interruptions:
        return {
            "result": {"status": "REFUSED", "code": "SDK_APPROVAL_OUTSTANDING"},
            "pending": [item.raw_item.name for item in result.interruptions],
        }
    return json.loads(result.final_output)


def compact(result):
    summary = {
        key: result["result"][key]
        for key in ("status", "code")
        if key in result["result"]
    }
    if obligations := result.get("obligations"):
        summary["duty_count"] = len(obligations)
    return summary


def compare_frameworks(directory):
    graph_fleet = Fleet(directory / "graph")
    sdk_fleet = Fleet(directory / "sdk")
    output = {}
    footprints = {}
    for name, fleet in (("langgraph", graph_fleet), ("openai-agents", sdk_fleet)):
        candidates = {
            "preferred": fleet.candidate(1),
            "alternate": fleet.candidate(4, local=False),
            "blocked": fleet.candidate(10),
        }
        records = []
        if name == "langgraph":
            graph = build_graph(
                fleet.runtime,
                candidates,
                credential=fleet.credentials["incident"],
                evidence_for=fleet.health,
                publish=records.append,
            )

            def call(choice, graph=graph):
                return graph.invoke({"choice": choice})
        else:

            def call(choice, fleet=fleet, candidates=candidates, records=records):
                return sdk_run(fleet, candidates, choice, records=records)

        denied = call("blocked")
        permitted = call("alternate")
        comparison = next(
            p
            for p in permitted["preference"]["pairs"]
            if (p["left"], p["right"]) == ("alternate", "preferred")
        )
        effect = fleet.runtime.target.resource("instance-4")
        assert denied["result"]["code"] == "RESERVATION_INELIGIBLE", denied
        assert permitted["result"]["status"] == "COMMITTED", permitted
        assert (
            comparison["verdict"] == "RIGHT_PREFERRED" and effect["restart_count"] == 1
        )
        outcomes = {item["event"]: item for item in records if "event" in item}
        for event in (
            "OPERATION_PROPOSED",
            "OPERATION_BOUND",
            "EVIDENCE_AUTHENTICATED",
            "MANDATORY_AUTHORIZATION_EVALUATED",
            "ADMISSION_PERMITTED",
            "EFFECT_COMMITTED",
        ):
            assert event in outcomes, event
        assert any(item.get("kind") == "DUTY_CREATED" for item in records)
        write_json(directory / f"{name}-reasoning.json", records)
        output[name] = {
            "denied": compact(denied),
            "less_preferred": compact(permitted),
            "preference": comparison["verdict"],
            "restart_count": effect["restart_count"],
            "decision_chain": list(outcomes),
            "source_revision": permitted["discovery"]["revision"],
            "native_authorization": outcomes["MANDATORY_AUTHORIZATION_EVALUATED"][
                "explanation"
            ]["judgment"]["verdict"],
            "requirements": [
                req["kind"]
                for req in permitted["requirements"]["outstanding_requirements"]
            ],
        }
        footprints[name] = (
            permitted["requirements"]["outstanding_requirements"],
            outcomes["MANDATORY_AUTHORIZATION_EVALUATED"]["explanation"]["judgment"][
                "verdict"
            ],
            outcomes["MANDATORY_AUTHORIZATION_EVALUATED"]["rules"],
            permitted["discovery"]["digest"],
        )
    assert footprints["langgraph"] == footprints["openai-agents"]
    return output


def sdk_scenarios(directory):
    fleet = Fleet(directory / "sdk-scenarios")
    op1 = fleet.candidate(1)
    op2 = fleet.candidate(2, actor="deployment")
    op4 = fleet.candidate(4, actor="deployment", local=False)
    op5 = fleet.candidate(5)
    op6 = fleet.candidate(6, actor="maintenance")
    op7 = fleet.candidate(7, actor="maintenance")
    op8 = fleet.candidate(8, actor="maintenance")

    committed = sdk_run(fleet, {"urgent": op1}, "urgent")
    assert committed["result"]["status"] == "COMMITTED", committed
    replay = sdk_run(fleet, {"urgent": op1}, "urgent")
    assert replay["result"]["status"] == "REPLAYED", replay
    assert replay["result"]["receipt"] == committed["result"]["receipt"]
    assert fleet.runtime.target.resource("instance-1")["restart_count"] == 1

    unavailable = sdk_run(fleet, {"large": op2}, "large", actor="deployment")
    assert unavailable["result"]["code"] == "CAPACITY_EXHAUSTED", unavailable
    replanned = sdk_run(fleet, {"smaller": op4}, "smaller", actor="deployment")
    assert replanned["result"]["status"] == "COMMITTED", replanned

    missing_evidence = sdk_run(
        fleet, {"restart": op6}, "restart", actor="maintenance", evidence=False
    )
    assert missing_evidence["result"]["code"] == "EVIDENCE_MISSING", missing_evidence
    missing_approval = sdk_run(
        fleet, {"review": op7}, "review", actor="maintenance", review=("review",)
    )
    assert missing_approval["result"]["code"] == "SDK_APPROVAL_OUTSTANDING", (
        missing_approval
    )
    wrong_parameter = sdk_run(fleet, {"restart": op5}, "restart", mode="unsupported")
    assert wrong_parameter["result"]["code"] == "INVALID_TOOL_ARGUMENTS", (
        wrong_parameter
    )
    for number in (2, 5, 6, 7):
        assert fleet.runtime.target.resource(f"instance-{number}")["restart_count"] == 0

    # The same original operation can now commit with independently verified evidence.
    fleet.runtime.lose_reply = True
    lost = sdk_run(fleet, {"restart": op6}, "restart", actor="maintenance")
    assert lost["result"]["status"] == "OUTCOME_UNKNOWN", lost
    repeated = sdk_run(fleet, {"restart": op6}, "restart", actor="maintenance")
    assert repeated["result"]["status"] == "REPLAYED", compact(repeated)
    credential = fleet.credentials["maintenance"]
    binding = fleet.runtime.prepare(op6[0], credential)["binding"]
    reconciliation = fleet.runtime.reconcile(op6[0], binding, credential)
    assert reconciliation["status"] == "RECONCILED" and reconciliation["receipt"], (
        reconciliation
    )
    assert repeated["result"]["receipt"] == reconciliation["receipt"]
    assert fleet.runtime.target.resource("instance-6")["restart_count"] == 1

    prior_binding = fleet.runtime.prepare(op8[0], credential)["binding"]
    original = fleet.runtime.current_contract()["governance"]["enforcement_digest"]
    revision = deepcopy(fleet.source)
    revision["revision"] = "interoperable-fleet-2"
    revision["hard_policies"][0]["selector"]["resources"].append("instance-8")
    plan = fleet.install(revision)
    changed = fleet.runtime.current_contract()["governance"]["enforcement_digest"]
    assert original != changed and prior_binding
    stale = sdk_run(fleet, {"stale": op8}, "stale", actor="maintenance")
    assert stale["result"]["code"] == "STALE_EXECUTION_CONTRACT", stale
    assert fleet.runtime.target.resource("instance-8")["restart_count"] == 0

    revised_candidates = {
        "revised": fleet.candidate(8, actor="maintenance", id="maintenance-8-revised")
    }
    graph = build_graph(
        fleet.runtime,
        revised_candidates,
        credential=credential,
        evidence_for=fleet.health,
    )
    graph_after = graph.invoke({"choice": "revised"})
    sdk_after = sdk_run(fleet, revised_candidates, "revised", actor="maintenance")
    for result in (graph_after, sdk_after):
        assert result["discovery"]["revision"] == revision["revision"]
        assert result["discovery"]["hard_policies"] == ["protected-console"]
        assert result["result"]["code"] == "RESERVATION_INELIGIBLE"
    initial_artifacts = {
        row["name"]: row["digest"]
        for row in fleet.initial_plan["manifest"]["artifacts"]
    }
    changed_artifacts = sorted(
        row["name"]
        for row in plan["manifest"]["artifacts"]
        if initial_artifacts.get(row["name"]) != row["digest"]
    )
    assert "harness.bundle.json" in changed_artifacts

    unsupported = deepcopy(revision)
    unsupported["revision"] = "unsupported-approval"
    unsupported["mandates"][0]["requirements"].append(
        {
            "id": "external-approval",
            "kind": "approval",
            "payload": {
                "approval_type": "restart",
                "authority": "incident-supervisor",
                "binding": "exact_action",
            },
        }
    )
    coverage = fleet.plan(unsupported)
    assert coverage["activation"]["status"] != "READY"
    assert any(
        row["code"] == "EXECUTION_REQUIREMENT_UNSUPPORTED"
        for row in coverage["unsupported"]
    )
    return {
        "committed": compact(committed),
        "duplicate": compact(replay),
        "budget": compact(unavailable),
        "replanned": compact(replanned),
        "missing_evidence": compact(missing_evidence),
        "missing_sdk_approval": compact(missing_approval),
        "wrong_parameter": compact(wrong_parameter),
        "lost_reply": compact(lost),
        "unknown_retry": compact(repeated),
        "reconciliation": compact({"result": reconciliation}),
        "stale_governance": compact(stale),
        "unsupported_approval": coverage["activation"]["status"],
        "regenerated": {"plan": plan["id"], "before": original, "after": changed},
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() if args.out is None else nullcontext(args.out) as output:
        directory = Path(output)
        result = {
            "frameworks": compare_frameworks(directory),
            "sdk_scenarios": sdk_scenarios(directory),
        }
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
