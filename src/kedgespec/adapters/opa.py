"""Native OPA projection for closed Boolean snapshot authorization."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from ..case import Case, Proposal
from ..compiler.analysis import MandatoryRule
from ..evaluation import evaluate
from ..evidence import inspect_snapshot
from ..expressions import Expression
from ..nir import HardModality, HardPolicy, load_governance
from ..provider_kit import Manifest, conformance
from ..serialization import ValidationError, canonical_json, check_json, digest

VERSION = "1.23.0"
PACKAGE = "data.kedgespec.authorization.decision"
MANIFEST = Manifest(
    "opa",
    VERSION,
    "authorization",
    ("0.1", "0.2"),
    (
        "stateful_effects_uncovered",
        "boolean_snapshot",
        "default_deny",
        "explicit_prohibition",
    ),
    "typed KedgeSpec snapshot and selectors",
    "authorization verdict and source rule IDs",
    (),
    (
        "operator-pinned native executable",
        "caller-supplied snapshot carries snapshot assurance",
    ),
    "independent_native_snapshot_authorization",
    "KedgeSpec authorization verdicts",
)
_SUPPORTED = {"literal", "fact", "and", "or", "not"}


@dataclass(frozen=True)
class Projection:
    source: str
    facts: tuple[str, ...]
    rules: tuple[str, ...]
    governance: dict
    gaps: tuple[dict, ...]

    @property
    def identity(self):
        return digest(
            {
                "rego": self.source,
                "facts": list(self.facts),
                "rules": list(self.rules),
                "governance": self.governance,
            }
        )


def _supported(expr: Expression) -> bool:
    return (
        expr.kind == "boolean"
        and expr.op in _SUPPORTED
        and all(_supported(item) for item in expr.args)
    )


class _Rego:
    def __init__(self):
        self.lines = ["package kedgespec.authorization", ""]
        self.index = 0

    def rule(self, head: str, terms: list[str]) -> None:
        self.lines.append(f"{head} if {{")
        self.lines.extend(f"    {item}" for item in terms or ["true"])
        self.lines.append("}")

    def expression(self, expr: Expression) -> tuple[str, str]:
        n = self.index
        self.index += 1
        yes, no = f"true_{n}", f"false_{n}"
        if expr.op == "literal":
            self.lines.extend(
                [
                    f"{yes} := {str(expr.operand).lower()}",
                    f"{no} := {str(not expr.operand).lower()}",
                ]
            )
        elif expr.op == "fact":
            value = f"input.facts[{canonical_json(expr.operand)}]"
            self.rule(yes, [f"{value} == true"])
            self.rule(no, [f"{value} == false"])
        else:
            parts = [self.expression(item) for item in expr.args]
            if expr.op == "not":
                self.rule(yes, [parts[0][1]])
                self.rule(no, [parts[0][0]])
            else:
                both, either = (yes, no) if expr.op == "and" else (no, yes)
                first, second = (0, 1) if expr.op == "and" else (1, 0)
                self.rule(both, [part[first] for part in parts])
                for part in parts:
                    self.rule(either, [part[second]])
        return yes, no


def _selectors(rule: MandatoryRule) -> list[str]:
    return [
        f"input.action[{canonical_json(field)}] in {canonical_json(sorted(labels))}"
        for field, labels in (
            ("principal", rule.selector.principals),
            ("type", rule.selector.actions),
            ("resource", rule.selector.resources),
            ("scope", rule.selector.scopes),
        )
        if labels != {"*"}
    ]


def compile_policy(document: dict) -> Projection:
    spec = load_governance(document)
    rules: tuple[MandatoryRule, ...] = (*spec.mandates, *spec.hard_policies)
    gaps = []
    if (
        spec.version not in MANIFEST.semantic_profiles
        or spec.budgets
        or spec.obligations
    ):
        gaps.append({"rule": "$source", "code": "UNSUPPORTED_RUNTIME_SEMANTICS"})
    referenced: set[str] = set()
    renderer = _Rego()
    renderer.lines.extend(
        [
            "default granted := false",
            "default possible_grant := false",
            "default forbidden := false",
            "default possible_forbid := false",
            "matched contains id if { some id in []; id == false }",
        ]
    )
    for rule in sorted(rules, key=lambda item: item.id):
        conds = [rule.when, *([rule.condition] if isinstance(rule, HardPolicy) else [])]
        if rule.requirements or not all(_supported(expr) for expr in conds):
            gaps.append({"rule": rule.id, "code": "UNSUPPORTED_MANDATORY_SEMANTICS"})
            continue
        terms = _selectors(rule)
        ref = canonical_json(rule.id)
        renderer.rule(f"matched contains {ref}", terms)
        yes, no = renderer.expression(rule.when)
        if not isinstance(rule, HardPolicy):
            renderer.rule("granted", [*terms, yes])
            renderer.rule("possible_grant", [*terms, f"not {no}"])
        else:
            passing, failing = renderer.expression(rule.condition)
            violation, safe = (
                (passing, failing)
                if rule.modality == HardModality.MUST_NOT
                else (failing, passing)
            )
            renderer.rule("forbidden", [*terms, yes, violation])
            renderer.rule("possible_forbid", [*terms, f"not {no}", f"not {safe}"])
        from ..compiler.analysis import analyze_rule

        referenced.update(analyze_rule(rule).facts)
    renderer.lines.extend(
        [
            'verdict := "NOT_AUTHORIZED" if { forbidden }',
            'else := "NOT_AUTHORIZED" if { not possible_grant }',
            'else := "AUTHORIZED_AT_SNAPSHOT" if { granted; not possible_forbid }',
            'else := "UNDETERMINED"',
            'decision := {"verdict": verdict, "rules": sort(matched)}',
        ]
    )
    return Projection(
        "\n".join(renderer.lines) + "\n",
        tuple(sorted(referenced)),
        tuple(sorted(rule.id for rule in rules)),
        {"revision": spec.revision, "digest": spec.digest},
        tuple(gaps),
    )


class NativeOPA:
    manifest = MANIFEST

    def __init__(self, executable: Path | None = None):
        resolved = executable or shutil.which("opa")
        if not resolved:
            raise ValidationError(f"BLOCKED_ENVIRONMENT: OPA {VERSION} is missing")
        self.executable = Path(resolved).resolve()
        result = self._run("version")
        if f"Version: {VERSION}" not in result.splitlines():
            raise ValidationError(f"BLOCKED_ENVIRONMENT: OPA {VERSION} is required")

    def _run(self, *args: str, content: str | None = None) -> str:
        try:
            result = subprocess.run(
                [str(self.executable), *args],
                input=content,
                text=True,
                timeout=10,
                capture_output=True,
                check=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            detail = getattr(exc, "stderr", None) or str(exc)
            raise ValidationError(f"Native OPA failed closed: {detail[:400]}") from exc
        return result.stdout

    def compile(self, governance: dict) -> Projection:
        return compile_policy(governance)

    def prepare(self, projection: Projection) -> Projection:
        if projection.gaps:
            raise ValidationError("OPA projection has unsupported mandatory coverage")
        with TemporaryDirectory() as temp:
            path = Path(temp) / "policy.rego"
            path.write_text(projection.source, encoding="utf-8")
            self._run("check", "--strict", str(path))
        return projection

    def authorize(
        self, projection: Projection, proposal: Proposal, document: dict
    ) -> dict:
        if projection.gaps or projection.identity != compile_policy(document).identity:
            raise ValidationError("unverified or unsupported OPA artifact")
        check_json(proposal.action)
        if set(proposal.action) != {"type", "principal", "scope", "resource"} or any(
            not isinstance(value, str) or not value
            for value in proposal.action.values()
        ):
            raise ValidationError("native OPA requires an exact typed action envelope")
        spec = load_governance(document)
        snapshot = inspect_snapshot(spec, proposal.snapshot, proposal.action)
        if not snapshot.valid:
            return {
                "verdict": "INVALID_EVIDENCE",
                "rules": [],
                "assurance": "REFERENCE_INPUT_VALIDATION",
            }
        values = {
            name: snapshot.values[name]
            for name in projection.facts
            if name in snapshot.values
        }
        with TemporaryDirectory() as temp:
            path = Path(temp) / "policy.rego"
            path.write_text(projection.source, encoding="utf-8")
            stdout = self._run(
                "eval",
                "--strict-builtin-errors",
                "--format=json",
                "--data",
                str(path),
                "--stdin-input",
                PACKAGE,
                content=canonical_json({"action": proposal.action, "facts": values}),
            )
        try:
            rows = json.loads(stdout)["result"]
            (row,) = rows
            (expression,) = row["expressions"]
            decision = expression["value"]
            if not isinstance(decision, dict) or set(decision) != {"verdict", "rules"}:
                raise ValueError("unexpected decision fields")
            verdict = decision["verdict"]
            rules = decision["rules"]
            if not isinstance(verdict, str) or verdict not in {
                "AUTHORIZED_AT_SNAPSHOT",
                "NOT_AUTHORIZED",
                "UNDETERMINED",
            }:
                raise ValueError("unrecognized verdict")
            if (
                not isinstance(rules, list)
                or any(not isinstance(rule, str) or rule not in projection.rules for rule in rules)
                or len(set(rules)) != len(rules)
            ):
                raise ValueError("invalid source rule references")
        except (KeyError, ValueError, TypeError) as exc:
            raise ValidationError(
                "OPA returned an undefined or malformed decision"
            ) from exc
        return {
            **decision,
            "assurance": "NATIVE_PROVIDER",
            "provider": f"opa/{VERSION}",
            "projection": projection.identity,
            "governance": projection.governance,
        }


def qualify(engine: NativeOPA, document: dict, cases: Mapping[str, Proposal]):
    compilation = engine.prepare(engine.compile(document))
    spec = load_governance(document)

    def differential(name):
        case = cases[name]
        expected = next(
            j.verdict
            for j in evaluate(spec, Case(case, version="0.2"))
            if j.type == "authorization"
        )
        return engine.authorize(compilation, case, document)["verdict"] == expected

    def failure():
        damaged = Projection(
            "illegal {",
            compilation.facts,
            compilation.rules,
            compilation.governance,
            (),
        )
        try:
            engine.prepare(damaged)
        except ValidationError:
            return True
        return False

    def tenets():
        new = {**document, "tenets": [], "revision": "preference-only"}
        return engine.compile(new).source == compilation.source

    from functools import partial

    runs: dict[str, Callable[[], bool]] = {
        name: partial(differential, name) for name in cases
    }
    runs.update(
        {
            "tenet_non_interference": tenets,
            "determinism": lambda: engine.compile(document) == compilation,
            "provider_lifecycle": lambda: engine.prepare(compilation) == compilation,
            "evaluation_failure": failure,
            "provenance": lambda: bool(
                engine.authorize(compilation, cases["predicate"], document)["rules"]
            ),
        }
    )
    return conformance(engine.manifest, runs)
