"""Observe the registered FunctionTool surface of an explicitly supplied agent."""

from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING

from ..importers.harness import validate
from ..serialization import ValidationError

if TYPE_CHECKING:
    from agents import Agent

SDK_VERSION = "0.26.2"


def observe(
    agent: "Agent",
    mappings: dict,
    *,
    source_revision: str,
    expectation: str = "unspecified",
) -> dict:
    """Export structured visibility and approval metadata without executing SDK callbacks."""
    try:
        installed = version("openai-agents")
    except PackageNotFoundError as exc:
        raise ValidationError(
            "install the explicit agents-observe extra to inspect the SDK"
        ) from exc
    if installed != SDK_VERSION:
        raise ValidationError(
            f"OpenAI Agents SDK observation requires version {SDK_VERSION}"
        )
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
