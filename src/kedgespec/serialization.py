"""Strict input decoding, structural validation, and canonical JSON identity."""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import datetime
from functools import lru_cache
from importlib.resources import files
from pathlib import Path
from typing import Any, ClassVar

import yaml
from jsonschema import Draft202012Validator, FormatChecker


class ValidationError(ValueError):
    """Invalid document under a versioned KedgeSpec profile."""


class DocumentLoader(yaml.SafeLoader):
    """Safe YAML with explicit mapping and scalar behavior."""

    yaml_implicit_resolvers: ClassVar[dict] = {
        key: [
            (tag, regex)
            for tag, regex in resolvers
            if tag not in {"tag:yaml.org,2002:bool", "tag:yaml.org,2002:timestamp"}
        ]
        for key, resolvers in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str):
                raise ValidationError("mapping keys must be strings")
            if key in result:
                raise ValidationError(f"duplicate mapping key {key!r}")
            result[key] = self.construct_object(value_node, deep=deep)
        return result


DocumentLoader.add_implicit_resolver(
    "tag:yaml.org,2002:bool",
    re.compile(r"^(?:true|True|TRUE|false|False|FALSE)$"),
    list("tTfF"),
)
DocumentLoader.add_implicit_resolver(
    "tag:yaml.org,2002:float",
    re.compile(r"^[+-]?[0-9]+(?:\.[0-9]+)?[eE][+-]?[0-9]+$"),
    list("-+0123456789"),
)


def _check_json(value: Any, ancestors: set[int]) -> None:
    if value is None or type(value) in (bool, int):
        return
    if type(value) is str:
        value.encode("utf-8")  # Reject unpaired surrogates.
        return
    if type(value) is float and math.isfinite(value):
        return
    if type(value) not in (dict, list):
        raise ValidationError("expected a JSON-compatible value with finite numbers")
    if id(value) in ancestors:
        raise ValidationError("recursive YAML aliases are unsupported")
    ancestors.add(id(value))
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str:
                raise ValidationError("mapping keys must be strings")
            key.encode("utf-8")
            _check_json(item, ancestors)
    else:
        for item in value:
            _check_json(item, ancestors)
    ancestors.remove(id(value))


def check_json(value: Any) -> None:
    try:
        _check_json(value, set())
    except (RecursionError, UnicodeError) as exc:
        raise ValidationError(f"invalid JSON-compatible value: {exc}") from exc


def read_document(path: Path) -> Any:
    return decode_document(path.read_bytes(), source=str(path))


def decode_document(content: bytes, *, source: str) -> Any:
    try:
        value = yaml.load(content.decode("utf-8"), Loader=DocumentLoader)
        check_json(value)
        return value
    except (yaml.YAMLError, UnicodeError, RecursionError, ValueError) as exc:
        raise ValidationError(f"{source}: {exc}") from exc


FORMATS = FormatChecker()


@FORMATS.checks("date-time", raises=ValueError)
def _is_date_time(value: Any) -> bool:
    return (
        not isinstance(value, str) or datetime.fromisoformat(value).tzinfo is not None
    )


@lru_cache
def validator(schema: str, version: str = "0.1") -> Draft202012Validator:
    if version not in ("0.1", "0.2", "0.3", "0.4", "0.5", "0.6", "0.7"):
        raise ValidationError(f"unsupported {schema} version {version!r}")
    try:
        resource = files("kedgespec.schemas").joinpath(
            f"{schema}-v{version}.schema.json"
        )
    except ModuleNotFoundError as exc:
        raise ValidationError(
            "The installed schema bundle is missing. Reinstall KedgeSpec from a complete wheel or source distribution."
        ) from exc
    if not resource.is_file():
        raise ValidationError(f"unsupported {schema} version {version!r}")
    document = json.loads(resource.read_text(encoding="utf-8"))
    return Draft202012Validator(document, format_checker=FORMATS)


def validate_structure(schema: str, value: Any, version: str = "0.1") -> None:
    if not isinstance(version, str) or version not in (
        "0.1",
        "0.2",
        "0.3",
        "0.4",
        "0.5",
        "0.6",
        "0.7",
    ):
        raise ValidationError(f"unsupported {schema} version {version!r}")
    error = next(validator(schema, version).iter_errors(value), None)
    if error is not None:
        raise ValidationError(f"{error.json_path}: {error.message}")


def canonical_json(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":")
    )


def digest(value: Any) -> str:
    return bytes_digest(canonical_json(value).encode("utf-8"))


def bytes_digest(value: bytes) -> str:
    return "sha256:" + hashlib.sha256(value).hexdigest()
