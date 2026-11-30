"""Lower the stateless fragment to Cedar and call the pinned native authorizer."""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import dataclass, replace
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal, cast

from cedarpy import Decision, PolicySet, Schema, is_authorized, validate_policies

from ..case import Proposal, utc_text
from ..compiler.analysis import CEDAR_TYPES, MandatoryRule, RuleAnalysis, selector_data
from ..compiler.coverage import CEDAR_VERSION, ProviderConfig
from ..evidence import inspect_snapshot
from ..evidence_identity import observation_ref, snapshot_ref
from ..expressions import UNKNOWN, Expression
from ..judgments import (
    Assurance,
    Diagnostic,
    Grounds,
    Issuer,
    Judgment,
    JudgmentProfile,
    JudgmentType,
    OutstandingRequirement,
    ProposalSubject,
    RequestSubject,
    TemporalScope,
    Verdict,
    derive,
)
from ..nir import Action, Governance, HardModality, HardPolicy
from ..serialization import (
    ValidationError,
    canonical_json,
    check_json,
    digest,
    validate_structure,
)

POLICIES = "cedar.policies.cedar"
SCHEMA = "cedar.schema.json"
BINDINGS = "cedar.bindings.json"
_CONTEXT = {
    "action_type": "String",
    "principal_id": "String",
    "resource_id": "String",
    "scope": "String",
}
_ACTION_FIELDS = {"type": "action_type", "principal": "principal_id", "scope": "scope"}
_OPERATORS = {
    "eq": "==",
    "ne": "!=",
    "lt": "<",
    "le": "<=",
    "gt": ">",
    "ge": ">=",
    "and": "&&",
    "or": "||",
}


def _quoted(value: str) -> str:
    return json.dumps(value)


def _encoded(value: str) -> str:
    # Every string uses the same injective encoding, including values that resemble encoded strings.
    return "s" + value.encode("utf-8").hex()


def _uid(kind: str, value: str) -> str:
    return f"{kind}::{_quoted(_encoded(value))}"


def _slot(fact: str) -> str:
    return "f_" + digest(fact).split(":", 1)[1]


def _literal(value: Any) -> str:
    if isinstance(value, frozenset):
        return "[" + ", ".join(sorted(_literal(item) for item in value)) + "]"
    return _quoted(_encoded(value)) if isinstance(value, str) else canonical_json(value)


def _expression(expr: Expression) -> str:
    match expr.op:
        case "literal":
            return _literal(expr.operand)
        case "fact":
            return f"context.{_slot(str(expr.operand))}"
        case "action":
            return f"context.{_ACTION_FIELDS[str(expr.operand)]}"
        case "resource":
            return "context.resource_id"
    operands = [_expression(child) for child in expr.args]
    if expr.op == "not":
        return f"!({operands[0]})"
    if expr.op == "in":
        return f"({operands[1]}).contains({operands[0]})"
    return "(" + f" {_OPERATORS[expr.op]} ".join(operands) + ")"


def _selector_terms(analysed: RuleAnalysis) -> list[str]:
    terms = []
    for field, values in selector_data(analysed.rule.selector).items():
        if values == ["*"]:
            continue
        if field in {"principals", "resources"}:
            slot, entity = (
                ("principal", "Principal")
                if field == "principals"
                else ("resource", "Resource")
            )
            terms.append(
                "("
                + " || ".join(f"{slot} == {_uid(entity, value)}" for value in values)
                + ")"
            )
        else:
            slot = "action_type" if field == "actions" else "scope"
            terms.append(f"{_literal(frozenset(values))}.contains(context.{slot})")
    return terms


def _cedar_type(kind: str) -> dict:
    if kind.endswith("_set"):
        return {"type": "Set", "element": _cedar_type(kind.removesuffix("_set"))}
    return {"type": CEDAR_TYPES[kind]}


@dataclass(frozen=True)
class Projection:
    policies: str
    schema: dict
    bindings: dict


def project(spec: Governance, analyses: tuple[RuleAnalysis, ...]) -> Projection:
    policies, mappings = [], {}
    facts: set[str] = set()
    for item in sorted(analyses, key=lambda entry: entry.rule.id):
        if item.gaps:
            continue
        rule = item.rule
        policy_id = "k_" + digest(rule.id).split(":", 1)[1]
        hard = isinstance(rule, HardPolicy)
        terms = [*_selector_terms(item), _expression(rule.when)]
        if isinstance(rule, HardPolicy):
            predicate = _expression(rule.condition)
            terms.append(
                f"!({predicate})" if rule.modality is HardModality.MUST else predicate
            )
        effect = "forbid" if hard else "permit"
        policies.append(
            f'@id("{policy_id}")\n{effect}(principal, action == Action::"proposal", resource)\n'
            f"when {{ {' && '.join(terms)} }};"
        )
        mappings[policy_id] = {
            "rule": rule.id,
            "selector": selector_data(rule.selector),
            "effect": effect,
            "facts": list(item.facts),
        }
        facts.update(item.facts)
    bindings = {
        name: {"slot": _slot(name), "type": spec.facts[name]} for name in sorted(facts)
    }
    attributes = {name: {"type": kind} for name, kind in _CONTEXT.items()}
    attributes.update(
        {entry["slot"]: _cedar_type(entry["type"]) for entry in bindings.values()}
    )
    schema = {
        "": {
            "entityTypes": {"Principal": {}, "Resource": {}},
            "actions": {
                "proposal": {
                    "appliesTo": {
                        "principalTypes": ["Principal"],
                        "resourceTypes": ["Resource"],
                        "context": {"type": "Record", "attributes": attributes},
                    }
                }
            },
        }
    }
    return Projection(
        "\n\n".join(policies) + "\n",
        schema,
        {
            "version": "0.2",
            "engine": f"cedarpy/{CEDAR_VERSION}",
            "string_encoding": "utf8-hex",
            "facts": bindings,
            "policies": mappings,
        },
    )


def validate_projection(projection: Projection) -> tuple[PolicySet, Schema]:
    if version("cedarpy") != CEDAR_VERSION:
        raise ValidationError(f"Cedar requires cedarpy=={CEDAR_VERSION}")
    try:
        policies = PolicySet.from_str(projection.policies)
        schema = Schema.from_json_str(canonical_json(projection.schema))
        result = validate_policies(projection.policies, schema)
    except (ValueError, TypeError) as exc:
        raise ValidationError(
            f"Cedar could not parse the generated artifact: {exc}"
        ) from exc
    if not result.validation_passed:
        raise ValidationError(f"Cedar rejected the generated policies: {result.errors}")
    return policies, schema


def _request_value(value: Any) -> Any:
    if isinstance(value, str):
        return _encoded(value)
    if isinstance(value, frozenset):
        return sorted(_request_value(item) for item in value)
    return value


def _matches_selector(fields: dict, action: Action) -> bool:
    dimensions = (
        ("principals", "principal"),
        ("actions", "type"),
        ("resources", "resource"),
        ("scopes", "scope"),
    )
    return all(
        fields[group] == ["*"]
        or action[cast(Literal["principal", "type", "resource", "scope"], field)]
        in fields[group]
        for group, field in dimensions
    )


class CedarAdapter:
    """Issue a stateless control-plane judgment from a compiled artifact and supplied evidence."""

    def __init__(
        self,
        spec: Governance,
        provider: ProviderConfig,
        projection: Projection,
        *,
        ready: bool,
        decision_only: bool = False,
        durable_duties: bool = False,
    ):
        self._spec = spec
        self._profile = JudgmentProfile(
            "0.2",
            "control",
            Issuer(f"{provider.id}/cedarpy-{CEDAR_VERSION}", "provider"),
            Assurance.PROVIDER_EVALUATED,
        )
        self._rejection_profile = replace(
            self._profile, assurance=Assurance.PROVIDER_REPORTED
        )
        self._projection = projection
        self._ready = ready
        self._decision_only = decision_only
        self._durable_duties = durable_duties
        self._policies, self._schema = validate_projection(projection)

    @classmethod
    def from_directory(
        cls, directory: Path, *, expected_source_digest: str | None = None
    ) -> CedarAdapter:
        from ..compiler.pipeline import read_compilation

        result = read_compilation(directory)
        if (
            expected_source_digest is not None
            and result.spec.digest != expected_source_digest
        ):
            raise ValidationError(
                "compiled governance differs from the expected source digest"
            )
        if result.cedar is None or result.projection is None:
            raise ValidationError(
                "the compilation contains no validated Cedar projection"
            )
        return cls(
            result.spec,
            result.cedar,
            result.projection,
            ready=result.ready,
            decision_only=result.effect_ready,
        )

    def _slice(self, matching: set[str], slots: set[str]) -> tuple[PolicySet, Schema]:
        native = self._policies.to_pst()
        mappings = self._projection.bindings["policies"]
        annotations = [
            policy.annotations.get("id") for policy in native.static_policies.values()
        ]
        if (
            native.templates
            or native.template_links
            or len(annotations) != len(mappings)
            or set(annotations) != set(mappings)
        ):
            raise ValueError(
                "native policy identities do not match compiled selector bindings"
            )
        selected = {
            identifier: policy
            for identifier, policy in native.static_policies.items()
            if policy.annotations.get("id") in matching
        }
        schema = deepcopy(self._projection.schema)
        attributes = schema[""]["actions"]["proposal"]["appliesTo"]["context"][
            "attributes"
        ]
        for slot in tuple(attributes):
            if slot not in _CONTEXT and slot not in slots:
                del attributes[slot]
        return PolicySet.from_pst(
            replace(native, static_policies=selected)
        ), Schema.from_json_str(canonical_json(schema))

    def authorize(self, case: Proposal) -> Judgment:
        spec, action = self._spec, case.action
        temporal = TemporalScope("snapshot", utc_text(case.snapshot.at))
        try:
            check_json(action)
            validate_structure(
                "case",
                {
                    "action": action,
                    "snapshot": {
                        "id": case.snapshot.id,
                        "at": temporal.as_of,
                        "observations": [],
                    },
                },
            )
        except ValidationError as exc:
            refs = [
                observation_ref(case.snapshot, item, spec.facts.get(item.fact))
                for item in case.snapshot.observations
            ]
            grounds = Grounds(
                contexts={snapshot_ref(case.snapshot, refs)},
                diagnostics=[Diagnostic("INVALID_REQUEST_MAPPING", str(exc))],
            )
            return derive(
                spec,
                JudgmentType.AUTHORIZATION,
                RequestSubject(kind="invalid_request", snapshot=case.snapshot.id),
                Verdict.EXECUTION_REJECTED,
                grounds,
                "The proposal cannot be mapped to a valid Cedar request.",
                temporal,
                profile=self._rejection_profile,
            )
        evidence = inspect_snapshot(spec, case.snapshot, action)
        grounds = Grounds(contexts=evidence.grounds.contexts)
        rules: tuple[MandatoryRule, ...] = (*spec.mandates, *spec.hard_policies)
        requirements = tuple(
            OutstandingRequirement(
                req.id, req.kind, req.description, rule.id, req.payload
            )
            for rule in rules
            if rule.selector.matches(action)
            for req in rule.requirements
        )
        subject = ProposalSubject(
            kind="proposal", action=action, snapshot=case.snapshot.id
        )
        mappings = self._projection.bindings["policies"]
        matching = {
            annotation
            for annotation, policy in mappings.items()
            if _matches_selector(policy["selector"], action)
        }
        applicable = [mappings[annotation] for annotation in sorted(matching)]
        grounds.rules.update(policy["rule"] for policy in applicable)

        def result(verdict: Verdict, summary: str) -> Judgment:
            return derive(
                spec,
                JudgmentType.AUTHORIZATION,
                subject,
                verdict,
                grounds,
                summary,
                temporal,
                requirements=requirements,
                profile=self._rejection_profile
                if verdict is Verdict.EXECUTION_REJECTED
                else self._profile,
            )

        if (
            not self._ready
            or (requirements and not self._decision_only)
            or (spec.obligations and not self._durable_duties)
        ):
            grounds.diagnostics.append(
                Diagnostic(
                    "COMPILATION_NOT_READY",
                    "Mandatory deployment coverage is incomplete.",
                )
            )
            return result(
                Verdict.EXECUTION_REJECTED,
                "The Cedar projection is available for analysis only.",
            )
        if not evidence.valid:
            grounds.diagnostics.extend(evidence.grounds.diagnostics)
            grounds.evidence.update(evidence.grounds.evidence)
            grounds.observations.update(evidence.grounds.observations)
            return result(
                Verdict.EXECUTION_REJECTED, "Cedar admission requires valid evidence."
            )

        context = {
            "action_type": _encoded(action["type"]),
            "principal_id": _encoded(action["principal"]),
            "resource_id": _encoded(action["resource"]),
            "scope": _encoded(action["scope"]),
        }
        all_bindings = self._projection.bindings["facts"]
        complete = all(fact in evidence.values for fact in all_bindings)
        required = (
            set(all_bindings)
            if complete
            else {fact for rule in applicable for fact in rule["facts"]}
        )
        slots = set()
        for fact in sorted(required):
            binding = all_bindings[fact]
            value = evidence.lookup(fact, grounds)
            if value is UNKNOWN:
                for rule in sorted(
                    item["rule"] for item in applicable if fact in item["facts"]
                ):
                    grounds.diagnostics.append(
                        Diagnostic(
                            "MISSING_MANDATORY_FACT",
                            f"Required Cedar input {fact!r} is missing.",
                            rule,
                        )
                    )
            else:
                slots.add(binding["slot"])
                context[binding["slot"]] = _request_value(value)
        if grounds.diagnostics:
            return result(
                Verdict.EXECUTION_REJECTED,
                "Cedar admission requires all mandatory bindings.",
            )

        request = {
            "principal": _uid("Principal", action["principal"]),
            "action": 'Action::"proposal"',
            "resource": _uid("Resource", action["resource"]),
            "context": context,
        }
        try:
            policies, schema = (
                (self._policies, self._schema)
                if complete
                else self._slice(matching, slots)
            )
            decision = is_authorized(request, policies, [], schema=schema)
        except (KeyError, TypeError, ValueError, OverflowError) as exc:
            grounds.diagnostics.append(Diagnostic("CEDAR_REQUEST_ERROR", str(exc)))
            return result(
                Verdict.EXECUTION_REJECTED,
                "The native Cedar request could not be evaluated.",
            )

        if decision.diagnostics.errors or decision.decision not in (
            Decision.Allow,
            Decision.Deny,
        ):
            grounds.diagnostics.extend(
                Diagnostic("CEDAR_EVALUATION_ERROR", str(error))
                for error in decision.diagnostics.errors
            )
            if not grounds.diagnostics:
                grounds.diagnostics.append(
                    Diagnostic(
                        "CEDAR_NO_DECISION",
                        "The engine returned no authorization decision.",
                    )
                )
            return result(
                Verdict.EXECUTION_REJECTED,
                "Cedar did not return an error-free decision.",
            )
        for policy_id in sorted(decision.diagnostics.reasons):
            annotation = decision.diagnostics.id_annotations_by_reason.get(policy_id)
            if annotation not in mappings:
                grounds.diagnostics.append(
                    Diagnostic(
                        "UNMAPPED_CEDAR_REASON",
                        f"Cedar reason {policy_id!r} has no source mapping.",
                    )
                )
                return result(
                    Verdict.EXECUTION_REJECTED,
                    "The native decision cannot be attributed to the compiled rule set.",
                )
            rule = mappings[annotation]["rule"]
            grounds.rules.add(rule)
            grounds.diagnostics.append(
                Diagnostic(
                    "CEDAR_DETERMINING_POLICY",
                    f"Native policy {policy_id} matched.",
                    rule,
                )
            )
        if decision.decision is Decision.Allow:
            return result(
                Verdict.CEDAR_AUTHORIZED, "Native Cedar permits this stateless request."
            )
        return result(
            Verdict.CEDAR_DENIED, "Native Cedar denies this stateless request."
        )
