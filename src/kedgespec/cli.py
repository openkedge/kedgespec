"""Validation, evaluation, compilation and planning commands."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .case import load_case
from .compiler.pipeline import compile_governance
from .compiler.planning import transition
from .evaluation import evaluate
from .nir import load_governance
from .serialization import (
    ValidationError,
    canonical_json,
    digest,
    read_document,
    validate_structure,
)


def _report(document: dict) -> dict[str, dict]:
    if not isinstance(document, dict):
        raise ValidationError("expected a judgment object or an evaluation report")
    if "judgments" in document:
        if (
            set(document) != {"judgments"}
            or not isinstance(document["judgments"], list)
            or not document["judgments"]
        ):
            raise ValidationError("report must contain a nonempty judgments array")
        records = document["judgments"]
    else:
        records = [document]

    judgments = {}
    for judgment in records:
        version = (
            judgment.get("version", "0.1") if isinstance(judgment, dict) else "0.1"
        )
        validate_structure("judgment", judgment, version)
        body = {key: value for key, value in judgment.items() if key != "id"}
        identifier = judgment["id"]
        if digest(body) != identifier:
            raise ValidationError(
                f"judgment content does not match identity {identifier}"
            )
        if identifier in judgments:
            raise ValidationError(f"duplicate judgment {identifier}")
        judgments[identifier] = judgment
    return judgments


def _explain(document: dict, identifier: str | None) -> None:
    judgments = _report(document)
    if identifier is not None and identifier not in judgments:
        raise ValidationError(f"unknown judgment {identifier}")
    for item in [judgments[identifier]] if identifier else judgments.values():
        print(f"{item['type']} {item['verdict']} [{item['assurance']}]")
        print(f"  {item['justification']['summary']}")
        print(f"  Judgment {item['id']}")
        revision = item["governance"]
        print(f"  Governance {revision['revision']} ({revision['digest']})")
        print(f"  Subject {canonical_json(item['subject'])}")
        timing = item["temporal_scope"]
        print(f"  Scope {timing['kind']} at {timing['as_of']}")
        if "start" in timing:
            print(f"  Scope start {timing['start']}")
        if "deadline" in timing:
            print(f"  Deadline {timing['deadline']}")
        for rule in item["rule_references"]:
            print(f"  Rule {rule}")
        for observation in item["observation_references"]:
            print(
                f"  Observation {observation['snapshot']}/{observation['fact']} ({observation['status']})"
            )
        for context in item.get("context_references", ()):
            print(f"  Context {context['kind']}/{context['id']} ({context['digest']})")
        for evidence in item["evidence_references"]:
            identity = f" ({evidence['digest']})" if "digest" in evidence else ""
            print(f"  Evidence {evidence['source']}/{evidence['id']}{identity}")
        for requirement in item["outstanding_requirements"]:
            description = (
                f" — {requirement['description']}"
                if "description" in requirement
                else ""
            )
            print(
                f"  Outstanding {requirement['kind']} {requirement['rule']}/{requirement['id']}{description}"
            )
            if "payload" in requirement:
                print(f"    Payload {canonical_json(requirement['payload'])}")
        for diagnostic in item["justification"]["diagnostics"]:
            rule = f" ({diagnostic['rule']})" if "rule" in diagnostic else ""
            print(f"  {diagnostic['code']}{rule} — {diagnostic['message']}")
        for dependency in item["dependencies"]:
            basis = judgments.get(dependency)
            detail = f" ({basis['type']} {basis['verdict']})" if basis else ""
            print(f"  Depends on {dependency}{detail}")
        plane = f" ({item['plane']} plane)" if "plane" in item else ""
        print(f"  Issuer {item['issuer']['id']}{plane}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kedgespec")
    commands = parser.add_subparsers(dest="command", required=True)
    for command, help_text in (
        ("validate", "validate a governance document"),
        ("normalize", "emit canonical NIR and its digest"),
        ("evaluate", "evaluate a proposal, alternative, or committed trace"),
    ):
        subparser = commands.add_parser(command, help=help_text)
        subparser.add_argument("spec", type=Path)
        if command == "evaluate":
            subparser.add_argument("case", type=Path)
    compiler = commands.add_parser(
        "compile", help="compile deterministic cross-plane artifacts"
    )
    compiler.add_argument("spec", type=Path)
    compiler.add_argument("--providers", required=True, type=Path)
    compiler.add_argument("--out", required=True, type=Path)
    planner = commands.add_parser("plan", help="compare source and compiled artifacts")
    planner.add_argument("before", type=Path)
    planner.add_argument("after", type=Path)
    planner.add_argument("--providers", required=True, type=Path)
    planner.add_argument("--witness", action="append", type=Path, default=[])
    explain = commands.add_parser(
        "explain", help="explain judgments in a saved evaluation report"
    )
    explain.add_argument("report", type=Path)
    explain.add_argument(
        "--id", dest="identifier", help="select a single judgment by its full ID"
    )
    args = parser.parse_args(argv)

    try:
        if args.command == "explain":
            _explain(read_document(args.report), args.identifier)
            return 0
        if args.command == "compile":
            result = compile_governance(
                read_document(args.spec), read_document(args.providers)
            )
            result.write(args.out)
            print(json.dumps(result.manifest, indent=2, sort_keys=True))
            return 0 if result.ready else 3
        if args.command == "plan":
            plan = transition(
                read_document(args.before),
                read_document(args.after),
                read_document(args.providers),
                witnesses=tuple(read_document(path) for path in args.witness),
            )
            print(json.dumps(plan, indent=2, sort_keys=True))
            return 0
        document = read_document(args.spec)
        spec = load_governance(document)
        if args.command == "validate":
            print(f"Valid KedgeSpec v{spec.version} governance {spec.revision}")
        elif args.command == "normalize":
            print(canonical_json({"artifact": document, "digest": spec.digest}))
        else:
            case = load_case(read_document(args.case))
            judgments = evaluate(spec, case)
            print(
                json.dumps(
                    {"judgments": [item.to_dict() for item in judgments]},
                    indent=2,
                    sort_keys=True,
                )
            )
    except (OSError, ValidationError, RecursionError) as exc:
        print(f"kedgespec: {exc}", file=sys.stderr)
        return 2
    return 0
