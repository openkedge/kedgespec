"""Negotiate and validate portable records as attributed data."""

from . import decisions
from .serialization import ValidationError, check_json, validate_structure, validator

PROTOCOL = "acac-interchange/1"
SCHEMAS = {
    "governance": ("nir", ("0.2", "0.6")),
    "provider": ("provider", ("0.2",)),
    "projection": ("compilation-manifest", ("0.2", "0.4", "0.5")),
    "judgment": ("judgment", ("0.2",)),
    "reasoning": ("reasoning-record", ("0.7",)),
    "evidence_reference": ("evidence-reference", ("0.1",)),
    "requirement": ("nir", ("0.2", "0.6")),
    "conformance": ("conformance-report", ("0.1",)),
    **{kind: ("normative-decisions", ("0.1",)) for kind in decisions.RECORDS},
}


def capabilities() -> dict:
    return {
        "protocols": [PROTOCOL],
        "records": {
            kind: {
                "schema": schema,
                "versions": list(versions),
                **(
                    {"fragment": f"#/$defs/{kind}"}
                    if kind == "requirement" or kind in decisions.RECORDS
                    else {}
                ),
            }
            for kind, (schema, versions) in SCHEMAS.items()
        },
        "authority": "UNVERIFIED",
    }


def inspect(record: dict) -> dict:
    check_json(record)
    if not isinstance(record, dict):
        raise ValidationError("interchange requires a JSON object")
    protocol = record.get("protocol")
    kind = record.get("kind")
    version = record.get("schema_version")
    if protocol != PROTOCOL or not isinstance(kind, str) or kind not in SCHEMAS:
        return {
            "status": "UNSUPPORTED",
            "detail": "Unknown interchange protocol or record kind.",
            **capabilities(),
        }
    schema, versions = SCHEMAS[kind]
    if version not in versions:
        return {
            "status": "UNSUPPORTED",
            "detail": f"Unsupported {kind} schema version.",
            **capabilities(),
        }
    validate_structure("interchange", record)
    payload = record["record"]
    if kind == "requirement":
        definition = validator(schema, version).schema
        requirement = {"$defs": definition["$defs"], "$ref": "#/$defs/requirement"}
        error = next(
            validator(schema, version).evolve(schema=requirement).iter_errors(payload),
            None,
        )
        if error is not None:
            raise ValidationError(f"{error.json_path}: {error.message}")
    elif kind in decisions.RECORDS:
        decisions.validate(kind, payload)
    else:
        validate_structure(schema, payload, version)
    return {
        "status": "VALID_RECORD",
        "kind": kind,
        "schema_version": version,
        "producer": record["producer"],
        "authority": "UNVERIFIED",
    }
