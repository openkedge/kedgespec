"""Import a closed, inspectable Rego fragment for complete Boolean inputs."""

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from ..adapters.opa import NativeOPA
from ..nir import load_governance
from ..serialization import (
    ValidationError,
    bytes_digest,
    canonical_json,
    digest,
    validate_structure,
)
from .cedar import TRUE, _mapping

_HEADER = [
    "package acac_brownfield",
    "default allow := false",
    "default permitted := false",
    "default forbidden := false",
    "allow if { permitted; not forbidden }",
]
_ACTION = re.compile(r'input\.action\.(principal|type|resource|scope) == ("[^"\\]+")')
_FACT = re.compile(r"input\.facts\.([a-zA-Z_][a-zA-Z0-9_]*) == (true|false)")
_ID = re.compile(r"# rule: ([a-zA-Z0-9_.-]+)")
_SELECTOR = {
    "principal": "principals",
    "type": "actions",
    "resource": "resources",
    "scope": "scopes",
}


def _rules(text, allowed, facts):
    lines = [
        (n, line.strip()) for n, line in enumerate(text.splitlines(), 1) if line.strip()
    ]
    if [line for _, line in lines[:5]] != _HEADER:
        raise ValidationError("expected the five-line acac_brownfield decision header")
    items = iter(lines[5:])
    seen = set()
    for number, label in items:
        match = _ID.fullmatch(label)
        if not match or match[1] in seen:
            raise ValidationError(
                f"line {number}: expected a unique '# rule: ID' annotation"
            )
        rule_id = match[1]
        seen.add(rule_id)
        head = next(items, (number, ""))[1]
        if head not in ("permitted if {", "forbidden if {"):
            raise ValidationError(
                f"line {number}: expected a permitted or forbidden block"
            )
        action, guards = {}, {}
        for line_number, term in items:
            if term == "}":
                break
            if field := _ACTION.fullmatch(term):
                key, value = field[1], json.loads(field[2])
                if key not in action and value != "*":
                    action[key] = value
                    continue
            if (
                (fact := _FACT.fullmatch(term))
                and fact[1] in facts
                and fact[1] not in guards
            ):
                expr = {"op": "fact", "name": fact[1]}
                guards[fact[1]] = (
                    expr if fact[2] == "true" else {"op": "not", "arg": expr}
                )
                continue
            raise ValidationError(
                f"line {line_number}: unsupported, duplicate or unmapped Rego term"
            )
        else:
            raise ValidationError(f"line {number}: rule block needs a closing brace")
        if (
            set(action) != set(_SELECTOR)
            or action["principal"] not in allowed["principals"]
            or action["resource"] not in allowed["resources"]
            or (action["type"], action["scope"]) not in allowed["actions"]
        ):
            raise ValidationError(
                f"line {number}: every rule requires an exact mapped principal, action, resource and scope"
            )
        terms = list(guards.values())
        guard = (
            terms[0]
            if len(terms) == 1
            else {"op": "and", "args": terms}
            if terms
            else TRUE
        )
        rule = {
            "id": rule_id,
            "selector": {group: [action[key]] for key, group in _SELECTOR.items()},
        }
        if head == "permitted if {":
            yield number, "mandates", {**rule, "modality": "MAY", "when": guard}
        else:
            yield (
                number,
                "hard_policies",
                {**rule, "modality": "MUST_NOT", "condition": guard},
            )


def project(sources: list[dict], bindings: dict) -> dict:
    validate_structure("cedar-import-bindings", bindings, "0.3")
    if len(sources) != 1 or sources[0]["digest"] != bytes_digest(
        sources[0]["text"].encode()
    ):
        raise ValidationError("Rego import requires one intact source file")
    source = sources[0]
    allowed = {
        group: set(_mapping(bindings[group], actions=group == "actions").values())
        for group in ("principals", "resources", "actions")
    }
    facts = set(bindings["facts"].values())
    if len(facts) != len(bindings["facts"]):
        raise ValidationError("Rego fact bindings must be one-to-one")
    candidate = {
        "version": "0.2",
        "revision": bindings["revision"],
        "facts": dict.fromkeys(sorted(facts), "boolean"),
        "mandates": [],
        "hard_policies": [],
        "tenets": [],
        "obligations": [],
    }
    provenance, unresolved = [], []
    try:
        for number, group, rule in _rules(source["text"], allowed, facts):
            candidate[group].append(rule)
            provenance.append(
                {
                    "source": source["name"],
                    "digest": source["digest"],
                    "line": number,
                    "candidate_rule": rule["id"],
                }
            )
        load_governance(candidate)
    except (ValidationError, json.JSONDecodeError) as exc:
        unresolved.append({"source": source["name"], "reason": str(exc)})
    return {
        "version": "0.3",
        "kind": "rego_import",
        "status": "UNRESOLVED" if unresolved else "UNAPPROVED_CANDIDATE",
        "bindings": bindings,
        "bindings_digest": digest(bindings),
        "sources": sources,
        "provenance": provenance,
        "unresolved": unresolved,
        "candidate": None if unresolved else candidate,
    }


def read(path: Path, bindings: dict) -> dict:
    data = path.read_bytes()
    try:
        text = data.decode()
    except UnicodeError as exc:
        raise ValidationError(f"{path}: invalid UTF-8 Rego source") from exc
    return project(
        [{"name": path.name, "digest": bytes_digest(data), "text": text}], bindings
    )


def decisions(source: str, inputs: list[dict], binary: Path | None) -> list[bool]:
    """Evaluate the previously verified fragment in one pinned native OPA process."""
    opa = NativeOPA(binary)
    with TemporaryDirectory() as directory:
        module = Path(directory) / "review.rego"
        module.write_text(source, encoding="utf-8")
        raw = opa._run(
            "eval",
            "--strict-builtin-errors",
            "--format=json",
            "--stdin-input",
            "--data",
            str(module),
            "[allowed | req := input[_]; allowed := data.acac_brownfield.allow with input as req]",
            content=canonical_json(inputs),
        )
    try:
        (result,) = json.loads(raw)["result"]
        (expression,) = result["expressions"]
        values = expression["value"]
        if (
            not isinstance(values, list)
            or len(values) != len(inputs)
            or any(type(v) is not bool for v in values)
        ):
            raise ValueError("expected one Boolean verdict per case")
        return values
    except (ValueError, KeyError, TypeError) as exc:
        raise ValidationError(
            "OPA returned undefined or malformed review decisions"
        ) from exc
