"""Validation, evaluation, compilation and planning commands."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path

from . import developer_cli
from .case import load_case
from .compiler.pipeline import compile_governance
from .compiler.planning import transition
from .evaluation import evaluate
from .importers import cedar as import_cedar
from .importers import harness as import_harness
from .importers import rego as import_rego
from .importers.review import assess
from .importers.review import render as render_assessment
from .language import resolve
from .lifecycle import binding_cli, review, team_cli
from .lifecycle.approval import LocalApproval
from .lifecycle.groups import LocalGroup
from .lifecycle.plan import ACTIVATIONS, create, render, verify_plan
from .lifecycle.records import verify_record
from .lifecycle.runtime import authorize, observe
from .lifecycle.state import StateStore
from .lifecycle.workspace import Workspace, initialize, write_json
from .nir import load_governance
from .reasoning.execution import verify_record as verify_execution_record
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


def _explain_any(value: dict, identifier: str | None) -> None:
    if not isinstance(value, dict) or (
        "records" not in value
        and value.get("kind") not in {"lifecycle_record", "execution_judgment"}
    ):
        _explain(value, identifier)
        return
    records = value.get("records", [value])
    judgments = value.get("judgments", [])
    if judgments:
        _report({"judgments": judgments})
    if not isinstance(records, list):
        raise ValidationError("lifecycle records must be an array")
    for item in records:
        if isinstance(item, dict) and item.get("kind") == "execution_judgment":
            verify_execution_record(item)
        else:
            verify_record(item)
    selected = [
        item for item in records if identifier is None or item["id"] == identifier
    ]
    if identifier is not None and any(item["id"] == identifier for item in judgments):
        _explain({"judgments": judgments}, identifier)
        return
    if identifier is not None and not selected:
        raise ValidationError(f"unknown judgment or lifecycle record {identifier}")
    if identifier is None and judgments:
        _explain({"judgments": judgments}, None)
    for item in selected:
        if item["kind"] == "execution_judgment":
            _explain_execution(item)
            continue
        print(f"{item['event']} [{item['assurance']}]")
        print(f"  Record {item['id']} at {item['at']}")
        print(f"  Workspace {item['workspace']} generation {item['generation']}")
        if item["governance"]:
            print(
                f"  Governance {item['governance']['revision']} ({item['governance']['digest']})"
            )
        if item["plan"]:
            print(f"  Plan {item['plan']}")
        if item["provider"]:
            print(f"  Provider {item['provider']}")
        for key, label in (
            ("artifacts", "Artifact"),
            ("evidence", "Evidence"),
            ("dependencies", "Depends on"),
        ):
            for ref in item[key]:
                print(f"  {label} {ref}")
        print(f"  Grounds {canonical_json(item['detail'])}")
        print(f"  Issuer {item['issuer']}")


def _explain_execution(item: dict) -> None:
    print(f"{item['event']} [{item['assurance']}]")
    print(f"  Judgment {item['id']} at {item['at']}")
    print(f"  Operation {item['operation']['id']} ({item['operation']['digest']})")
    print(f"  Contract {item['contract']}")
    print(
        f"  Governance {item['governance']['revision']} ({item['governance']['source_digest']})"
    )
    for key, label in (
        ("rules", "Rule"),
        ("evidence", "Evidence"),
        ("dependencies", "Depends on"),
    ):
        for ref in item[key]:
            print(f"  {label} {ref}")
    print(f"  Grounds {canonical_json(item['explanation'])}")
    print(f"  Issuer {item['issuer']} ({item['plane']} plane)")


def _json(value: dict) -> None:
    print(json.dumps(value, indent=2, sort_keys=True))


def _lifecycle_args(commands) -> None:
    init = commands.add_parser("init", help="initialize a local governance workspace")
    init.add_argument("--workspace", type=Path, default=Path("."))
    init.add_argument("--unit", default="sre")
    init.add_argument("--environment", default="local")
    init.add_argument("--owner", default="local-operator")
    init.add_argument(
        "--execution",
        action="store_true",
        help="configure the local restart effect profile",
    )
    for name, help_text in (
        ("approve", "record local approval for one exact saved plan"),
        ("apply", "apply a verified and approved local deployment plan"),
        ("refresh", "inspect and persist actual provider observations"),
        ("drift", "compare observed provider state with the recorded deployment"),
        ("recover", "resolve an incomplete local deployment"),
        (
            "authorize",
            "evaluate a proposal under the currently active Cedar generation",
        ),
        ("records", "export the durable lifecycle reasoning journal"),
    ):
        subparser = commands.add_parser(name, help=help_text)
        subparser.add_argument("--workspace", type=Path, required=True)
        if name == "drift":
            developer_cli.add_drift_arguments(subparser)
        if name in {"approve", "apply"}:
            subparser.add_argument("plan_file", type=Path)
        if name == "approve":
            subparser.add_argument("--plan-id", required=True)
            subparser.add_argument("--operator")
        if name == "authorize":
            subparser.add_argument("case", type=Path)
            subparser.add_argument("--planning-revision")
    importer = commands.add_parser(
        "import", help="inspect brownfield governance artifacts"
    )
    kinds = importer.add_subparsers(dest="kind", required=True)
    for kind in ("cedar", "rego", "harness"):
        subtype = kinds.add_parser(kind)
        subtype.add_argument("source_file", type=Path)
        if kind in {"cedar", "rego"}:
            subtype.add_argument("--bindings", type=Path, required=True)
    analyzer = commands.add_parser(
        "analyze",
        help="assess imported policy and harness visibility without deploying",
    )
    analyzer.add_argument("policy_import", type=Path)
    analyzer.add_argument("harness_import", type=Path)
    analyzer.add_argument(
        "--opa-binary", type=Path, help="pinned native OPA for Rego comparison"
    )
    analyzer.add_argument(
        "--inventory",
        type=Path,
        help="reported revisions, decision provenance and rule links",
    )
    analyzer.add_argument(
        "--intended",
        type=Path,
        help="review an intended declaration against the import",
    )
    analyzer.add_argument(
        "--providers", type=Path, help="provider capabilities for migration review"
    )
    analyzer.add_argument("--format", choices=("json", "text"), default="json")


def _lifecycle(args) -> int:
    if args.command == "init":
        workspace = initialize(
            args.workspace,
            unit=args.unit,
            environment=args.environment,
            owner=args.owner,
            execution=args.execution,
        )
        StateStore(workspace).read()
        _json({"status": "INITIALIZED", "workspace": workspace.identity})
        return 0
    if args.command == "import":
        if args.kind in {"cedar", "rego"}:
            importer = import_cedar if args.kind == "cedar" else import_rego
            result = importer.read(args.source_file, read_document(args.bindings))
            _json(result)
            return 3 if result["status"] == "UNRESOLVED" else 0
        _json(import_harness.read(args.source_file))
        return 0
    if args.command == "analyze":
        providers = read_document(args.providers) if args.providers else None
        result = assess(
            read_document(args.policy_import),
            read_document(args.harness_import),
            inventory=read_document(args.inventory) if args.inventory else None,
            intended=resolve(args.intended, providers=providers).document
            if args.intended
            else None,
            providers=providers,
            opa_binary=args.opa_binary,
        )
        if args.format == "text":
            print(render_assessment(result))
        else:
            _json(result)
        return 0
    workspace = Workspace.load(args.workspace)
    if args.command == "approve":
        _json(
            LocalApproval().approve(
                workspace,
                read_document(args.plan_file),
                args.plan_id,
                operator=args.operator,
            )
        )
        return 0
    if args.command == "apply":
        result = LocalGroup(workspace).activate(read_document(args.plan_file))
        _json(result)
        status = result["status"]
        return (
            0
            if status in {"DEPLOYED", "ALREADY_APPLIED", "NO_CHANGES"}
            else 3
            if status == "UNSUPPORTED"
            else 4
        )
    if args.command in {"refresh", "drift"}:
        result = observe(workspace, persist=args.command == "refresh")
        if args.command == "drift":
            additional = developer_cli.reasoning_drift(args)
            if additional:
                result["findings"].extend(additional)
                if (
                    any(row["kind"] != "UNKNOWN_STATE" for row in additional)
                    and result["status"] != "UNKNOWN"
                ):
                    result["status"] = "DRIFT"
                elif result["status"] == "IN_SYNC":
                    result["status"] = "UNKNOWN"
        _json(result)
        return (
            4
            if result["status"] == "UNKNOWN"
            or (args.command == "drift" and result["status"] == "DRIFT")
            else 0
        )
    if args.command == "recover":
        result = LocalGroup(workspace).recover()
        _json(result)
        return 4 if result["status"] == "RECOVERY_REQUIRED" else 0
    if args.command == "authorize":
        case = load_case(read_document(args.case))
        if case.proposal is None:
            raise ValidationError("an active authorization request needs a proposal")
        _json(
            authorize(
                workspace, case.proposal, planning_revision=args.planning_revision
            )
        )
        return 0
    _json({"records": StateStore(workspace).records()})
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="kedgespec")
    try:
        installed = package_version("kedgespec")
    except PackageNotFoundError:
        installed = "uninstalled source checkout"
    parser.add_argument("--version", action="version", version=f"%(prog)s {installed}")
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
    suite = commands.add_parser("test", help="run declarative governance assertions")
    suite.add_argument("spec", type=Path)
    suite.add_argument("suite", type=Path)
    suite.add_argument(
        "--profile", choices=("offline", "disposable-restart"), default="offline"
    )
    suite.add_argument("--providers", type=Path)
    suite.add_argument("--execution", type=Path)
    suite.add_argument("--unit")
    compiler = commands.add_parser(
        "compile", help="compile deterministic cross-plane artifacts"
    )
    compiler.add_argument("spec", type=Path)
    compiler.add_argument("--providers", required=True, type=Path)
    compiler.add_argument("--out", required=True, type=Path)
    compiler.add_argument("--execution", type=Path)
    compiler.add_argument("--unit")
    compiler.add_argument("--lock", type=Path)
    planner = commands.add_parser(
        "plan", help="compare source and compiled artifacts", allow_abbrev=False
    )
    planner.add_argument("before", type=Path, nargs="?")
    planner.add_argument("after", type=Path, nargs="?")
    planner.add_argument("--providers", type=Path)
    planner.add_argument("--workspace", type=Path)
    planner.add_argument("--out", type=Path)
    planner.add_argument("--finite", action="store_true")
    planner.add_argument("--format", choices=("json", "text"), default="json")
    planner.add_argument(
        "--detailed-exitcode",
        action="store_true",
        help="workspace plan exits 0 if clean, 1 on error, 2 for changes, 3 if blocked",
    )
    show = commands.add_parser(
        "show", help="verify and display a saved workspace plan offline"
    )
    show.add_argument("plan_file", type=Path)
    show.add_argument("--format", choices=("text", "json"), default="text")
    planner.add_argument(
        "--review",
        action="store_true",
        help="include a structured change review and replayable witnesses",
    )
    planner.add_argument("--execution", type=Path)
    planner.add_argument(
        "--unit", help="governance unit for effect compilation of normalized source"
    )
    review.arguments(commands)
    _lifecycle_args(commands)
    planner.add_argument("--witness", action="append", type=Path, default=[])
    explain = commands.add_parser(
        "explain", help="explain judgments in a saved evaluation report"
    )
    explain.add_argument("report", type=Path, nargs="?")
    explain.add_argument(
        "--id", dest="identifier", help="select a single judgment by its full ID"
    )
    developer_cli.arguments(commands, explain)
    binding_cli.arguments(commands)
    team_cli.arguments(commands)
    arguments = sys.argv[1:] if argv is None else argv
    detailed = (
        arguments[:1] == ["plan"] or arguments[:2] == ["binding", "plan"]
    ) and "--detailed-exitcode" in arguments
    try:
        args = parser.parse_args(arguments)
    except SystemExit as exc:
        # argparse uses 2 for malformed commands, which means changes in CI mode.
        if detailed and exc.code == 2:
            return 1
        raise

    try:
        if args.command == "team":
            summary, status = team_cli.run(args)
            _json(summary)
            return status
        if args.command in ("binding", "state"):
            summary, status = binding_cli.run(args)
            _json(summary)
            return status
        if args.command == "review":
            summary, status = review.run(args)
            _json(summary)
            return status
        if args.command == "test":
            from .policy_tests import run_suite

            report = run_suite(
                args.spec,
                args.suite,
                providers=args.providers,
                execution=args.execution,
                unit=args.unit,
                profile=args.profile,
            )
            _json(report)
            return 0 if report["status"] == "PASSED" else 1
        if args.command == "show":
            plan = read_document(args.plan_file)
            if isinstance(plan, dict) and plan.get("kind") == "binding_plan":
                from .lifecycle.binding_review import render_saved, verify_saved

                if args.format == "text":
                    print(render_saved(plan))
                else:
                    verify_saved(plan)
                    _json(plan)
            elif args.format == "text":
                print(render(plan))
            else:
                verify_plan(plan)
                _json(plan)
            return 0
        if args.command in developer_cli.COMMANDS:
            preview, status = developer_cli.dispatch(args)
            if isinstance(preview, str):
                print(preview, end="")
            else:
                _json(preview)
            return status
        if args.command == "explain":
            if args.decision:
                _json(developer_cli.explain(args))
            elif args.report:
                _explain_any(read_document(args.report), args.identifier)
            else:
                raise ValidationError("provide a report or a ledger decision")
            return 0
        if args.command in {
            "init",
            "approve",
            "apply",
            "refresh",
            "drift",
            "recover",
            "authorize",
            "records",
            "import",
            "analyze",
        }:
            return _lifecycle(args)
        if args.command == "compile":
            providers = read_document(args.providers)
            execution = read_document(args.execution) if args.execution else None
            source = resolve(
                args.spec, providers=providers, execution=execution, lock_path=args.lock
            )
            unit = args.unit or (source.lock["unit"] if source.lock else None)
            if source.lock and unit != source.lock["unit"]:
                raise ValidationError(
                    "compilation unit differs from the locked authoring unit"
                )
            result = compile_governance(
                source.document, providers, execution=execution, unit=unit
            )
            source.check_capabilities(result.manifest)
            result.write(args.out)
            if source.mapping:
                write_json(
                    args.out / "source.map.json", source.source_map(result.manifest)
                )
            for diagnostic in source.explain_gaps(result.manifest):
                site = diagnostic["source"]
                location = (
                    f"{site['path']}:{site['line']}:{site['column']}"
                    if site
                    else str(args.spec)
                )
                print(
                    f"{location}: {diagnostic['code']} ({diagnostic['rule']}) {diagnostic['detail']}",
                    file=sys.stderr,
                )
            _json(result.manifest)
            return 0 if result.ready or result.external_compatible else 3
        if args.command == "plan":
            if not args.workspace and (args.detailed_exitcode or args.format == "text"):
                raise ValidationError(
                    "--detailed-exitcode and --format text require --workspace"
                )
            witnesses = tuple(read_document(path) for path in args.witness)
            if args.workspace:
                if args.after or args.providers or args.execution or args.unit:
                    raise ValidationError(
                        "workspace plans use the source and providers configured in the workspace"
                    )
                plan = create(
                    Workspace.load(args.workspace),
                    source_path=args.before,
                    witnesses=witnesses,
                    finite=args.finite,
                    include_review=args.review,
                )
            else:
                if not (args.before and args.after and args.providers):
                    planner.error(
                        "source-to-source planning requires two governance files and --providers"
                    )
                providers = read_document(args.providers)
                execution = read_document(args.execution) if args.execution else None
                before = resolve(args.before, providers=providers, execution=execution)
                after = resolve(args.after, providers=providers, execution=execution)
                units = {entry.lock["unit"] for entry in (before, after) if entry.lock}
                if args.unit:
                    units.add(args.unit)
                if len(units) > 1:
                    raise ValidationError(
                        "compare declarations in the same governance unit when generating provider artifacts"
                    )
                plan = transition(
                    before.document,
                    after.document,
                    providers,
                    witnesses=witnesses,
                    finite=args.finite,
                    execution=execution,
                    unit=next(iter(units), None),
                    include_review=args.review,
                )
            if args.out:
                write_json(args.out, plan)
            if args.format == "text":
                print(render(plan))
            else:
                _json(plan)
            if args.detailed_exitcode:
                if plan["disposition"] in ACTIVATIONS:
                    return 2
                return 0 if plan["disposition"] == "NO_CHANGES" else 3
            return 0
        document = resolve(args.spec).document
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
    except (OSError, ValidationError, RecursionError, sqlite3.Error) as exc:
        print(f"kedgespec: {exc}", file=sys.stderr)
        return 1 if detailed else 2
    return 0
