"""Import advisory tool visibility and explicitly scoped action availability."""

from pathlib import Path

from ..serialization import (
    ValidationError,
    bytes_digest,
    decode_document,
    validate_structure,
)


def read(path: Path) -> dict:
    content = path.read_bytes()
    raw = decode_document(content, source=str(path))
    validate(raw)
    return {
        "version": "0.3",
        "kind": "harness_import",
        "status": "UNAPPROVED_VISIBILITY",
        "provenance": {"source": path.name, "digest": bytes_digest(content)},
        "expectation": raw["expectation"],
        "tools": raw["tools"],
        **{key: raw[key] for key in ("framework", "source_revision") if key in raw},
    }


def validate(raw: dict) -> None:
    validate_structure("harness-import", raw, "0.3")
    tools = raw["tools"]
    if len({entry["id"] for entry in tools}) != len(tools):
        raise ValidationError("structured harness tool IDs must be unique")
    for tool in tools:
        if tool["action"] == "*":
            raise ValidationError("structured tools must identify a concrete action")
        for field in ("principals", "resources", "scopes"):
            values = tool[field]
            if len(values) != len(set(values)) or ("*" in values and len(values) != 1):
                raise ValidationError(
                    f"ambiguous structured tool scope for {tool['id']!r}"
                )
