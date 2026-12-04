"""Coverage for enrolled registered operations sharing one protected SQLite writer."""

from copy import deepcopy

from ..nir import requirement_payload_data
from ..serialization import ValidationError
from .profiles import identity


def composition_descriptor(body: dict) -> dict:
    """Bind a reviewed composition description to its exact contents."""
    record = deepcopy(body)
    record["id"] = identity("registered-composition", record)
    return record


def validate_composition(manifest, qualification, descriptor, reviewed):
    composition = qualification["composition"]
    body = {name: value for name, value in composition.items() if name != "id"}
    if composition["id"] != composition_descriptor(body)["id"]:
        raise ValidationError("stale qualification digest for registered composition")
    if composition["id"] not in reviewed:
        raise ValidationError(
            "registered composition has no separately approved qualification"
        )
    if (
        composition["descriptor"] != descriptor["id"]
        or composition["provider"] != qualification["provider"]
        or composition["normative_profile"] not in manifest["profiles"]
        or composition["evidence"] != qualification["evidence"]
    ):
        raise ValidationError(
            "composition evidence is misbound to the action or provider"
        )
    field = descriptor["parameter_schema"]["properties"].get(
        composition["quantity_parameter"], {}
    )
    if field.get("type") != "integer" or field.get("minimum", 0) < 1:
        raise ValidationError(
            "registered capacity requires an exact positive integer parameter"
        )
    if not composition["issuers"].keys() <= descriptor["facts"].keys():
        raise ValidationError("undeclared fact in registered evidence binding")
    budget = composition["budget"]
    if budget["scope"] not in qualification["scopes"] or (
        set(budget["ceilings"]) != set(qualification["principals"])
    ):
        raise ValidationError(
            "registered budget is missing parent or delegated scope bindings"
        )


def cover_composition(spec, qualification):
    composition = qualification["composition"]
    budget = composition["budget"]
    if spec.version != composition["normative_profile"]:
        raise ValidationError(
            "unqualified normative profile for registered composition"
        )
    if set(spec.budgets) != {budget["id"]}:
        raise ValidationError(
            f"missing or additional registered budget binding {budget['id']}"
        )
    if spec.budgets[budget["id"]].to_dict() != budget:
        raise ValidationError(
            f"unqualified accounting parameters for budget {budget['id']}"
        )
    if spec.facts.get(composition["quantity_fact"]) != "integer":
        raise ValidationError(
            "registered capacity requires a typed integer quantity fact"
        )
    if not any(
        req.kind.value == "approval"
        for rule in spec.mandates
        for req in rule.requirements
    ):
        raise ValidationError(
            "registered atomic profile requires an exact approval requirement"
        )
    for rule in spec.hard_policies:
        if rule.requirements:
            raise ValidationError(
                f"registered composition does not discharge hard-policy requirements on {rule.id}"
            )
    for rule in spec.mandates:
        scoped = {req.kind.value: req for req in rule.requirements}
        if len(scoped) != len(rule.requirements):
            raise ValidationError(
                f"duplicate requirement kind in registered mandate {rule.id}"
            )
        if not {"fresh_evidence", "reservation"} <= scoped.keys():
            raise ValidationError(
                f"missing evidence or budget requirement in registered mandate {rule.id}"
            )
        if not rule.selector.scopes <= {budget["scope"]}:
            raise ValidationError(f"uncovered registered budget scope on {rule.id}")
        evidence = scoped["fresh_evidence"]
        reservation = scoped["reservation"]
        witness = requirement_payload_data(evidence.payload) if evidence.payload else {}
        capacity = (
            requirement_payload_data(reservation.payload) if reservation.payload else {}
        )
        if not witness.get("source_profile") or (
            witness["source_profile"] != composition["issuers"].get(witness.get("fact"))
        ):
            raise ValidationError(
                f"incompatible evidence issuer in {rule.id}/{evidence.id}"
            )
        if (capacity.get("budget"), capacity.get("unit"), capacity.get("quantity")) != (
            budget["id"],
            budget["unit"],
            {"op": "fact", "name": composition["quantity_fact"]},
        ):
            raise ValidationError(
                f"incompatible registered capacity payload in {rule.id}/{reservation.id}"
            )
    duty = composition["obligation"]
    if len(spec.obligations) != 1:
        raise ValidationError(f"missing or additional registered duty {duty['id']}")
    rule = spec.obligations[0]
    if (
        rule.id != duty["id"]
        or rule.outcome != duty["outcome"]
        or rule.deadline_seconds != duty["deadline_seconds"]
        or rule.responsible_principal is not None
        or rule.durable is None
        or rule.durable.evidence != duty["evidence"]
        or any(rule.trigger != mandate.selector for mandate in spec.mandates)
    ):
        raise ValidationError(f"incompatible committed-effect duty {rule.id}")
