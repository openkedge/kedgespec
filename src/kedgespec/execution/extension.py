"""Explicit operator-pinned registration for separately implemented local actions."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from ..adapters.cedar import CedarAdapter
from ..compiler.analysis import analyze_rule
from ..compiler.pipeline import Compilation, compile_governance
from ..nir import requirement_payload_data
from ..serialization import (
    ValidationError,
    bytes_digest,
    check_json,
    digest,
    validate_structure,
)
from .operations import Operation
from .profiles import POSTGRES, RESTART, VERSION, identity
from .registered_composition import cover_composition, validate_composition

RESOURCE = "exact_incarnation_and_nonnegative_expected_version"
BOUNDARY = "conditional_target_commit"
RECONCILIATION = "query_original_operation"
_CAPABILITY_KEYS = {
    "bound_authority": "local_credential_epoch",
    "accounting": "none",
    "receipt": "same_transaction",
    "approval": "local_operation_single_use",
}
_SCALARS = {"boolean", "integer", "string"}


def descriptor(
    *,
    action: str,
    version: str,
    parameters: dict,
    facts: dict,
    capabilities: list[str],
    outcome: dict,
) -> dict:
    body = {
        "version": VERSION,
        "action": {"id": action, "version": version},
        "parameter_schema": parameters,
        "facts": facts,
        "required_capabilities": capabilities,
        "resource": {"identity": "explicit", "precondition": RESOURCE},
        "effect": {"classification": "state_mutation", "boundary": BOUNDARY},
        "outcome": outcome,
        "reconciliation": RECONCILIATION,
    }
    record = {"id": identity("action-descriptor", body), **body}
    _validate_descriptor(record)
    return deepcopy(record)


def _validate_descriptor(record: dict) -> None:
    check_json(record)
    validate_structure("action-descriptor", record, VERSION)
    if record["id"] != identity(
        "action-descriptor", {k: v for k, v in record.items() if k != "id"}
    ):
        raise ValidationError("descriptor content identity differs")
    if (
        record["resource"]["precondition"],
        record["effect"]["boundary"],
        record["reconciliation"],
    ) != (
        RESOURCE,
        BOUNDARY,
        RECONCILIATION,
    ):
        raise ValidationError("unsupported extension protection or recovery profile")
    if len(set(record["required_capabilities"])) != len(
        record["required_capabilities"]
    ):
        raise ValidationError("duplicate descriptor capabilities")
    for name in ("parameter_schema", "outcome"):
        schema = record[name]
        properties = schema["properties"]
        if (
            set(schema["required"]) != set(properties)
            or len(schema["required"]) != len(properties)
            or any(
                not isinstance(field, dict)
                or set(field)
                - {"type", "minimum", "maximum", "minLength", "maxLength", "enum"}
                or field.get("type") not in _SCALARS
                for field in properties.values()
            )
        ):
            raise ValidationError(
                "extension schemas require closed, required scalar fields"
            )
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError as exc:
            raise ValidationError(f"invalid action schema: {exc.message}") from exc


def registration_pin(manifest: dict, qualification: dict) -> str:
    return identity(
        "operator-installation", {"manifest": manifest, "qualification": qualification}
    )


@dataclass(frozen=True)
class Installed:
    id: str
    manifest: dict
    qualification: dict
    path: Path
    descriptor: dict


class Registry:
    """An explicitly constructed registry with an operator-controlled pin set."""

    def __init__(
        self,
        approved: set[str] | frozenset[str],
        *,
        qualified_compositions: set[str] | frozenset[str] = frozenset(),
    ):
        self._approved = frozenset(approved)
        self._qualified_compositions = frozenset(qualified_compositions)
        self._descriptors: dict[tuple[str, str], dict] = {}
        self._installed: dict[str, Installed] = {}

    def register_descriptor(self, record: dict) -> str:
        _validate_descriptor(record)
        key = (record["action"]["id"], record["action"]["version"])
        if key in self._descriptors or key[0] in {POSTGRES, RESTART}:
            raise ValidationError("duplicate or conflicting action descriptor")
        self._descriptors[key] = deepcopy(record)
        return record["id"]

    def register_provider(
        self, artifact: Path, manifest: dict, qualification: dict
    ) -> str:
        manifest, qualification = deepcopy(manifest), deepcopy(qualification)
        check_json(manifest)
        check_json(qualification)
        validate_structure("extension-provider", manifest)
        validate_structure("extension-qualification", qualification)
        pin = registration_pin(manifest, qualification)
        if pin not in self._approved:
            raise ValidationError(
                "operator approval for this provider and qualification is missing"
            )
        provider_id = manifest["provider"]
        if provider_id in self._installed:
            raise ValidationError("duplicate provider identity")
        if any(
            "*" in qualification[group]
            for group in ("scopes", "resources", "principals")
        ):
            raise ValidationError(
                "extension qualification requires concrete scoped bindings"
            )
        action = manifest["action"]
        selected = self._descriptors.get((action["id"], action["version"]))
        if selected is None:
            raise ValidationError("unknown registered action version")
        composition = qualification.get("composition")
        contracts = (
            _CAPABILITY_KEYS
            if composition is None
            else {**_CAPABILITY_KEYS, "accounting": "concurrent_occupancy"}
        )
        if (
            qualification["provider"] != digest(manifest)
            or qualification["descriptor"] != selected["id"]
            or manifest["descriptor"] != selected["id"]
            or not set(selected["required_capabilities"])
            <= set(manifest["capabilities"])
            or qualification["contracts"] != contracts
            or manifest["trust_boundary"] != BOUNDARY
            or set(qualification["facts"]) != set(selected["facts"])
        ):
            raise ValidationError(
                "stale qualification or incompatible capability bindings"
            )
        path = artifact.resolve(strict=True)
        if bytes_digest(path.read_bytes()) != manifest["implementation"]:
            raise ValidationError("provider implementation digest changed")
        if composition is None:
            if any(row["kind"] != "approval" for row in qualification["requirements"]):
                raise ValidationError(
                    "unqualified registered requirement without a common composition boundary"
                )
        else:
            validate_composition(
                manifest, qualification, selected, self._qualified_compositions
            )
        self._installed[provider_id] = Installed(
            pin, manifest, qualification, path, selected
        )
        return pin

    def capabilities(self) -> list[dict]:
        return [
            {
                "binding": entry.id,
                **deepcopy(entry.manifest),
                "qualification": digest(entry.qualification),
            }
            for _, entry in sorted(self._installed.items())
        ]

    def compile(
        self, provider: str, unit: str, document: dict, projections: dict
    ) -> RegisteredAction:
        entry = self._installed.get(provider)
        if entry is None:
            raise ValidationError("provider must be explicitly installed")
        if bytes_digest(entry.path.read_bytes()) != entry.manifest["implementation"]:
            raise ValidationError("provider implementation digest changed")
        compiled = compile_governance(document, projections)
        q, spec = entry.qualification, compiled.spec
        action = entry.descriptor["action"]["id"]
        if spec.version not in entry.manifest["profiles"] or (
            spec.budgets and "composition" not in q
        ):
            raise ValidationError(
                "unqualified specification profile or accounting model"
            )
        if compiled.cedar is None or compiled.projection is None:
            raise ValidationError("independent authorization projection unavailable")
        provider_checks = {"UNSUPPORTED_REQUIREMENT", "UNSUPPORTED_OBLIGATION"}
        if "composition" in q:
            provider_checks.add("COORDINATOR_REQUIRED")
        for gap in compiled.manifest["unsupported"]:
            if gap["code"] not in provider_checks:
                raise ValidationError(
                    f"uncovered mandatory authorization at {gap['rule']}: {gap['detail']}"
                )
        for rule in spec.mandates:
            if (
                rule.selector.actions != {action}
                or not rule.selector.principals <= set(q["principals"])
                or not rule.selector.resources <= set(q["resources"])
                or not rule.selector.scopes <= set(q["scopes"])
            ):
                raise ValidationError(f"unqualified delegation scope for {rule.id}")
        requirements = []
        for rule in (*spec.mandates, *spec.hard_policies):
            for fact in analyze_rule(rule).facts:
                if (
                    fact not in q["facts"]
                    or spec.facts[fact] != entry.descriptor["facts"][fact]
                ):
                    raise ValidationError(
                        f"unqualified authoritative fact {fact!r} in {rule.id}"
                    )
            for req in rule.requirements:
                row = {
                    "rule": rule.id,
                    "id": req.id,
                    "kind": req.kind.value,
                    "payload": requirement_payload_data(req.payload)
                    if req.payload
                    else None,
                }
                if row not in q["requirements"]:
                    raise ValidationError(f"unqualified requirement {rule.id}/{req.id}")
                requirements.append(row)
        if "composition" in q:
            cover_composition(spec, q)
        if any(
            rule.durable is None
            or rule.trigger.actions != {action}
            or not rule.trigger.scopes <= set(q["scopes"])
            for rule in spec.obligations
        ):
            raise ValidationError("unqualified durable obligation trigger")
        gov = {
            "unit": unit,
            "revision": spec.revision,
            "source_digest": spec.digest,
            "mandatory_digest": identity(
                "extension-mandatory",
                {
                    "descriptor": entry.descriptor["id"],
                    "binding": entry.id,
                    "unit": unit,
                    "mandatory": {
                        k: v
                        for k, v in document.items()
                        if k not in {"revision", "tenets"}
                    },
                },
            ),
        }
        body = {
            "version": VERSION,
            "action_descriptor": entry.descriptor["id"],
            "governance": gov,
            "rules": sorted(rule.id for rule in (*spec.mandates, *spec.hard_policies)),
            "requirements": sorted(
                requirements, key=lambda row: (row["rule"], row["id"])
            ),
            "obligations": sorted(rule.id for rule in spec.obligations),
            "required_capabilities": entry.descriptor["required_capabilities"],
            "effect_boundary": BOUNDARY,
            "reconciliation": RECONCILIATION,
        }
        contract = {"id": identity("execution-contract", body), **body}
        validate_structure("execution-contract", contract, VERSION)
        return RegisteredAction(deepcopy(entry), compiled, contract)


@dataclass(frozen=True)
class RegisteredAction:
    installed: Installed
    compilation: Compilation
    contract: dict

    @property
    def provider(self) -> str:
        return self.installed.manifest["provider"]

    @property
    def enforcement(self) -> str:
        return self.contract["governance"]["mandatory_digest"]

    @property
    def action(self) -> dict:
        action = self.installed.descriptor["action"]
        return {"type": action["id"], "version": action["version"]}

    @property
    def composition(self) -> dict | None:
        return deepcopy(self.installed.qualification.get("composition"))

    def operation(
        self,
        *,
        id: str,
        principal: str,
        workload: str,
        resource: str,
        incarnation: str,
        state_version: int,
        scope: str,
        parameters: dict,
    ) -> Operation:
        body = {
            "version": VERSION,
            "id": id,
            "actor": {"principal": principal, "workload": workload},
            "action": self.action,
            "resource": {
                "id": resource,
                "incarnation": incarnation,
                "state_version": state_version,
            },
            "scope": scope,
            "parameters": parameters,
            "descriptor": self.installed.descriptor["id"],
            "audience": self.installed.manifest["audience"],
            "mandatory": self.enforcement,
        }
        operation = Operation(
            deepcopy({**body, "digest": identity("registered-operation", body)})
        )
        self.validate_operation(operation)
        return operation

    def validate_operation(self, operation: Operation) -> None:
        raw = operation.document
        check_json(raw)
        validate_structure("registered-operation", raw)
        expected = identity(
            "registered-operation", {k: v for k, v in raw.items() if k != "digest"}
        )
        if (
            raw["digest"] != expected
            or raw["action"] != self.action
            or raw["descriptor"] != self.installed.descriptor["id"]
            or raw["audience"] != self.installed.manifest["audience"]
            or type(raw["resource"]["state_version"]) is not int
        ):
            raise ValidationError("operation shape or binding differs")
        schema = self.installed.descriptor["parameter_schema"]
        if any(
            field["type"] == "integer" and type(raw["parameters"].get(name)) is not int
            for name, field in schema["properties"].items()
        ):
            raise ValidationError("integer parameters require exact integers")
        error = next(
            Draft202012Validator(
                self.installed.descriptor["parameter_schema"]
            ).iter_errors(raw["parameters"]),
            None,
        )
        if error:
            raise ValidationError(
                f"invalid action parameters at {error.json_path}: {error.message}"
            )

    def restore_original(self, record: dict) -> Operation:
        """Decode the exact persisted request for provider-owned outcome lookup."""
        operation = Operation(deepcopy(record))
        self.validate_operation(operation)
        return operation

    def compatibility(self) -> dict:
        composition = self.composition
        return {
            "status": "STATIC_COMPATIBLE",
            "identity": self.contract["id"],
            "provider_binding": self.installed.id,
            "qualification": digest(self.installed.qualification),
            "profile": self.compilation.spec.version,
            "projections": deepcopy(self.compilation.manifest["artifacts"]),
            "requirements": deepcopy(self.contract["requirements"]),
            "composition": {
                "status": "QUALIFIED_ATOMIC_COMPOSITION",
                "accounting": "concurrent_occupancy",
                "qualification": composition["id"],
                "boundary": composition["boundary"],
                "recovery": composition["recovery"],
            }
            if composition
            else {
                "status": "INDIVIDUAL_COMPATIBILITY",
                "accounting": "none",
                "with_coordinated_capacity": "UNSUPPORTED_OR_UNRESOLVED",
            },
        }

    def authorize(self, proposal):
        compiled = self.compilation
        return CedarAdapter(
            compiled.spec,
            compiled.cedar,
            compiled.projection,
            ready=True,
            decision_only=True,
            durable_duties=True,
        ).authorize(proposal)
