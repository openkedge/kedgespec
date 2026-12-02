"""Read-only checks of the installation and explicitly selected extras."""

import json
import platform
from importlib.metadata import PackageNotFoundError, version
from importlib.resources import files
from pathlib import Path

from .adapters.cedar import CEDAR_VERSION
from .adapters.langgraph import VERSION as LANGGRAPH_VERSION
from .adapters.opa import VERSION as OPA_VERSION
from .adapters.opa import NativeOPA
from .adapters.openai_agents import SDK_VERSION
from .serialization import ValidationError


def authoring_schema() -> dict:
    try:
        resource = files("kedgespec.schemas").joinpath("authoring-v0.8.schema.json")
        return json.loads(resource.read_text(encoding="utf-8"))
    except (ModuleNotFoundError, OSError, ValueError) as exc:
        raise ValidationError(
            "The YAML authoring schema is missing or unreadable. Reinstall KedgeSpec from a complete wheel or source distribution."
        ) from exc


def inspect_installation(integrations: list[str], *, opa_binary: Path | None) -> dict:
    package_checks = {
        "PyYAML": None,
        "jsonschema": None,
        "cedarpy": CEDAR_VERSION,
    }
    if "agents" in integrations:
        package_checks["openai-agents"] = SDK_VERSION
    if "langgraph" in integrations:
        package_checks["langgraph"] = LANGGRAPH_VERSION

    checks = []
    for name, required in package_checks.items():
        try:
            installed = version(name)
        except PackageNotFoundError:
            installed = None
        ready = installed is not None and (required is None or installed == required)
        check = {
            "component": name,
            "status": "READY" if ready else "BLOCKED",
            "installed_version": installed,
            "required_version": required,
        }
        if not ready:
            hint = {
                "openai-agents": "Install the agents extra with python -m pip install '.[agents]'.",
                "langgraph": "Install the langgraph extra with python -m pip install '.[langgraph]'.",
            }
            check["remediation"] = hint.get(
                name,
                "Reinstall the core package with dependencies in a supported virtual environment.",
            )
        checks.append(check)
    try:
        authoring_schema()
        checks.append({"component": "authoring_schema", "status": "READY"})
    except ValidationError as exc:
        checks.append(
            {
                "component": "authoring_schema",
                "status": "BLOCKED",
                "remediation": str(exc),
            }
        )
    if "opa" in integrations:
        try:
            found = NativeOPA(opa_binary).executable
            checks.append(
                {
                    "component": "opa",
                    "status": "READY",
                    "version": OPA_VERSION,
                    "path": str(found),
                }
            )
        except ValidationError as exc:
            checks.append(
                {
                    "component": "opa",
                    "status": "BLOCKED",
                    "required_version": OPA_VERSION,
                    "detail": str(exc),
                    "remediation": f"Install OPA {OPA_VERSION} for your operating system and architecture. Pass --opa-binary or add it to PATH.",
                }
            )
    return {
        "status": "READY"
        if all(row["status"] == "READY" for row in checks)
        else "BLOCKED",
        "python": platform.python_version(),
        "platform": {"system": platform.system(), "architecture": platform.machine()},
        "checks": checks,
    }
