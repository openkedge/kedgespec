"""Concise YAML authoring and explicitly locked local module composition."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from difflib import get_close_matches
from pathlib import Path
from typing import Any

import yaml
from yaml.nodes import MappingNode, SequenceNode

from ..compiler.coverage import PROFILES, load_providers
from ..execution.profiles import POSTGRES_PROFILE, RESTART_PROFILE
from ..expressions import boolean_expression, parse_expression
from ..nir import load_governance
from ..serialization import (
    DocumentLoader,
    ValidationError,
    bytes_digest,
    decode_document,
    digest,
    read_document,
)

VERSION = "kedgespec/v0.8"
LOCK = "kedgespec.lock.json"
GROUPS = ("mandates", "hard_policies", "tenets", "obligations", "budgets")
_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
_OPERATORS = {
    ast.Eq: "eq",
    ast.NotEq: "ne",
    ast.Lt: "lt",
    ast.LtE: "le",
    ast.Gt: "gt",
    ast.GtE: "ge",
    ast.In: "in",
}


@dataclass(frozen=True)
class Source:
    path: str
    module: str
    line: int
    column: int
    end_line: int
    end_column: int
    syntax: str


class SourceError(ValidationError):
    def __init__(self, code: str, source: Source, message: str):
        self.code, self.source = code, source
        super().__init__(
            f"{source.path}:{source.line}:{source.column}: {code} {message}"
        )


def _closed(value: Any, allowed: set[str], required: set[str], label: str) -> dict:
    if not isinstance(value, dict):
        raise ValidationError(f"{label} requires a mapping")
    missing = sorted(required - value.keys())
    unknown = sorted(value.keys() - allowed)
    if missing or unknown:
        issues = [f"missing {', '.join(missing)}"] if missing else []
        for key in unknown:
            hint = get_close_matches(key, sorted(allowed), n=1)
            issues.append(
                f"unknown field {key!r}"
                + (f" (did you mean {hint[0]!r}?)" if hint else "")
            )
        raise ValidationError(f"{label} " + ", ".join(issues))
    return value


def _list(value: Any, label: str) -> list:
    if not isinstance(value, list):
        raise ValidationError(f"{label} requires a YAML sequence")
    return value


def _name(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        raise ValidationError(f"{label} requires a simple identifier")
    return value


def _strings(value: Any, label: str) -> list[str]:
    values = [value] if isinstance(value, str) else _list(value, label)
    if not values or any(not isinstance(item, str) or not item for item in values):
        raise ValidationError(f"{label} requires one or more nonempty strings")
    if len(set(values)) != len(values) or ("*" in values and len(values) > 1):
        raise ValidationError(
            f"{label} requires distinct values and a standalone wildcard"
        )
    return sorted(values)


def _duration(value: Any) -> int:
    if type(value) is int and value > 0:
        return value
    match = (
        re.fullmatch(r"([1-9][0-9]{0,7})(s|m|h)", value)
        if isinstance(value, str)
        else None
    )
    if not match:
        raise ValidationError(
            "duration requires positive seconds or a value such as 30s, 5m or 2h"
        )
    return int(match[1]) * {"s": 1, "m": 60, "h": 3600}[match[2]]


def expression(value: Any, facts: dict, *, boolean: bool = True) -> dict:
    """Parse a closed expression grammar and type-check the resulting canonical node."""
    if type(value) in (int, bool, float):
        tree: ast.AST = ast.Constant(value)
    elif isinstance(value, str) and len(value) <= 2048:
        try:
            tree = ast.parse(value, mode="eval").body
        except (SyntaxError, ValueError, RecursionError) as exc:
            raise ValidationError("invalid restricted expression syntax") from exc
    else:
        raise ValidationError("expression requires a bounded string or scalar literal")

    def kind(node):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id == "fact":
                return facts.get(node.attr)
            if node.value.id == "action":
                return "action_type" if node.attr == "type" else "string"
            if node.value.id == "resource":
                return "resource_id"
        if isinstance(node, ast.Constant):
            return {
                bool: "boolean",
                str: "string",
                int: "integer",
                float: "number",
            }.get(type(node.value))
        return None

    def lower(node, expected=None, depth=0):
        if depth > 32:
            raise ValidationError("expression nesting exceeds 32")
        child = lambda item, selected=None: lower(item, selected, depth + 1)
        if isinstance(node, ast.Constant) and kind(node):
            inferred = kind(node)
            if expected in {
                "number",
                "resource_id",
                "action_type",
                "string",
            } and inferred in {"integer", "string"}:
                inferred = expected
            return {"op": "literal", "type": inferred, "value": node.value}
        if isinstance(node, ast.Name) and node.id in {"true", "false"}:
            return {"op": "literal", "type": "boolean", "value": node.id == "true"}
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id == "fact":
                if node.attr not in facts:
                    hints = get_close_matches(node.attr, sorted(facts), n=1)
                    fix = (
                        f" Use fact.{hints[0]} or declare {node.attr!r} under facts."
                        if hints
                        else " Declare it under facts."
                    )
                    raise ValidationError(f"Unknown fact {node.attr!r}.{fix}")
                return {"op": "fact", "name": node.attr}
            if node.value.id == "action" and node.attr in {
                "type",
                "principal",
                "scope",
            }:
                return {"op": "action", "field": node.attr}
            if node.value.id == "resource" and node.attr == "id":
                return {"op": "resource", "field": "id"}
        if isinstance(node, ast.BoolOp):
            return {
                "op": "and" if isinstance(node.op, ast.And) else "or",
                "args": [child(item) for item in node.values],
            }
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return {"op": "not", "arg": child(node.operand)}
        if (
            isinstance(node, ast.UnaryOp)
            and isinstance(node.op, ast.USub)
            and isinstance(node.operand, ast.Constant)
            and type(node.operand.value) in (int, float)
        ):
            return child(ast.Constant(-node.operand.value), expected)
        if (
            isinstance(node, ast.Compare)
            and len(node.ops) == 1
            and type(node.ops[0]) in _OPERATORS
        ):
            op = _OPERATORS[type(node.ops[0])]
            rhs = node.comparators[0]
            lhs = child(node.left, kind(rhs))
            if op == "in" and isinstance(rhs, (ast.List, ast.Tuple)):
                scalar = parse_expression(lhs, facts).kind
                elements = [child(item, scalar) for item in rhs.elts]
                if any(
                    item["op"] != "literal" or item["type"] != scalar
                    for item in elements
                ):
                    raise ValidationError(
                        "membership requires a homogeneous literal list"
                    )
                return {
                    "op": "in",
                    "args": [
                        lhs,
                        {
                            "op": "literal",
                            "type": f"{scalar}_set",
                            "value": sorted(item["value"] for item in elements),
                        },
                    ],
                }
            return {"op": op, "args": [lhs, child(rhs, kind(node.left))]}
        raise ValidationError("unsupported expression construct")

    result = lower(tree)
    (boolean_expression if boolean else parse_expression)(result, facts)
    return result


def _selector(row: Any, actions: set[str]) -> dict:
    rule = _closed(
        row, {"principals", "actions", "resources", "scopes"}, set(), "selector"
    )
    selected = {
        name: _strings(rule.get(name, "*"), name)
        for name in ("principals", "actions", "resources", "scopes")
    }
    unknown = set(selected["actions"]) - actions - {"*"}
    if unknown:
        raise ValidationError(f"undefined actions {sorted(unknown)}")
    return selected


def _bounded_by(selector: dict, delegation: dict) -> bool:
    return all(
        bounds == ["*"]
        or ("*" not in selector[key] and set(selector[key]) <= set(bounds))
        for key, bounds in delegation.items()
    )


def _requirements(raw: list, facts: dict) -> list[dict]:
    out = []
    for req in raw:
        _closed(
            req,
            {
                "id",
                "kind",
                "fact",
                "source",
                "age",
                "budget",
                "unit",
                "quantity",
                "predicate",
                "approval_type",
                "authority",
            },
            {"id", "kind"},
            "requirement",
        )
        kind = req["kind"]
        expected = {
            "fresh_evidence": {"fact", "source", "age"},
            "reservation": {"budget", "unit", "quantity"},
            "target_precondition": {"predicate"},
            "approval": {"approval_type", "authority"},
        }.get(kind)
        if expected is None or set(req) != expected | {"id", "kind"}:
            raise ValidationError(f"unsupported or incomplete requirement {kind!r}")
        if kind == "fresh_evidence":
            payload = {
                "fact": req["fact"],
                "subject": "action_resource",
                "source_profile": req["source"],
                "max_age_seconds": _duration(req["age"]),
            }
        elif kind == "reservation":
            payload = {
                "budget": req["budget"],
                "unit": req["unit"],
                "scope": "action_resource",
                "quantity": expression(req["quantity"], facts, boolean=False),
            }
        elif kind == "target_precondition":
            payload = {
                "predicate": expression(req["predicate"], facts),
                "scope": "action_resource",
                "boundary": "before_effect",
            }
        else:
            payload = {
                "approval_type": req["approval_type"],
                "authority": req["authority"],
                "binding": "exact_action",
            }
        out.append(
            {"id": _name(req["id"], "requirement id"), "kind": kind, "payload": payload}
        )
    return out


def _action_literals(value: Any, actions: set[str]) -> None:
    if isinstance(value, dict):
        if value.get("op") == "literal" and value.get("type") in {
            "action_type",
            "action_type_set",
        }:
            names = (
                value["value"] if isinstance(value["value"], list) else [value["value"]]
            )
            if set(names) - actions:
                raise ValidationError(
                    f"undefined actions {sorted(set(names) - actions)}"
                )
        for child in value.values():
            _action_literals(child, actions)
    elif isinstance(value, list):
        for child in value:
            _action_literals(child, actions)


def _lower(
    group: str, row: dict, identifier: str, facts: dict, actions: set[str]
) -> dict:
    base: dict = {"id": identifier}
    if group in {"mandates", "hard_policies"}:
        _closed(
            row,
            {"id", "match", "when", "require", "must", "must_not"},
            {"id", "match"},
            group,
        )
        base.update(
            selector=_selector(row["match"], actions),
            requirements=_requirements(
                _list(row.get("require", []), "requirements"), facts
            ),
        )
        if "when" in row:
            base["when"] = expression(row["when"], facts)
        predicates = [keyword for keyword in ("must", "must_not") if keyword in row]
        if group == "mandates" and not predicates:
            return {**base, "modality": "MAY"}
        if group == "hard_policies" and len(predicates) == 1:
            return {
                **base,
                "modality": predicates[0].upper(),
                "condition": expression(row[predicates[0]], facts),
            }
        raise ValidationError("a hard policy needs exactly one of must or must_not")
    if group == "tenets":
        _closed(
            row,
            {
                "id",
                "prefer",
                "over",
                "avoid",
                "when",
                "unless",
                "advice",
                "deviation_justification",
            },
            {"id"},
            group,
        )
        if "prefer" in row and "avoid" in row:
            raise ValidationError("a tenet needs one preference direction")
        base["modality"] = "SHOULD_NOT" if "avoid" in row else "SHOULD"
        first = row.get("prefer", row.get("avoid"))
        if (first is None) != ("over" not in row):
            raise ValidationError(
                "a structured tenet requires both preference patterns"
            )
        if first is not None:
            base.update(
                prefer=expression(first, facts), over=expression(row["over"], facts)
            )
        if "when" in row:
            base["when"] = expression(row["when"], facts)
        if "unless" in row:
            base["exceptions"] = [
                expression(item, facts) for item in _list(row["unless"], "exceptions")
            ]
        for source, target in (
            ("advice", "advisory"),
            ("deviation_justification", "deviation_justification"),
        ):
            if source in row:
                base[target] = row[source]
        return base
    if group == "obligations":
        required = {"id", "after", "outcome", "within", "responsible", "on_violation"}
        _closed(row, required | {"escalate_to"}, required, group)
        base.update(
            trigger=_selector(row["after"], actions),
            outcome=row["outcome"],
            deadline_seconds=_duration(row["within"]),
            violation_disposition=row["on_violation"],
            responsible={"event_principal": True}
            if row["responsible"] == "actor"
            else {"principal": row["responsible"]},
        )
        if "escalate_to" in row:
            base["durable"] = {
                "evidence": "verified_target_recovery",
                "escalation_target": row["escalate_to"],
            }
        return base
    required = {"id", "scope", "unit", "limit", "accounting", "hold_for", "ceilings"}
    _closed(row, required, required, group)
    return {
        **{k: v for k, v in row.items() if k != "hold_for"},
        "ttl_seconds": _duration(row["hold_for"]),
        "release": "verified_target_recovery",
    }


@dataclass(frozen=True)
class Resolution:
    document: dict
    mapping: dict[str, dict]
    lock: dict | None

    def check_capabilities(self, manifest: dict) -> None:
        if self.lock is None or not self.lock["required_capabilities"]:
            return
        active = {
            row["capability"]
            for row in manifest["assignments"]
            if row["status"] == "static_compatible"
        }
        missing = sorted(set(self.lock["required_capabilities"]) - active)
        if missing:
            raise ValidationError(
                f"E_CAPABILITY: declared module capabilities lack a compatible provider: {missing}"
            )

    def explain_gaps(self, manifest: dict) -> list[dict]:
        return [
            {**gap, "source": self.mapping.get(gap["rule"])}
            for gap in manifest["unsupported"]
        ]

    def source_map(self, manifest: dict | None = None) -> dict:
        rows = {rule: {**body, "artifacts": []} for rule, body in self.mapping.items()}
        for edge in (manifest or {}).get("rule_mappings", ()):
            if edge["rule"] in rows:
                rows[edge["rule"]]["artifacts"].append(
                    {"name": edge["artifact"], "target": edge["target"]}
                )
        return {
            "version": "0.8",
            "governance": self.document["revision"],
            "rules": rows,
        }


def _replace(value: Any, inputs: dict, depth: int = 0) -> Any:
    if depth > 40:
        raise ValidationError("module value nesting exceeds the profile")
    if isinstance(value, dict):
        if set(value) == {"param"}:
            name = value["param"]
            if not isinstance(name, str) or name not in inputs:
                raise ValidationError(f"undeclared module parameter {name!r}")
            return inputs[name]
        return {key: _replace(item, inputs, depth + 1) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace(item, inputs, depth + 1) for item in value]
    return value


def _params(raw: Any, incoming: dict) -> dict:
    kinds = {"integer": int, "string": str, "boolean": bool}
    if not isinstance(raw, dict) or not isinstance(incoming, dict):
        raise ValidationError(
            "Module parameters and import inputs must be YAML mappings."
        )
    unknown = sorted(incoming.keys() - raw.keys())
    if unknown:
        raise ValidationError(
            f"Unknown import inputs {unknown}. Use the module's declared parameters {sorted(raw)}."
        )
    result = {}
    for key, definition in raw.items():
        _name(key, "parameter")
        _closed(definition, {"type", "default"}, {"type"}, "parameter")
        kind = definition["type"]
        if not isinstance(kind, str) or kind not in kinds:
            raise ValidationError(
                f"module parameter {key!r} must declare integer, string or boolean"
            )
        if "default" in definition and type(definition["default"]) is not kinds[kind]:
            raise ValidationError(
                f"default for module parameter {key!r} must be {kind}"
            )
        if key not in incoming and "default" not in definition:
            raise ValidationError(f"missing required module parameter {key!r} ({kind})")
        selected = incoming.get(key, definition.get("default"))
        if type(selected) is not kinds[kind]:
            raise ValidationError(f"module parameter {key!r} requires {kind}")
        result[key] = selected
    return result


def _sources(
    tree: MappingNode, text: str, relative: str, module: str
) -> dict[str, list[Source]]:
    locations = {}
    for key, sequence in tree.value:
        if key.value in (*GROUPS, "imports") and isinstance(sequence, SequenceNode):
            locations[key.value] = [
                Source(
                    relative,
                    module,
                    node.start_mark.line + 1,
                    node.start_mark.column + 1,
                    node.end_mark.line + 1,
                    node.end_mark.column + 1,
                    text[node.start_mark.index : node.end_mark.index],
                )
                for node in sequence.value
            ]
    return locations


def resolve(
    path: Path,
    *,
    providers: dict | None = None,
    execution: dict | None = None,
    lock_path: Path | None = None,
    update_lock: bool = False,
    package_pins: list[str] | None = None,
    upgrade_packages: bool = False,
) -> Resolution:
    path = path.resolve()
    baseline = read_document(path)
    if not isinstance(baseline, dict) or baseline.get("api") != VERSION:
        load_governance(baseline)
        return Resolution(baseline, {}, None)
    root = path.parent
    facts: dict[str, str] = {}
    actions: set[str] = set()
    pending: list[tuple] = []
    imports: list[dict] = []
    needs: set[str] = set()

    def collect(
        file: Path,
        alias: str,
        supplied: dict,
        envelopes: tuple,
        chain: tuple[Path, ...],
    ) -> dict:
        if file in chain:
            raise ValidationError(f"cyclic module import at {file.relative_to(root)}")
        if len(chain) >= 12 or len(imports) >= 128:
            raise ValidationError("module graph exceeds its depth or expansion bound")
        data = file.read_bytes()
        if len(data) > 256 * 1024:
            raise ValidationError("authoring file exceeds 256 KiB")
        syntax = data.decode("utf-8")
        raw = decode_document(data, source=str(file))
        relative = file.relative_to(root).as_posix()
        first = Source(relative, alias, 1, 1, 1, 1, "")
        try:
            common = {"api", "kind", "facts", "actions", "imports", "needs", *GROUPS}
            extension = (
                {"module", "version", "parameters"}
                if chain
                else {"unit", "revision", "disclosure"}
            )
            required = (
                {"api", "kind", "module", "version"}
                if chain
                else {"api", "kind", "unit", "revision"}
            )
            _closed(raw, common | extension, required, "declaration")
            if raw["api"] != VERSION or raw["kind"] != (
                "module" if chain else "governance"
            ):
                raise ValidationError("unexpected authoring API or declaration kind")
            tree = yaml.compose(syntax, Loader=DocumentLoader)
            assert isinstance(tree, MappingNode)
            try:
                args = _params(raw.get("parameters", {}), supplied)
            except ValidationError as exc:
                key = next((k for k, _ in tree.value if k.value == "parameters"), tree)
                mark = key.start_mark
                site = Source(
                    relative,
                    alias,
                    mark.line + 1,
                    mark.column + 1,
                    key.end_mark.line + 1,
                    key.end_mark.column + 1,
                    "parameters",
                )
                raise SourceError("INVALID_MODULE_PARAMETERS", site, str(exc)) from exc
            if chain:
                _name(raw["module"], "module")
                if not isinstance(raw["version"], str) or not re.fullmatch(
                    r"[0-9]+\.[0-9]+\.[0-9]+", raw["version"]
                ):
                    raise ValidationError(
                        "module version must be explicit major.minor.patch"
                    )
                imports.append(
                    {
                        "alias": alias,
                        "module": raw["module"],
                        "version": raw["version"],
                        "path": relative,
                        "digest": bytes_digest(data),
                        "parameters": digest(args),
                    }
                )
            locations = _sources(tree, syntax, relative, alias)
            declared = raw.get("facts", {})
            if not isinstance(declared, dict):
                raise ValidationError("facts require a name-to-type mapping")
            for key, value in declared.items():
                if key in facts and facts[key] != value:
                    raise ValidationError(f"incompatible declarations for fact {key!r}")
                facts[key] = value
            actions.update(
                _strings(raw["actions"], "actions") if "actions" in raw else ()
            )
            needs.update(
                _strings(raw["needs"], "provider capabilities")
                if "needs" in raw
                else ()
            )
            for group in GROUPS:
                for index, row in enumerate(_list(raw.get(group, []), group)):
                    pending.append(
                        (group, row, args, envelopes, locations[group][index])
                    )
            used_aliases = set()
            for index, child in enumerate(_list(raw.get("imports", []), "imports")):
                site = locations["imports"][index]
                try:
                    _closed(
                        child,
                        {"as", "source", "version", "inputs", "delegate"},
                        {"as", "source", "version"},
                        "import",
                    )
                    local_alias = _name(child["as"], "import alias")
                    if local_alias in used_aliases:
                        raise ValidationError(f"duplicate import alias {local_alias!r}")
                    used_aliases.add(local_alias)
                    local_path = child["source"]
                    if (
                        not isinstance(local_path, str)
                        or Path(local_path).is_absolute()
                    ):
                        raise ValidationError("modules require local relative paths")
                    target = (file.parent / local_path).resolve()
                    if not target.is_relative_to(root) or not target.is_file():
                        raise ValidationError(
                            "module path escapes the authoring root or is not a file"
                        )
                    delegation = None
                    if "delegate" in child:
                        delegate = _closed(
                            _replace(child["delegate"], args),
                            {"principals", "actions", "resources", "scopes"},
                            {"principals", "actions", "resources", "scopes"},
                            "delegation envelope",
                        )
                        delegation = {
                            key: _strings(value, key) for key, value in delegate.items()
                        }
                    selected = collect(
                        target,
                        f"{alias}.{local_alias}" if alias else local_alias,
                        _replace(child.get("inputs", {}), args),
                        (*envelopes, delegation),
                        (*chain, file),
                    )
                    if selected["version"] != child["version"]:
                        raise ValidationError(
                            f"module {local_alias!r} does not match requested version"
                        )
                except SourceError as exc:
                    if exc.code != "INVALID_MODULE_PARAMETERS":
                        raise
                    raise SourceError("E_IMPORT", site, str(exc)) from exc
                except (ValidationError, TypeError, KeyError) as exc:
                    raise SourceError("E_IMPORT", site, str(exc)) from exc
            return raw
        except SourceError:
            raise
        except (ValidationError, TypeError, KeyError) as exc:
            raise SourceError("E_COMPOSITION", first, str(exc)) from exc

    root_doc = collect(path, "", {}, (), ())
    if "*" in actions:
        raise ValidationError(
            "declare concrete action names before using selector wildcards"
        )
    lowering: dict[str, Any] = {group: [] for group in GROUPS}
    origins: dict[str, dict] = {}
    budget_defs: dict[str, dict] = {}
    for group, raw, args, envelopes, source in pending:
        try:
            row = _replace(raw, args)
            if not isinstance(row, dict) or "id" not in row:
                raise ValidationError("Add a stable id field to this rule.")
            name = _name(row["id"], "rule id")
            identifier = (
                f"{source.module}.{name}"
                if source.module and group != "budgets"
                else name
            )
            normalized = _lower(group, row, identifier, facts, actions)
            _action_literals(normalized, actions)
            if group == "mandates" and any(
                envelope is None or not _bounded_by(normalized["selector"], envelope)
                for envelope in envelopes
            ):
                raise ValidationError(
                    "imported mandate exceeds an explicit delegation envelope"
                )
            origin = {**vars(source), "rule": identifier, "canonical": normalized}
            if group == "budgets":
                if identifier in budget_defs:
                    if budget_defs[identifier] != normalized:
                        raise ValidationError(
                            "repeated shared budget identity has different semantics"
                        )
                    origins[identifier]["additional_loci"].append(origin)
                    continue
                budget_defs[identifier] = normalized
            if identifier in origins:
                first = origins[identifier]
                raise ValidationError(
                    f"duplicate rule identity {identifier!r}. First declared at "
                    f"{first['path']}:{first['line']}:{first['column']}. Use a distinct id."
                )
            origins[identifier] = {**origin, "additional_loci": []}
            lowering[group].append(normalized)
        except (ValidationError, TypeError, KeyError) as exc:
            raise SourceError("E_RULE", source, str(exc)) from exc
    version = (
        "0.6"
        if budget_defs or any("durable" in row for row in lowering["obligations"])
        else "0.2"
    )
    if version == "0.2":
        lowering.pop("budgets")
    document = {
        "version": version,
        "revision": root_doc["revision"],
        "facts": facts,
        **{
            group: sorted(rows, key=lambda row: row["id"])
            for group, rows in lowering.items()
        },
    }
    if "disclosure" in root_doc:
        document["disclosure"] = {"agent_plane": root_doc["disclosure"]}
    try:
        load_governance(document)
    except ValidationError as exc:
        match = re.match(r"\$\.(\w+)\[(\d+)\]", str(exc))
        if match and match[1] in GROUPS:
            row = lowering[match[1]][int(match[2])]
            origin = origins[row["id"]]
            source = Source(**{key: origin[key] for key in Source.__dataclass_fields__})
            raise SourceError("E_TYPE", source, str(exc)) from exc
        raise
    _name(root_doc["unit"], "governance unit")
    configured = (
        []
        if providers is None
        else [
            {**vars(provider), "capability_pin": digest(PROFILES[provider.adapter])}
            for provider in load_providers(providers)
        ]
    )
    body = {
        "version": "0.8",
        "unit": root_doc["unit"],
        "compiler_profile": version,
        "modules": sorted(imports, key=lambda item: item["alias"]),
        "providers": configured,
        "execution": execution,
        "required_capabilities": sorted(needs),
        "declared_actions": sorted(actions),
        "actions": [
            {
                "action": profile.descriptor()["action"],
                "descriptor": profile.descriptor()["id"],
            }
            for profile in (RESTART_PROFILE, POSTGRES_PROFILE)
            if profile.action in actions
        ],
    }
    pinned = lock_path or root / LOCK
    existing = read_document(pinned) if pinned.is_file() else {}
    if isinstance(existing, dict) and "packages" in existing:
        if not isinstance(existing["packages"], list) or not all(
            isinstance(pkg, dict) and isinstance(pkg.get("evidence"), str)
            for pkg in existing["packages"]
        ):
            raise ValidationError("invalid package lock")
        previous = [pkg.get("evidence") for pkg in existing["packages"]]
        if (
            package_pins is not None
            and set(package_pins) != set(previous)
            and not upgrade_packages
        ):
            raise ValidationError("replacing package pins requires --upgrade-packages")
        if package_pins is None:
            package_pins = previous
    if package_pins:
        from .packages import locked

        body["packages"] = locked(package_pins)
    lock = {"id": digest(body), **body}
    if not update_lock and (imports or pinned.exists()):
        if not pinned.is_file():
            raise ValidationError(
                f"missing dependency lock {pinned.name}; run kedgespec lock"
            )
        expected = read_document(pinned)
        if not isinstance(expected, dict):
            raise ValidationError(f"dependency lock {pinned.name} must be a mapping")
        # Validation can run without a provider configuration, while compilation compares it.
        compared = (
            lock
            if providers is not None
            else {
                **lock,
                "providers": expected.get("providers", []),
                "execution": expected.get("execution"),
            }
        )
        if providers is None:
            compared["id"] = digest({k: v for k, v in compared.items() if k != "id"})
        if expected != compared:
            raise ValidationError(
                f"dependency lock drift at {pinned.name}; review and update the lock explicitly"
            )
        lock = expected
    return Resolution(document, origins, lock)


def format_source(path: Path) -> str:
    """Format YAML values deterministically, including canonical quoting of scalars."""
    data = path.read_bytes()
    formatted = yaml.safe_dump(
        decode_document(data, source=str(path)),
        sort_keys=True,
        allow_unicode=True,
        default_flow_style=False,
    )
    header = data.partition(b"\n")[0].decode("utf-8").strip()
    if header.startswith("# yaml-language-server: $schema="):
        return f"{header}\n{formatted}"
    return formatted
