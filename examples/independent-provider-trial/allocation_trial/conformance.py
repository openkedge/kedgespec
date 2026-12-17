"""Run against an installed provider package in a fresh disposable directory."""

import asyncio
import json
from pathlib import Path
from secrets import token_bytes
from tempfile import TemporaryDirectory

from kedgespec.adapters.langgraph import build_graph
from kedgespec.adapters.openai_agents import build_governed_agent
from kedgespec.sdk import Harness
from kedgespec.serialization import ValidationError

from . import provider, registration
from .adapter import AllocationOperations


def exercise(root, framework):
    records = registration.review(True)
    registry = registration.register(
        records, records["pin"], records["qualification"]["composition"]["id"]
    )
    compiled = registry.compile(
        registration.PROVIDER,
        "trial",
        registration.read("composition-governance"),
        registration.read("projections"),
    )
    compiled.compilation.write(root / "compiled")
    harness = Harness.from_file(root / "compiled/harness.bundle.json")
    actor = "scheduler-a"
    workload = "trial://scheduler-a"
    secret = token_bytes(32)
    target = provider.Target(root / "target.sqlite")
    target.initialize(
        {
            actor: (workload, secret),
            "scheduler-b": ("trial://scheduler-b", token_bytes(32)),
        }
    )
    target.activate(compiled)
    witness = provider.Witness(
        "pool-observer", "live-pool-observation", token_bytes(32)
    )
    recovery = provider.Witness(
        "job-completion-verifier", "verified-job-completion", token_bytes(32)
    )
    observer = provider.FixtureObserver(target, witness, recovery)
    application = provider.AllocationProvider(
        target, compiled, harness, token_bytes(32), witness, recovery
    )

    def candidate(units):
        state = observer.state("standard")
        return compiled.operation(
            id=f"request-{units}",
            principal=actor,
            workload=workload,
            resource="standard",
            incarnation=state["incarnation"],
            state_version=state["version"],
            scope="trial",
            parameters={
                "units": units,
                "authority_epoch": observer.authority_epoch(actor),
            },
        ), secret

    try:
        candidate(True)
    except ValidationError:
        pass
    else:
        raise AssertionError("boolean quantity accepted")

    class DropFirstReply(AllocationOperations):
        committed = None

        def invoke(self, label, inspection):
            response = super().invoke(label, inspection)
            if self.committed is None and response["result"]["status"] == "COMMITTED":
                self.committed = response
                raise TimeoutError("fixture lost the response after commit")
            return response

    adapter = DropFirstReply(
        application, observer, {"small": candidate(2), "over_limit": candidate(5)}
    )
    if framework == "langgraph":
        graph = build_graph(adapter)

        def call(label):
            return graph.invoke({"choice": label})
    else:
        agent = build_governed_agent(adapter, model="scripted")
        tools = {tool.name: tool for tool in agent.tools}

        def invoke(label, parameters):
            return json.loads(
                asyncio.run(tools[label].on_invoke_tool(None, json.dumps(parameters)))
            )

        def call(label):
            return invoke(label, adapter.parameters(label))

        assert (
            invoke("small", {"units": True})["result"]["code"]
            == "INVALID_TOOL_ARGUMENTS"
        )
        assert (
            invoke("small", {"units": 3})["result"]["code"] == "INVALID_TOOL_ARGUMENTS"
        )
    assert call("over_limit")["result"]["code"] == "NATIVE_CEDAR_DENIED"
    lost = call("small")
    assert lost["result"]["status"] == "OUTCOME_UNKNOWN"
    first = adapter.committed
    assert first["result"]["status"] == "COMMITTED" and len(first["obligations"]) == 1
    original = adapter.lookup("small")
    assert original == {
        "status": "HISTORICAL_RESULT",
        "receipt": first["result"]["receipt"],
    }
    replay = call("small")
    assert (
        replay["result"] == original and replay["obligations"] == first["obligations"]
    )
    observed = observer.inspect()
    assert len(observed["allocations"]) == len(observed["duties"]) == 1
    assert observed["pools"]["standard"]["used"] == 2
    try:
        registration.register(records, records["pin"], "sha256:" + "0" * 64).compile(
            registration.PROVIDER,
            "trial",
            registration.read("composition-governance"),
            registration.read("projections"),
        )
    except ValidationError:
        pass
    else:
        raise AssertionError("unreviewed composition accepted")
    return records["pin"]


def main():
    if not __debug__:
        raise RuntimeError("conformance assertions must be enabled")
    with TemporaryDirectory() as temp:
        pins = [exercise(Path(temp) / name, name) for name in ("langgraph", "agents")]
        assert pins[0] == pins[1]
        print(
            json.dumps(
                {
                    "provider": registration.PROVIDER,
                    "pin": pins[0],
                    "profile": "registered-local-atomic/0.1",
                    "passed": [
                        "parameters",
                        "denial",
                        "commit",
                        "original_receipt",
                        "lost_reply",
                        "single_duty",
                        "unsupported_composition",
                        "langgraph",
                        "agents",
                    ],
                }
            )
        )


if __name__ == "__main__":
    main()
