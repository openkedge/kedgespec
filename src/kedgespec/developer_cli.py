"""Developer preview commands for authoring and operational inspection."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

import yaml

from . import interchange, operations_cli
from .diagnostics import authoring_schema, inspect_installation
from .execution.aggregate import usage
from .language import LOCK, format_source, resolve
from .lifecycle.providers import load_generation, read_pointer
from .lifecycle.state import StateStore
from .lifecycle.workspace import Workspace, write_json
from .provider_kit import catalog
from .reasoning.ledger import Context, Ledger, Present, View, modality_error, what_if
from .serialization import ValidationError, read_document

COMMANDS = {
    "fmt",
    "lock",
    "providers",
    "reasoning",
    "budget",
    "obligations",
    "external-duty",
    "opa",
    "interchange",
    "operations",
    "doctor",
    "schema",
}


def arguments(commands, explain) -> None:
    operations_cli.arguments(commands)
    formatter = commands.add_parser(
        "fmt", help="format declarative YAML deterministically"
    )
    formatter.add_argument("spec", type=Path)
    formatter.add_argument("--write", action="store_true")
    lock = commands.add_parser(
        "lock", help="review and pin local modules and provider contracts"
    )
    lock.add_argument("spec", type=Path)
    lock.add_argument("--providers", required=True, type=Path)
    lock.add_argument("--execution", type=Path)
    lock.add_argument("--out", type=Path)
    pins = lock.add_mutually_exclusive_group()
    pins.add_argument("--package-pin", action="append")
    pins.add_argument(
        "--clear-packages",
        action="store_true",
        help="remove all provider package pins with --upgrade-packages",
    )
    lock.add_argument("--upgrade-packages", action="store_true")
    providers = commands.add_parser(
        "providers", help="describe provider capabilities and qualification profiles"
    )
    provider_query = providers.add_subparsers(dest="provider_query")
    qualify = provider_query.add_parser(
        "qualify", help="run a trusted installed wheel's conformance module"
    )
    qualify.add_argument("wheel")
    qualify.add_argument("--sha256", required=True)
    qualify.add_argument("--module", required=True)
    release = provider_query.add_parser(
        "release", help="verify and display a candidate's compatibility matrix"
    )
    release.add_argument("manifest", type=Path)
    release.add_argument("--wheel", type=Path, required=True)
    release.add_argument("--format", choices=("json", "markdown"), default="json")
    enroll = provider_query.add_parser(
        "enroll", help="validate and record a reviewed external provider configuration"
    )
    enroll.add_argument("configuration", type=Path)
    enroll.add_argument("--out", type=Path, required=True)
    inspect = provider_query.add_parser(
        "inspect", help="inspect external coverage from a verified compilation"
    )
    inspect.add_argument("compilation", type=Path)
    doctor = commands.add_parser(
        "doctor", help="check the core installation and selected optional integrations"
    )
    doctor.add_argument(
        "--integration",
        choices=("agents", "langgraph", "opa"),
        action="append",
        default=[],
    )
    doctor.add_argument("--opa-binary", type=Path)
    schema = commands.add_parser("schema", help="print an installed editor schema")
    schema.add_argument("name", choices=("authoring",))
    exchange = commands.add_parser(
        "interchange", help="list or inspect portable record schemas"
    )
    exchange.add_argument("record", type=Path, nargs="?")
    reason = commands.add_parser(
        "reasoning", help="query an existing local reasoning ledger"
    )
    reason.add_argument("--ledger", type=Path)
    reason.add_argument(
        "--format",
        choices=("json", "text"),
        default="json",
        help="render structured answers as readable YAML",
    )
    _view_args(reason)
    query = reason.add_subparsers(dest="query", required=True)
    for name, flag in (
        ("trace", "--operation"),
        ("why-not", "--operation"),
        ("requirements", "--operation"),
        ("dependents", "--rule"),
        ("revalidate", "--decision"),
    ):
        entry = query.add_parser(name)
        entry.add_argument(flag, required=True, dest="identifier")
        if name in {"revalidate", "why-not"}:
            entry.add_argument("--context", type=Path, required=name == "revalidate")
    compare = query.add_parser("compare")
    compare.add_argument("left")
    compare.add_argument("right")
    compare.add_argument("--modality", action="store_true")
    hypothetical = query.add_parser("what-if")
    hypothetical.add_argument("spec", type=Path)
    hypothetical.add_argument("case", type=Path)
    hypothetical.add_argument("--usage", type=Path)
    _view_args(explain)
    explain.add_argument("--ledger", type=Path)
    explain.add_argument("--decision")
    budget = commands.add_parser(
        "budget", help="inspect protected local budget accounting as an operator"
    )
    budget.add_argument("--workspace", type=Path, required=True)
    budget.add_argument("query", choices=("inspect", "reservations"))
    budget.add_argument("budget_id")
    duty = commands.add_parser(
        "obligations", help="inspect durable operator duty and escalation records"
    )
    duty.add_argument("--workspace", type=Path, required=True)
    duty.add_argument("query", choices=("list",))
    duty.add_argument(
        "--status", choices=("pending", "satisfied", "violated", "disputed")
    )
    external = commands.add_parser(
        "external-duty", help="manage receipt-bound KedgeFlow duties"
    )
    verbs = external.add_subparsers(dest="operation", required=True)
    for name in ("enroll", "terms", "sweep", "fulfill", "outbox", "ack"):
        query = verbs.add_parser(name)
        query.add_argument("--consumer", required=True, type=Path)
        if name in ("terms", "fulfill", "ack"):
            query.add_argument("identifier")
        if name in ("enroll", "fulfill"):
            query.add_argument("--environment", required=True)
            query.add_argument("--trust", required=True, type=Path)
        if name == "fulfill":
            query.add_argument("--proof", required=True, type=Path)
    opa = commands.add_parser(
        "opa", help="compile or evaluate the pinned native OPA snapshot profile"
    )
    opa.add_argument("spec", type=Path)
    opa.add_argument("--binary", type=Path)
    opa.add_argument("--out", type=Path)
    opa.add_argument("--case", type=Path)


def add_drift_arguments(parser) -> None:
    _view_args(parser)
    parser.add_argument("--ledger", type=Path)
    parser.add_argument("--compare-decisions", nargs=2, action="append", default=[])
    parser.add_argument("--recorded-support", nargs=2, action="append", default=[])


def reasoning_drift(args) -> list[dict]:
    if not args.compare_decisions and not args.recorded_support:
        return []
    ledger, view = _open_ledger(args.ledger), _view(args)
    findings = []
    for first, second in args.compare_decisions:
        comparison = ledger.compare(first, second, view)
        if comparison["status"] == "ALIGNED_VERDICT_DIVERGENCE":
            findings.append(
                {
                    "kind": "REASONING_DIVERGENCE",
                    "assurance": "ALIGNED_RECORDED_CONTEXT",
                    "judgments": [first, second],
                    "comparison": comparison,
                }
            )
        elif comparison["status"] == "INCOMPLETE_INFORMATION":
            findings.append(
                {
                    "kind": "UNKNOWN_STATE",
                    "assurance": "INCOMPLETE",
                    "detail": "Incomplete reasoning comparison.",
                }
            )
    for prerequisite, conclusion in args.recorded_support:
        result = ledger.why(conclusion, view)
        source = ledger.why(prerequisite, view).get("judgment")
        target = result.get("judgment")
        if (
            source
            and target
            and "summary" in source
            and "summary" in target
            and any(
                link["kind"] == "SUPPORTED_BY"
                and (link["judgment"] or {}).get("id") == prerequisite
                for link in result.get("relationships", ())
            )
        ):
            mismatch = modality_error(source, target)
            if mismatch:
                findings.append(
                    {
                        "kind": "NORMATIVE_MODALITY_DIVERGENCE",
                        "assurance": "STRUCTURAL_ANALYSIS",
                        "judgments": [prerequisite, conclusion],
                        "code": mismatch,
                    }
                )
        if (
            source
            and target
            and "summary" in source
            and "summary" in target
            and source["claim"] == "admission"
            and target["claim"] == "effect_outcome"
            and target["assurance"] == "QUALIFIED_EFFECT_RECEIPT"
            and source["subject"].get("operation")
            and source["subject"].get("operation") == target["subject"].get("operation")
            and source["contract"]
            and target["contract"]
            and source["contract"] != target["contract"]
        ):
            findings.append(
                {
                    "kind": "EXECUTION_INCONSISTENCY",
                    "assurance": "BOUND_CONTRACT_IDENTITIES",
                    "judgments": [prerequisite, conclusion],
                }
            )
    return findings


def _view_args(parser) -> None:
    parser.add_argument("--tenant")
    parser.add_argument("--principal")
    parser.add_argument("--scope", action="append", default=[])
    parser.add_argument("--privileged", action="store_true")


def _view(args) -> View:
    if not args.tenant or not args.principal or not args.scope:
        raise ValidationError(
            "reasoning views require an explicit tenant, principal and scope"
        )
    return View(
        args.tenant, args.principal, frozenset(args.scope), privileged=args.privileged
    )


def _open_ledger(path: Path | None) -> Ledger:
    if path is None or not path.is_file():
        raise ValidationError("an existing --ledger database is required")
    return Ledger(path)


def _context(path: Path) -> Context:
    raw = read_document(path)
    try:
        now = datetime.fromisoformat(raw["now"])
        if now.tzinfo is None:
            raise ValueError("context time requires a timezone")
        return Context(
            now,
            raw["subject"],
            raw["governance"],
            frozenset(raw["trusted_issuers"]),
            {
                (row["type"], row["key"]): Present(
                    row["pin"], row.get("status", "CURRENT")
                )
                for row in raw.get("pins", [])
            },
        )
    except (KeyError, ValueError, TypeError) as exc:
        raise ValidationError(f"invalid reasoning context: {exc}") from exc


def explain(args) -> dict:
    return _open_ledger(args.ledger).why(args.decision, _view(args))


def _reasoning(args) -> dict:
    if args.query == "what-if":
        return what_if(
            resolve(args.spec).document,
            read_document(args.case),
            usage=read_document(args.usage) if args.usage else None,
        )
    ledger, view = _open_ledger(args.ledger), _view(args)
    if args.query == "compare":
        if args.modality:
            a = ledger.why(args.left, view).get("judgment")
            b = ledger.why(args.right, view).get("judgment")
            if not a or not b or "summary" not in a or "summary" not in b:
                return {"status": "INCOMPLETE_INFORMATION"}
            mismatch = modality_error(a, b)
            return (
                {"status": "PROVEN_MODALITY_MISMATCH", "code": mismatch}
                if mismatch
                else {"status": "NO_SUPPORTED_MISMATCH"}
            )
        return ledger.compare(args.left, args.right, view)
    if args.query == "why-not":
        return ledger.why_not(
            args.identifier, view, _context(args.context) if args.context else None
        )
    if args.query == "revalidate":
        return ledger.revalidate(args.identifier, _context(args.context), view)
    method = {
        "trace": ledger.trace,
        "dependents": ledger.dependents,
        "requirements": ledger.requirements,
    }[args.query]
    return {"judgments": method(args.identifier, view)}


def _operational(args) -> dict:
    workspace = Workspace.load(args.workspace)
    store = StateStore(workspace)
    with store.locked():
        state = store.read()
        status, pointer, _ = read_pointer(workspace)
        if status != "ACTIVE" or pointer is None or state["pending"] is not None:
            raise ValidationError("a fully observed local generation is required")
        deployed = state["deployed"]
        if deployed is None or pointer != deployed["pointer"]:
            raise ValidationError("the observed generation is unresolved")
        compilation = load_generation(workspace, pointer)
        database = workspace.path("state_dir") / "restart.sqlite"
        if not database.is_file():
            if args.command == "obligations":
                return {"obligations": []}
            budget = compilation.spec.budgets.get(args.budget_id)
            if budget is None:
                raise ValidationError("unknown active budget")
            return (
                {"reservations": []}
                if args.query == "reservations"
                else {
                    "budget": budget.to_dict(),
                    "committed": 0,
                    "reserved": 0,
                    "available": budget.limit,
                }
            )
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN")
            if args.command == "budget":
                budget = compilation.spec.budgets.get(args.budget_id)
                if budget is None:
                    raise ValidationError("unknown active budget")
                if args.query == "inspect":
                    return usage(db, budget)
                rows = db.execute(
                    "SELECT * FROM capacity_hold WHERE budget=? ORDER BY id",
                    (budget.id,),
                )
                return {"reservations": [dict(row) for row in rows]}
            rows = db.execute("""SELECT d.*, e.state AS escalation_state
                FROM duty d LEFT JOIN escalation e ON e.duty_id=d.id
                ORDER BY deadline,d.id""")
            return {
                "obligations": [
                    {**dict(row), "definition": json.loads(row["definition"])}
                    for row in rows
                    if not args.status or args.status.upper() == row["state"]
                ]
            }


def dispatch(args) -> tuple[dict | str, int]:
    if args.command == "operations":
        return operations_cli.dispatch(args)
    if args.command == "doctor":
        integrations = args.integration + (["opa"] if args.opa_binary else [])
        result = inspect_installation(integrations, opa_binary=args.opa_binary)
        return result, 0 if result["status"] == "READY" else 2
    if args.command == "schema":
        return authoring_schema(), 0
    if args.command == "fmt":
        text = format_source(args.spec)
        if args.write:
            args.spec.write_text(text, encoding="utf-8")
            return {"status": "FORMATTED", "path": str(args.spec)}, 0
        return text, 0
    if args.command == "lock":
        if args.clear_packages and not args.upgrade_packages:
            raise ValidationError("--clear-packages requires --upgrade-packages")
        providers = read_document(args.providers)
        execution = read_document(args.execution) if args.execution else None
        # A new output inherits the workspace pins. Refreshing an existing
        # alternate lock must preserve that lock's own reviewed package set.
        output = args.out or args.spec.parent / LOCK
        result = resolve(
            args.spec,
            providers=providers,
            execution=execution,
            lock_path=output if output.exists() else None,
            update_lock=True,
            package_pins=[] if args.clear_packages else args.package_pin,
            upgrade_packages=args.upgrade_packages,
        )
        if result.lock is None:
            raise ValidationError(
                "dependency locks require the concise authoring profile"
            )
        write_json(output, result.lock)
        return result.lock, 0
    if args.command == "providers":
        if args.provider_query == "qualify":
            from .language.packages import qualify

            report = qualify(args.wheel, args.sha256, args.module)
            return report, 3 if report["missing"] else 0
        if args.provider_query == "release":
            from . import release

            try:
                records = release.catalog(read_document(args.manifest), args.wheel)
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc
            return (
                release.markdown(records) if args.format == "markdown" else records
            ), 0
        if args.provider_query == "enroll":
            from .adapters.kedgeflow.m22 import register
            from .serialization import validate_structure

            config = read_document(args.configuration)
            validate_structure("external-provider-config", config, "0.5")
            if "external_composition" not in config:
                raise ValidationError(
                    "explicit external composition enrollment is required"
                )
            review = register(config)
            write_json(args.out, config)
            return {"status": "VALIDATED_ENROLLMENT", "record": review}, 0
        if args.provider_query == "inspect":
            from .compiler.pipeline import read_compilation
            from .execution.portable import COMPOSITION

            compiled = read_compilation(args.compilation)
            data = compiled.artifacts.get(COMPOSITION)
            return {
                "status": compiled.manifest["deployment_status"],
                "configuration": compiled.manifest.get("execution", {}).get(
                    "configuration"
                ),
                "composition": json.loads(data) if data else None,
                "unsupported": compiled.manifest["unsupported"],
            }, 0 if compiled.external_compatible else 3
        return {"providers": catalog()}, 0
    if args.command == "interchange":
        result = (
            interchange.inspect(read_document(args.record))
            if args.record
            else interchange.capabilities()
        )
        return result, 3 if result.get("status") == "UNSUPPORTED" else 0
    if args.command == "reasoning":
        result = _reasoning(args)
        return (
            yaml.safe_dump(result, sort_keys=True, allow_unicode=True)
            if args.format == "text"
            else result
        ), 0
    if args.command == "external-duty":
        from .adapters.kedgeflow.composition import EffectJournal
        from .adapters.kedgeflow.duties import ExternalDuties
        from .serialization import digest as subject_digest

        if not args.consumer.is_file():
            raise ValidationError("expected an existing private effect journal")
        service = ExternalDuties(
            EffectJournal(args.consumer),
            getattr(args, "trust", None),
            getattr(args, "environment", None),
        )
        if args.operation == "enroll":
            service.enroll()
            return {"status": "ENROLLED", "environment": args.environment}, 0
        if args.operation == "terms":
            terms = service.terms(args.identifier)
            return {"subject": subject_digest(terms), "terms": terms}, 0
        if args.operation == "sweep":
            return {"duties": service.sweep()}, 0
        if args.operation == "outbox":
            return {"events": service.pending()}, 0
        if args.operation == "ack":
            service.acknowledge(args.identifier)
            return {"delivered": args.identifier}, 0
        return service.fulfill(args.identifier, read_document(args.proof)), 0
    if args.command in {"budget", "obligations"}:
        return _operational(args), 0
    from .adapters.opa import NativeOPA, compile_policy
    from .case import load_case

    compiled = compile_policy(resolve(args.spec).document)
    if compiled.gaps:
        return {"status": "ANALYSIS_ONLY", "gaps": compiled.gaps}, 3
    engine = NativeOPA(args.binary)
    engine.prepare(compiled)
    if args.out:
        args.out.write_text(compiled.source, encoding="utf-8")
    if args.case:
        case = load_case(read_document(args.case))
        if case.proposal is None:
            raise ValidationError("native OPA evaluation requires a proposal")
        return engine.authorize(compiled, case.proposal, resolve(args.spec).document), 0
    return {
        "status": "NATIVE_STATIC_COMPATIBLE",
        "projection": compiled.identity,
        "governance": compiled.governance,
    }, 0
