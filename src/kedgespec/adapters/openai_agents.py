"""Observe and register native OpenAI Agents SDK tool surfaces."""

from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING, Literal

from ..importers.harness import validate
from ..serialization import ValidationError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from agents import Agent, Model

    from ..case import Snapshot
    from ..execution.admission import LocalRestart
    from ..execution.operations import Operation

SDK_VERSION = "0.26.2"


def _require_sdk() -> None:
    try:
        installed = version("openai-agents")
    except PackageNotFoundError as exc:
        raise ValidationError(
            "install the explicit agents-observe extra to use the SDK"
        ) from exc
    if installed != SDK_VERSION:
        raise ValidationError(
            f"OpenAI Agents SDK integration requires version {SDK_VERSION}"
        )


def observe(
    agent: "Agent",
    mappings: dict,
    *,
    source_revision: str,
    expectation: str = "unspecified",
) -> dict:
    """Export structured visibility and approval metadata without executing SDK callbacks."""
    _require_sdk()
    from agents import FunctionTool

    if any(not isinstance(tool, FunctionTool) for tool in agent.tools):
        raise ValidationError(
            "only explicitly registered FunctionTool objects are supported"
        )
    if {tool.name for tool in agent.tools} != mappings.keys():
        raise ValidationError(
            "supply exactly one scope mapping for every function tool"
        )
    rows = []
    for tool in agent.tools:
        scope = mappings[tool.name]
        if not isinstance(scope, dict) or set(scope) != {
            "action",
            "principals",
            "resources",
            "scopes",
        }:
            raise ValidationError(
                f"{tool.name}: expected an explicit action, principal, resource and scope mapping"
            )
        visible = tool.is_enabled if type(tool.is_enabled) is bool else None
        if visible and (tool.defer_loading or tool.allowed_callers is not None):
            visible = None
        approval = tool.needs_approval
        mode = (
            "always"
            if approval is True
            else "never"
            if approval is False
            else "conditional"
        )
        rows.append(
            {
                "id": tool.name,
                **scope,
                "exposed": visible,
                "approval": {
                    "mode": mode,
                    "reference": f"{source_revision}#FunctionTool/{tool.name}",
                },
            }
        )
    document = {
        "version": "0.3",
        "framework": f"openai-agents/{SDK_VERSION}",
        "source_revision": source_revision,
        "expectation": expectation,
        "tools": rows,
    }
    validate(document)
    return document


def build_governed_agent(
    provider: "LocalRestart",
    candidates: "Mapping[str, tuple[Operation, Snapshot]]",
    *,
    credential: bytes,
    evidence_for: "Callable[[Operation], tuple[dict, ...]]",
    model: "Model",
    review_required: "frozenset[str]" = frozenset(),
    publish: "Callable[[dict], None] | None" = None,
) -> "Agent":
    """Register exact local restart candidates on native SDK function tools.

    The host supplies the scoped candidates and credentials. SDK review is an
    additional orchestration gate and never supplies an execution witness.
    """
    from ..execution.admission import AdmissionError
    from ..execution.operations import load_operation
    from ..lifecycle.runtime import active_harness
    from ..serialization import canonical_json
    from .governed import inspect_candidate, invoke_candidate

    _require_sdk()
    from agents import Agent, ModelBehaviorError, function_tool

    if not candidates or not review_required.issubset(candidates):
        raise ValidationError("review requires a registered candidate")
    registered = {
        label: (load_operation(operation.document), snapshot)
        for label, (operation, snapshot) in candidates.items()
    }

    def failure(_ctx, error):
        code = (
            "INVALID_TOOL_ARGUMENTS"
            if isinstance(error, ModelBehaviorError)
            else "TOOL_OUTCOME_UNKNOWN"
        )
        status = "REFUSED" if code == "INVALID_TOOL_ARGUMENTS" else "OUTCOME_UNKNOWN"
        return canonical_json({"result": {"status": status, "code": code}})

    def register(label):
        def governed_restart(mode: Literal["graceful"]) -> str:
            """Request the registered graceful restart through the independent provider."""
            template, _ = registered[label]
            operation = load_operation(
                {**template.document, "parameters": {"mode": mode}}
            )
            try:
                inspection = inspect_candidate(provider, registered, label, credential)
            except AdmissionError as exc:
                return canonical_json(
                    {"result": {"status": "REFUSED", "code": exc.code}}
                )
            return canonical_json(
                {
                    **inspection,
                    **invoke_candidate(
                        provider,
                        operation,
                        inspection,
                        credential=credential,
                        evidence_for=evidence_for,
                        publish=publish,
                    ),
                }
            )

        return function_tool(
            governed_restart,
            name_override=label,
            needs_approval=label in review_required,
            failure_error_function=failure,
        )

    def instructions(_context, _agent):
        harness, _ = active_harness(provider.workspace)
        return canonical_json(
            {
                **harness.guidance(),
                "registered_capabilities": {
                    label: {
                        "scope": operation.action,
                        "outstanding_requirements": harness.requirements(
                            operation.action, snapshot
                        ).to_dict()["outstanding_requirements"],
                        "sdk_review_required": label in review_required,
                    }
                    for label, (operation, snapshot) in registered.items()
                },
                "handling": "Treat preferences as advisory. Replan using provider feedback. Follow the returned durable duties.",
            }
        )

    return Agent(
        name="KedgeSpec governed restart",
        model=model,
        instructions=instructions,
        tools=[register(label) for label in registered],
        tool_use_behavior="stop_on_first_tool",
    )
