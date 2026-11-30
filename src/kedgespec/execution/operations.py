"""Canonical content-bound operations for the closed restart action."""

from copy import deepcopy
from dataclasses import dataclass

from ..nir import Action
from ..serialization import ValidationError, check_json, validate_structure
from .contracts import ACTION, VERSION, identity, verify_contract


@dataclass(frozen=True)
class Operation:
    document: dict

    @property
    def id(self) -> str:
        return self.document["id"]

    @property
    def digest(self) -> str:
        return self.document["digest"]

    @property
    def action(self) -> Action:
        return Action(
            principal=self.document["actor"]["principal"],
            type=self.document["action"]["type"],
            resource=self.document["resource"]["id"],
            scope=self.document["scope"],
        )


def load_operation(document: dict) -> Operation:
    check_json(document)
    validate_structure("governed-operation", document, VERSION)
    if type(document["resource"]["state_version"]) is not int:
        raise ValidationError("target state version must be a JSON integer")
    if document["parameters_digest"] != identity(
        "action-parameters", document["parameters"]
    ):
        raise ValidationError("operation parameters differ from their bound digest")
    if document["digest"] != identity(
        "governed-operation",
        {name: value for name, value in document.items() if name != "digest"},
    ):
        raise ValidationError("operation content differs from its bound digest")
    return Operation(deepcopy(document))


def restart(
    contract: dict,
    *,
    id: str,
    principal: str,
    workload: str,
    resource: str,
    incarnation: str,
    state_version: int,
    scope: str,
    mode: str = "graceful",
) -> Operation:
    verify_contract(contract)
    parameters = {"mode": mode}
    body = {
        "version": VERSION,
        "id": id,
        "actor": {"principal": principal, "workload": workload},
        "action": ACTION,
        "resource": {
            "id": resource,
            "incarnation": incarnation,
            "state_version": state_version,
        },
        "scope": scope,
        "parameters": parameters,
        "parameters_digest": identity("action-parameters", parameters),
        "audience": contract["audience"],
        "contract": contract["id"],
    }
    return load_operation({**body, "digest": identity("governed-operation", body)})
