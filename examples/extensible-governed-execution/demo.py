"""Exercise one registered configuration action, using disposable local data."""

import argparse
import json
from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
from secrets import token_bytes
from tempfile import TemporaryDirectory

from provider import PROVIDER, ConfigurationProvider, install_registry, registration

from kedgespec.execution.extension import registration_pin
from kedgespec.language import resolve
from kedgespec.serialization import ValidationError, bytes_digest, read_document

HERE = Path(__file__).resolve().parent


def setup(path):
    document = resolve(HERE / "governance.yaml").document
    projections = read_document(HERE.parent / "cross-plane-sre" / "providers.yaml")
    record = registration(bytes_digest((HERE / "qualification.json").read_bytes()))
    registry = install_registry(record, {registration_pin(*record[1:])})
    provider = ConfigurationProvider(path, registry, projections)
    principal, approver = token_bytes(32), token_bytes(32)
    provider.target.enroll("developer", "local-fixture", principal)
    provider.enroll_approver("change-owner", "sandbox", approver)
    for target in ("test-config", "protected-config"):
        provider.seed(target)
    return document, provider, principal, approver


def operation(
    provider, identifier, *, value="test-only", resource="test-config", version=0
):
    return provider.construct(
        id=identifier,
        principal="developer",
        workload="local-fixture",
        scope="sandbox",
        resource=resource,
        incarnation="test-incarnation",
        state_version=version,
        parameters={"value": value},
    )


def native_invoke(host_call, *, framework):
    """Actual framework execution. The agent receives only the bound tool and its result."""
    if framework == "langgraph":
        from typing import TypedDict

        from langgraph.graph import END, START, StateGraph

        class State(TypedDict):
            result: dict

        graph = StateGraph(State)
        graph.add_node("invoke_registered", lambda _: {"result": host_call()})
        graph.add_edge(START, "invoke_registered")
        graph.add_edge("invoke_registered", END)
        return graph.compile().invoke({"result": {}})["result"]

    import runpy

    from agents import Agent, RunConfig, Runner, function_tool

    @function_tool
    def apply_reviewed_change() -> str:
        """Request the scoped configuration change held by the fixture host."""
        return json.dumps(host_call())

    model = runpy.run_path(
        str(HERE.parent / "interoperable-agent-governance" / "demo.py")
    )["ScriptedModel"]("apply_reviewed_change", {})
    agent = Agent(
        name="registered configuration",
        model=model,
        instructions="{}",
        tools=[apply_reviewed_change],
        tool_use_behavior="stop_on_first_tool",
    )
    result = Runner.run_sync(
        agent,
        "Choose the registered tool.",
        run_config=RunConfig(tracing_disabled=True),
        max_turns=2,
    )
    return json.loads(result.final_output)


def demo(path, *, frameworks=False):
    source, provider, actor, approver = setup(path / "configuration.sqlite")
    unsupported = deepcopy(source)
    unsupported["mandates"][0]["requirements"][0]["payload"]["authority"] = (
        "unregistered-owner"
    )
    try:
        provider.plan(unsupported)
    except ValidationError as exc:
        gap = str(exc)
    else:
        raise AssertionError("incompatible configuration was deployable")
    plan = provider.plan(source)
    provider.activate(source, plan["id"])
    op = operation(provider, "one-change")
    pending = provider.invoke(op, actor)
    assert pending["code"] == "APPROVAL_OUTSTANDING", pending
    grant = provider.decide(pending["requests"][0], op, approver)
    substitution = operation(provider, "substituted", value="another-value")
    rejected = provider.invoke(substitution, actor, grants=(grant["id"],))
    assert rejected["code"] == "APPROVAL_BINDING_MISMATCH", rejected
    protected = operation(provider, "protected", resource="protected-config")
    request = provider.request_approvals(protected, actor)[0]
    protected_grant = provider.decide(request, protected, approver)
    denied = provider.invoke(protected, actor, grants=(protected_grant["id"],))
    assert denied["code"] == "CURRENT_MANDATORY_DENIED", denied

    def lost():
        raise OSError("disposable fixture withheld the acknowledgment")

    provider.acknowledge = lost
    unknown = provider.invoke(op, actor, grants=(grant["id"],))
    assert unknown["code"] == "COMMIT_ACK_UNKNOWN", unknown
    restarted = ConfigurationProvider(
        provider.target.path, provider.registry, provider.projections
    )
    historical = restarted.reconcile(op, actor)
    assert (
        historical["phase"] == "HISTORICAL_RESULT"
        and len(historical["obligations"]) == 1
    )
    native = {}
    if frameworks:
        for version, name in enumerate(("langgraph", "openai-agents"), 1):
            candidate = operation(restarted, name, version=version)
            pending_native = native_invoke(
                lambda candidate=candidate: restarted.invoke(candidate, actor),
                framework=name,
            )
            assert pending_native["code"] == "APPROVAL_OUTSTANDING"
            reviewed = restarted.decide(
                pending_native["requests"][0], candidate, approver
            )
            native[name] = native_invoke(
                lambda candidate=candidate, reviewed=reviewed: restarted.invoke(
                    candidate, actor, grants=(reviewed["id"],)
                ),
                framework=name,
            )
            assert native[name]["phase"] == "EFFECT_COMMITTED", native
    with restarted.target.transaction() as db:
        resource = dict(
            db.execute(
                "SELECT * FROM config_resource WHERE id='test-config'"
            ).fetchone()
        )
    assert resource["version"] == 1 + len(native)
    journal = restarted.journal()
    (path / "configuration-reasoning.json").write_text(
        json.dumps({"records": journal}, indent=2)
    )
    return {
        "provider": PROVIDER,
        "capabilities": restarted.registry.capabilities(),
        "activated": plan,
        "unsupported": gap,
        "missing_approval": pending["phase"],
        "substitution": rejected["code"],
        "approved_but_forbidden": denied["code"],
        "lost_ack": unknown["phase"],
        "reconciled": historical,
        "frameworks": native,
        "resource": resource,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--frameworks", action="store_true")
    args = parser.parse_args()
    if args.out:
        args.out.mkdir(exist_ok=False, parents=True, mode=0o700)
    with TemporaryDirectory() if args.out is None else nullcontext(args.out) as root:
        print(json.dumps(demo(Path(root), frameworks=args.frameworks), indent=2))
