"""Exact structural operation binding for the portable contract profile."""

from __future__ import annotations

import json
import re

from jsonschema import Draft202012Validator

from ..compiler.pipeline import Compilation
from ..serialization import ValidationError, check_json, validate_structure
from .contracts import EC_ARTIFACT
from .portable import DESCRIPTOR
from .profiles import VERSION, identity


def operation(
    compiled: Compilation, *, id: str, expected_version: int, parameters: dict
) -> dict:
    if not compiled.external_compatible:
        raise ValidationError(
            "an externally compatible compilation is required to stage an operation"
        )
    config = compiled.manifest["execution"]["configuration"]
    body = {
        "version": VERSION,
        "id": id,
        "contract": compiled.manifest["execution"]["contract"],
        "action_descriptor": compiled.manifest["execution"]["action_descriptor"],
        "actor": {"principal": config["principal"], "workload": config["workload"]},
        "scope": config["scope"],
        "resource": {**config["resource"], "expected_version": expected_version},
        "parameters": parameters,
        "parameters_digest": identity("action-parameters", parameters),
        "audience": config["audience"],
    }
    return validate_operation(
        compiled, {"digest": identity("governed-operation", body), **body}
    )


def validate_operation(compiled: Compilation, document: dict) -> dict:
    check_json(document)
    validate_structure("governed-operation", document, VERSION)
    if not compiled.external_compatible:
        raise ValidationError("an externally compatible compilation is required")
    config = compiled.manifest["execution"]["configuration"]
    descriptor = json.loads(compiled.artifacts[DESCRIPTOR])
    contract = json.loads(compiled.artifacts[EC_ARTIFACT])
    digest = identity(
        "governed-operation",
        {key: value for key, value in document.items() if key != "digest"},
    )
    actual = document["resource"]
    parameters = document["parameters"]
    if (
        document["digest"] != digest
        or document["parameters_digest"] != identity("action-parameters", parameters)
        or document["contract"] != contract["id"]
        or document["action_descriptor"] != descriptor["id"]
        or document["actor"]
        != {"principal": config["principal"], "workload": config["workload"]}
        or document["scope"] != config["scope"]
        or document["audience"] != config["audience"]
        or {key: actual[key] for key in ("id", "incarnation")} != config["resource"]
        or type(actual["expected_version"]) is not int
        or actual["expected_version"] != config["registered_expected_version"]
    ):
        raise ValidationError(
            "governed operation differs from its exact portable binding"
        )
    error = next(
        Draft202012Validator(descriptor["parameter_schema"]).iter_errors(parameters),
        None,
    )
    if error is not None:
        raise ValidationError(
            f"invalid closed action parameters at {error.json_path}: {error.message}"
        )
    labels = descriptor["parameter_schema"]["properties"]
    if (
        any(
            re.fullmatch(labels[key]["pattern"], parameters[key]) is None
            for key in ("resource_id", "reservation")
        )
        or parameters["resource_id"] != actual["id"]
        or type(parameters["expected_version"]) is not int
        or parameters["expected_version"] != actual["expected_version"]
    ):
        raise ValidationError(
            "SQL parameters must name the exact resource and expected version"
        )
    return document
