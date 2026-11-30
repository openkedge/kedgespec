"""Translate the supported native Cedar policy syntax tree into an unapproved candidate."""

from copy import deepcopy
from pathlib import Path

from cedarpy import PolicySet, pst

from ..nir import load_governance
from ..serialization import ValidationError, bytes_digest, digest, validate_structure

TRUE = {"op": "literal", "type": "boolean", "value": True}


def _uid(node: pst.EntityUid) -> tuple[str, str]:
    return "::".join((*node.type.namespace, node.type.basename)), node.id


def _mapping(values: list[dict], *, actions: bool = False) -> dict:
    result = {}
    outputs = set()
    for value in values:
        key = value["entity_type"], value["id"]
        target = (value["bind"], value["scope"]) if actions else value["bind"]
        if (
            key in result
            or target in outputs
            or value["bind"] == "*"
            or value.get("scope") == "*"
        ):
            raise ValidationError(
                "bindings must be one-to-one and must not map a concrete identifier to a wildcard"
            )
        result[key] = target
        outputs.add(target)
    return result


def _boolean(node: pst.Expr, facts: dict) -> dict:
    match node:
        case pst.BoolLit(value=value):
            return {**TRUE, "value": value}
        case pst.GetAttr(base=pst.Var(name="context"), attr=attr):
            if attr not in facts:
                raise ValidationError(
                    f"missing explicit Boolean fact mapping for {attr!r}"
                )
            return {"op": "fact", "name": facts[attr]}
        case pst.UnaryOp(op="not", arg=arg):
            return {"op": "not", "arg": _boolean(arg, facts)}
        case pst.BinaryOp(op=op, left=left, right=right) if op in {
            "and",
            "or",
            "eq",
            "not_eq",
        }:
            return {
                "op": "ne" if op == "not_eq" else op,
                "args": [_boolean(left, facts), _boolean(right, facts)],
            }
    raise ValidationError(f"unsupported Cedar condition node {type(node).__name__}")


def _lower(policy: pst.Template, identifier: str, bindings: dict) -> tuple[str, dict]:
    if not (
        isinstance(policy.principal, pst.ScopeEq)
        and isinstance(policy.action, pst.ActionEq)
        and isinstance(policy.resource, pst.ScopeEq)
    ):
        raise ValidationError(
            "only exact principal, action and resource equality selectors are importable"
        )
    try:
        principal = bindings["principals"][_uid(policy.principal.entity)]
        action, scope = bindings["actions"][_uid(policy.action.entity)]
        resource = bindings["resources"][_uid(policy.resource.entity)]
    except KeyError as exc:
        raise ValidationError(
            f"missing explicit entity mapping for {exc.args[0]!r}"
        ) from exc
    clauses = []
    for clause in policy.clauses:
        expr = _boolean(clause.expr, bindings["facts"])
        clauses.append(
            {"op": "not", "arg": expr} if isinstance(clause, pst.Unless) else expr
        )
    guard = (
        TRUE
        if not clauses
        else clauses[0]
        if len(clauses) == 1
        else {"op": "and", "args": clauses}
    )
    body = {
        "id": identifier,
        "selector": {
            "principals": [principal],
            "actions": [action],
            "resources": [resource],
            "scopes": [scope],
        },
    }
    if policy.effect == "permit":
        return "mandates", {**body, "modality": "MAY", "when": guard}
    return "hard_policies", {**body, "modality": "MUST_NOT", "condition": guard}


def project(sources: list[dict], raw: dict) -> dict:
    validate_structure("cedar-import-bindings", raw, "0.3")
    if len(set(raw["facts"].values())) != len(raw["facts"]):
        raise ValidationError("Cedar context fact bindings must be one-to-one")
    bindings = {
        group: _mapping(raw[group], actions=group == "actions")
        for group in ("principals", "actions", "resources")
    }
    bindings["facts"] = raw["facts"]
    candidate: dict = {
        "version": "0.2",
        "revision": raw["revision"],
        "facts": {name: "boolean" for name in raw["facts"].values()},
        "mandates": [],
        "hard_policies": [],
        "tenets": [],
        "obligations": [],
    }
    unresolved, provenance, seen = [], [], set()
    for source in sources:
        if source["digest"] != bytes_digest(source["text"].encode("utf-8")):
            raise ValidationError(
                f"source content differs from its recorded digest for {source['name']}"
            )
        try:
            tree = PolicySet.from_str(source["text"]).to_pst()
        except ValueError as exc:
            unresolved.append(
                {
                    "source": source["name"],
                    "policy": None,
                    "reason": f"Cedar parser rejected input: {exc}",
                }
            )
            continue
        if tree.templates or tree.template_links:
            unresolved.append(
                {
                    "source": source["name"],
                    "policy": None,
                    "reason": "Cedar templates or linked policies are unsupported.",
                }
            )
        for native_id, policy in tree.static_policies.items():
            annotation = policy.annotations.get("id")
            identifier = annotation or f"{source['name']}::{native_id}"
            entry = {
                "source": source["name"],
                "digest": source["digest"],
                "native_policy_id": native_id,
                "original_annotation": annotation,
                "candidate_rule": identifier,
            }
            provenance.append(entry)
            try:
                if identifier in seen:
                    raise ValidationError("duplicate source policy identifier")
                seen.add(identifier)
                group, rule = _lower(policy, identifier, bindings)
                candidate[group].append(rule)
            except ValidationError as exc:
                unresolved.append(
                    {"source": source["name"], "policy": identifier, "reason": str(exc)}
                )
    if not unresolved:
        load_governance(candidate)
    return {
        "version": "0.3",
        "kind": "cedar_import",
        "status": "UNRESOLVED" if unresolved else "UNAPPROVED_CANDIDATE",
        "bindings": deepcopy(raw),
        "bindings_digest": digest(raw),
        "sources": deepcopy(sources),
        "provenance": provenance,
        "candidate": None if unresolved else candidate,
        "unresolved": unresolved,
    }


def read(path: Path, bindings: dict) -> dict:
    paths = sorted(path.glob("*.cedar")) if path.is_dir() else [path]
    if not paths:
        raise ValidationError("no Cedar source files were found")
    sources = []
    for file in paths:
        raw = file.read_bytes()
        try:
            decoded = raw.decode("utf-8")
        except UnicodeError as exc:
            raise ValidationError(f"invalid UTF-8 Cedar source in {file.name}") from exc
        sources.append(
            {"name": file.name, "digest": bytes_digest(raw), "text": decoded}
        )
    return project(sources, bindings)
