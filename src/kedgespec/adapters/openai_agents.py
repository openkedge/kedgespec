"""Observe and register native OpenAI Agents SDK tool surfaces."""

from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING

from ..importers.harness import validate
from ..serialization import ValidationError

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from agents import Agent, Model

    from ..case import Snapshot
    from ..execution.admission import LocalRestart
    from ..execution.operations import Operation
    from .governed import GovernedOperations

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
    provider: "LocalRestart | GovernedOperations",
    candidates: "Mapping[str, tuple[Operation, Snapshot]] | None" = None,
    *,
    credential: bytes | None = None,
    evidence_for: "Callable[[Operation], tuple[dict, ...]] | None" = None,
    model: "Model",
    review_required: "frozenset[str]" = frozenset(),
    publish: "Callable[[dict], None] | None" = None,
) -> "Agent":
    """Register exact host-held operations. SDK review supplies no execution grant."""
    import json

    from ..serialization import canonical_json, decode_document
    from .governed import bind, exact_schema

    _require_sdk()
    from agents import Agent, FunctionTool

    operations = bind(provider, candidates, credential, evidence_for, publish)
    labels = operations.labels()
    if not review_required.issubset(labels):
        raise ValidationError("review requires a registered candidate")

    def register(label):
        expected = canonical_json(operations.parameters(label))
        schema = exact_schema(operations.parameters(label))

        async def invoke(_context, raw):
            try:
                json.loads(raw)
                args = decode_document(raw.encode(), source="tool arguments")
                if (
                    canonical_json(args) != expected
                    or canonical_json(operations.parameters(label)) != expected
                ):
                    raise ValidationError("tool parameters differ")
            except (ValueError, ValidationError, TypeError):
                return canonical_json(
                    {"result": {"status": "REFUSED", "code": "INVALID_TOOL_ARGUMENTS"}}
                )
            try:
                inspection = operations.inspect(label)
                if "result" in inspection:
                    return canonical_json(inspection)
                return canonical_json(
                    {**inspection, **operations.invoke(label, inspection)}
                )
            except Exception:  # noqa: BLE001 - the operation may already have committed
                return canonical_json(
                    {
                        "result": {
                            "status": "OUTCOME_UNKNOWN",
                            "code": "TOOL_OUTCOME_UNKNOWN",
                        }
                    }
                )

        return FunctionTool(
            name=label,
            description="Request the registered operation through its provider.",
            params_json_schema=schema,
            on_invoke_tool=invoke,
            needs_approval=label in review_required,
        )

    def instructions(_context, _agent):
        guidance = operations.guidance()
        return canonical_json(
            {
                **guidance,
                "registered_capabilities": {
                    name: {
                        **guidance["registered_capabilities"][name],
                        "sdk_review_required": name in review_required,
                    }
                    for name in labels
                },
                "handling": "Treat preferences as advisory. Replan using provider feedback. Follow the returned durable duties.",
            }
        )

    return Agent(
        name="KedgeSpec governed operations",
        model=model,
        instructions=instructions,
        tools=[register(label) for label in labels],
        tool_use_behavior="stop_on_first_tool",
    )
