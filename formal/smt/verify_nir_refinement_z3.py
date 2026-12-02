#!/usr/bin/env python3
"""Compare complete-context NIR admission with the emitted Cedar policy AST."""

from __future__ import annotations

import argparse
import json
import operator
from collections import defaultdict
from copy import deepcopy
from pathlib import Path

import z3
from cedarpy import policies_to_json_str

from kedgespec.adapters.cedar import Projection
from kedgespec.compiler.coverage import CEDAR_VERSION
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.expressions import Expression
from kedgespec.nir import Governance, HardModality
from kedgespec.serialization import read_document

PROVIDERS = {
    "version": "0.2",
    "providers": [
        {
            "id": "sre-cedar",
            "adapter": "cedar",
            "version": CEDAR_VERSION,
            "boundary": "control_pre_admission",
            "bindings": "kedgespec.snapshot/v0.2",
        },
        {
            "id": "sre-harness",
            "adapter": "harness",
            "version": "0.2",
            "boundary": "agent_deliberation",
            "bindings": "kedgespec.nir/v0.1+v0.2",
        },
    ],
}

SCALAR_SORTS = {
    "boolean": z3.BoolSort(),
    "integer": z3.IntSort(),
    "string": z3.StringSort(),
    "action_type": z3.StringSort(),
    "resource_id": z3.StringSort(),
}
ENTITY = z3.Datatype("CedarEntity")
ENTITY.declare("Principal", ("principal_id", z3.StringSort()))
ENTITY.declare("Resource", ("resource_id", z3.StringSort()))
ENTITY = ENTITY.create()

NIR_OPERATORS = {
    "and": z3.And,
    "or": z3.Or,
    "not": z3.Not,
    "lt": operator.lt,
    "le": operator.le,
    "gt": operator.gt,
    "ge": operator.ge,
}
CEDAR_OPERATORS = {
    "&&": z3.And,
    "||": z3.Or,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}


def hex_string(value: str) -> str:
    return "s" + value.encode("utf-8").hex()


class SymbolicRequest:
    def __init__(self, spec: Governance):
        self.action = {
            name: z3.String(f"action.{name}")
            for name in ("principal", "type", "resource", "scope")
        }
        self.facts = {}
        self.fact_types = spec.facts
        self.constraints = [value != hex_string("") for value in self.action.values()]
        self.support = defaultdict(list)
        self.string_literals = {hex_string("")}

    def fact(self, name):
        if name not in self.facts:
            kind = self.fact_types[name]
            scalar = SCALAR_SORTS[kind.removesuffix("_set")]
            sort = z3.SetSort(scalar) if kind.endswith("_set") else scalar
            value = self.facts[name] = z3.Const(f"fact.{name}", sort)
            if kind in {"action_type", "resource_id"}:
                self.constraints.append(value != hex_string(""))
            if kind in {"action_type_set", "resource_id_set"}:
                self.constraints.append(
                    z3.Not(z3.IsMember(z3.StringVal(hex_string("")), value))
                )
        return self.facts[name]

    def scalar(self, value):
        if type(value) is str:
            self.string_literals.add(value)
            return z3.StringVal(value)
        if type(value) is bool:
            return z3.BoolVal(value)
        if type(value) is int:
            return z3.IntVal(value)
        raise ValueError(f"Unsupported scalar {value!r}")

    def literal(self, value):
        return self.scalar(hex_string(value) if type(value) is str else value)

    def literal_set(self, items):
        first, *_ = items
        result = z3.EmptySet(first.sort())
        for item in items:
            self.support[item.sort()].append(item)
            result = z3.SetAdd(result, item)
        return result

    def member(self, value, group):
        self.support[value.sort()].append(value)
        return z3.IsMember(value, group)

    def equal(self, left, right):
        equal = left == right
        if z3.is_array(left):
            witness = z3.FreshConst(left.domain(), "set_difference")
            self.support[left.domain()].append(witness)
            self.constraints.append(
                z3.Implies(
                    z3.Not(equal),
                    z3.IsMember(witness, left) != z3.IsMember(witness, right),
                )
            )
        return equal

    def counterexample(self, model):
        # Restrict each model set to the finitely many observed elements.
        # Membership, literal sets and every set comparison retain their truth.
        points = {
            sort: {model.eval(term, model_completion=True) for term in terms}
            for sort, terms in self.support.items()
        }
        scalars = {
            model.eval(term, model_completion=True)
            for term in (*self.action.values(), *self.facts.values())
            if not z3.is_array(term)
        }
        strings = self.string_literals | {
            value.as_string()
            for value in scalars.union(points.get(z3.StringSort(), ()))
            if z3.is_string_value(value)
        }
        decoded = {}
        for value in sorted(strings):
            try:
                original = bytes.fromhex(value[1:]).decode("utf-8")
            except ValueError:
                continue
            if hex_string(original) == value:
                decoded[value] = original
        # Equality is the sole operation on strings. Give every element outside
        # the image of UTF-8 hex a distinct, fresh, valid request value.
        used = set(decoded.values())
        index = 0
        for value in sorted(strings - decoded.keys()):
            while f"counterexample-{index}" in used:
                index += 1
            decoded[value] = f"counterexample-{index}"
            index += 1

        def show(value):
            if z3.is_string_value(value):
                return decoded[value.as_string()]
            if z3.is_int_value(value):
                return value.as_long()
            return z3.is_true(value)

        def read(term):
            if z3.is_array(term):
                return sorted(
                    show(point)
                    for point in points.get(term.domain(), ())
                    if z3.is_true(
                        model.eval(z3.IsMember(point, term), model_completion=True)
                    )
                )
            return show(model.eval(term, model_completion=True))

        return {
            "action": {name: read(term) for name, term in self.action.items()},
            "facts": {name: read(term) for name, term in self.facts.items()},
        }


def nir_expression(expr: Expression, request: SymbolicRequest):
    match expr.op:
        case "literal":
            if isinstance(expr.operand, frozenset):
                return request.literal_set(
                    [request.literal(item) for item in expr.operand]
                )
            return request.literal(expr.operand)
        case "fact":
            return request.fact(expr.operand)
        case "action":
            return request.action[expr.operand]
        case "resource":
            return request.action["resource"]

    args = [nir_expression(child, request) for child in expr.args]
    match expr.op:
        case "in":
            return request.member(*args)
        case "eq":
            return request.equal(*args)
        case "ne":
            return z3.Not(request.equal(*args))
        case _:
            return NIR_OPERATORS[expr.op](*args)


def nir_admission(spec, request):
    def applies(rule):
        selector = rule.selector
        fields = {
            "principal": selector.principals,
            "type": selector.actions,
            "resource": selector.resources,
            "scope": selector.scopes,
        }
        return z3.And(
            nir_expression(rule.when, request),
            *(
                z3.Or(
                    *(
                        request.action[field] == request.literal(choice)
                        for choice in choices
                    )
                )
                for field, choices in fields.items()
                if "*" not in choices
            ),
        )

    mandates = [applies(rule) for rule in spec.mandates]
    requirements = []
    for rule in spec.hard_policies:
        condition = nir_expression(rule.condition, request)
        if rule.modality is HardModality.MUST_NOT:
            condition = z3.Not(condition)
        requirements.append(z3.Implies(applies(rule), condition))
    # Tenets cannot affect either the mandate union or the hard-policy conjunction.
    return z3.And(z3.Or(*mandates), *requirements)


def cedar_policies(text):
    parsed = json.loads(policies_to_json_str(text))
    if parsed["templates"] or parsed["templateLinks"]:
        raise ValueError("Expected static Cedar policies")
    policies = {}
    for policy in parsed["staticPolicies"].values():
        annotation = policy["annotations"]["id"]
        if annotation in policies:
            raise ValueError(f"Duplicate Cedar policy annotation {annotation}")
        policies[annotation] = policy
    return policies


def cedar_expression(expr, request, context):
    ((op, node),) = expr.items()
    match op:
        case "Value":
            if isinstance(node, dict):
                uid = node["__entity"]
                return {"Principal": ENTITY.Principal, "Resource": ENTITY.Resource}[
                    uid["type"]
                ](request.scalar(uid["id"]))
            return request.scalar(node)
        case "Var":
            return {
                "principal": ENTITY.Principal(request.action["principal"]),
                "resource": ENTITY.Resource(request.action["resource"]),
            }[node]
        case ".":
            if node["left"] != {"Var": "context"}:
                raise ValueError(f"Unsupported Cedar attribute access {node!r}")
            slot = node["attr"]
            return context[slot]
        case "Set":
            return request.literal_set(
                [cedar_expression(item, request, context) for item in node]
            )
        case "!":
            return z3.Not(cedar_expression(node["arg"], request, context))

    left = cedar_expression(node["left"], request, context)
    right = cedar_expression(node["right"], request, context)
    match op:
        case "contains":
            return request.member(right, left)
        case "==":
            return request.equal(left, right)
        case "!=":
            return z3.Not(request.equal(left, right))
        case _:
            return CEDAR_OPERATORS[op](left, right)


def cedar_admission(policies, bindings, request, extra_slots=None):
    context = {
        "action_type": request.action["type"],
        "principal_id": request.action["principal"],
        "resource_id": request.action["resource"],
        "scope": request.action["scope"],
    }
    fact_slots = {info["slot"]: name for name, info in bindings["facts"].items()}
    fact_slots.update(extra_slots or {})
    context.update({slot: request.fact(name) for slot, name in fact_slots.items()})

    matched = {"permit": [], "forbid": []}
    for policy in policies.values():
        if (
            policy["principal"] != {"op": "All"}
            or policy["resource"] != {"op": "All"}
            or policy["action"]
            != {"op": "==", "entity": {"type": "Action", "id": "proposal"}}
        ):
            raise ValueError("Unexpected Cedar policy head for the proposal profile")
        predicates = []
        for condition in policy["conditions"]:
            if condition["kind"] not in {"when", "unless"}:
                raise ValueError(f"Unexpected Cedar condition {condition['kind']}")
            expr = cedar_expression(condition["body"], request, context)
            predicates.append(z3.Not(expr) if condition["kind"] == "unless" else expr)
        matched[policy["effect"]].append(z3.And(*predicates))

    return z3.And(z3.Or(*matched["permit"]), z3.Not(z3.Or(*matched["forbid"])))


def compare(label, spec, projection, policies, expected=z3.unsat, extra_slots=None):
    request = SymbolicRequest(spec)
    nir = nir_admission(spec, request)
    cedar = cedar_admission(policies, projection.bindings, request, extra_slots)
    solver = z3.Solver()
    solver.add(*request.constraints, nir != cedar)
    result = solver.check()
    print(f"{label}: {result} (expected {expected})")
    if result == z3.sat:
        model = solver.model()
        data = request.counterexample(model)
        data["nir_admits"] = z3.is_true(model.eval(nir, model_completion=True))
        data["cedar_admits"] = z3.is_true(model.eval(cedar, model_completion=True))
        print(json.dumps(data, sort_keys=True))
    if result == z3.unknown:
        print(solver.reason_unknown())
    return result == expected


def fact(name):
    return {"op": "fact", "name": name}


def literal(kind, value):
    return {"op": "literal", "type": kind, "value": value}


def expr(op, *args):
    return {"op": op, "args": list(args)}


def paper_document():
    """Section 11.1's four mandates, two hard policies and locality tenet."""

    def selector(
        actions, principal="sre-agent", resources=("i1", "db-prod"), scope="production"
    ):
        return {
            "principals": [principal],
            "actions": actions,
            "resources": list(resources),
            "scopes": [scope],
        }

    return {
        "version": "0.2",
        "revision": "sre-refinement-v1",
        "facts": {
            "instance_unhealthy": "boolean",
            "service_degraded": "boolean",
            "projected_disruptions": "integer",
            "customer_data": "boolean",
            "emergency_override": "boolean",
            "incident_active": "boolean",
        },
        "mandates": [
            {
                "id": f"M{number}-{action}",
                "modality": "MAY",
                "selector": selector([action]),
                "when": fact(guard) if guard else literal("boolean", True),
            }
            for number, (action, guard) in enumerate(
                [
                    ("restart_instance", "instance_unhealthy"),
                    ("failover_zone", "service_degraded"),
                    ("verify_health", None),
                    ("delete_resource", None),
                ],
                1,
            )
        ],
        "hard_policies": [
            {
                "id": "H1-protect-customer-data",
                "modality": "MUST_NOT",
                "selector": selector(["delete_resource"], "*", ("*",), "*"),
                "condition": expr(
                    "and",
                    fact("customer_data"),
                    {"op": "not", "arg": fact("emergency_override")},
                ),
            },
            {
                "id": "H2-disruption-limit",
                "modality": "MUST",
                "selector": selector(
                    ["restart_instance", "failover_zone"], "*", ("*",)
                ),
                "condition": expr(
                    "le", fact("projected_disruptions"), literal("integer", 5)
                ),
            },
        ],
        "tenets": [
            {
                "id": "T1-prefer-local",
                "modality": "SHOULD",
                "when": fact("incident_active"),
                "prefer": expr(
                    "eq",
                    {"op": "action", "field": "type"},
                    literal("action_type", "restart_instance"),
                ),
                "over": expr(
                    "eq",
                    {"op": "action", "field": "type"},
                    literal("action_type", "failover_zone"),
                ),
            },
        ],
        "obligations": [],
    }


def rewrite(policy, target, replacement):
    count = 0

    def visit(node):
        nonlocal count
        if node == target:
            count += 1
            return replacement
        if isinstance(node, dict):
            return {key: visit(value) for key, value in node.items()}
        if isinstance(node, list):
            return [visit(value) for value in node]
        return node

    result = visit(policy)
    if count != 1:
        raise ValueError(f"Expected one occurrence of {target!r}, got {count}")
    return result


def mutations(policies, bindings):
    ids = {
        info["rule"]: annotation for annotation, info in bindings["policies"].items()
    }
    h1, h2, m1 = (
        ids[name]
        for name in (
            "H1-protect-customer-data",
            "H2-disruption-limit",
            "M1-restart_instance",
        )
    )

    def attr(name):
        return {
            ".": {"left": {"Var": "context"}, "attr": bindings["facts"][name]["slot"]}
        }

    yield (
        "Drop H1",
        {key: policy for key, policy in policies.items() if key != h1},
        None,
    )

    comparison = {"left": attr("projected_disruptions"), "right": {"Value": 5}}
    yield (
        "Tighten H2",
        {
            **policies,
            h2: rewrite(
                policies[h2],
                {"<=": comparison},
                {"<": comparison},
            ),
        },
        None,
    )

    yield (
        "Drop H1 exception",
        {
            **policies,
            h1: rewrite(
                policies[h1],
                {"!": {"arg": attr("emergency_override")}},
                {"Value": True},
            ),
        },
        None,
    )

    principal = {
        "==": {
            "left": {"Var": "principal"},
            "right": {
                "Value": {
                    "__entity": {"type": "Principal", "id": hex_string("sre-agent")}
                },
            },
        }
    }
    yield (
        "Relax M1 selector",
        {
            **policies,
            m1: rewrite(
                policies[m1],
                principal,
                {"Value": True},
            ),
        },
        None,
    )

    hardened = cedar_policies(
        '@id("hardened_t1") forbid(principal, action == Action::"proposal", resource) '
        "when { context.mutant_incident_active && "
        f'context.action_type == "{hex_string("failover_zone")}" }};'
    )
    yield (
        "Harden T1",
        {**policies, **hardened},
        {"mutant_incident_active": "incident_active"},
    )


def compile_document(document: dict) -> tuple[Governance, Projection]:
    compiled = compile_governance(document, PROVIDERS)
    if not compiled.stateless_ready or compiled.projection is None:
        raise ValueError(
            f"Expected a stateless Cedar projection: {compiled.manifest['unsupported']}"
        )
    return compiled.spec, compiled.projection


def verify_paper():
    document = paper_document()
    spec, projection = compile_document(document)
    policies = cedar_policies(projection.policies)
    results = [compare("Section 11.1 unbounded refinement", spec, projection, policies)]

    edited = deepcopy(document)
    tenet = edited["tenets"][0]
    tenet["prefer"], tenet["over"] = tenet["over"], tenet["prefer"]
    edited["revision"] = "sre-refinement-tenet-edit"
    _, edited_projection = compile_document(edited)
    independent = (
        projection == edited_projection
        and "incident_active" not in projection.bindings["facts"]
    )
    print(f"Tenet edit leaves mandatory projection identical: {independent}")
    results.append(independent)

    for label, mutated, slots in mutations(policies, projection.bindings):
        results.append(compare(label, spec, projection, mutated, z3.sat, slots))

    set_doc = deepcopy(document)
    set_doc["facts"]["allowed_disruptions"] = "integer_set"
    set_doc["mandates"][2]["when"] = expr(
        "and",
        expr("in", fact("projected_disruptions"), fact("allowed_disruptions")),
        expr("ne", fact("allowed_disruptions"), literal("integer_set", [-1, 5])),
    )
    set_spec, set_projection = compile_document(set_doc)
    results.append(
        compare(
            "Finite-set membership and equality",
            set_spec,
            set_projection,
            cedar_policies(set_projection.policies),
        )
    )
    return all(results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--governance", type=Path, help="Check a stateless NIR YAML/JSON policy"
    )
    args = parser.parse_args()
    if args.governance:
        try:
            spec, projection = compile_document(read_document(args.governance))
        except (OSError, ValueError) as exc:
            parser.exit(1, f"{args.governance}: {exc}\n")
        policies = cedar_policies(projection.policies)
        return 0 if compare("Unbounded refinement", spec, projection, policies) else 1
    return 0 if verify_paper() else 1


if __name__ == "__main__":
    raise SystemExit(main())
