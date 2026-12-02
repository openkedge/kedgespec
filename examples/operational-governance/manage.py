"""Operator CLI for a persisted disposable configuration deployment."""

import argparse
import json
import os
import sys
from pathlib import Path
from secrets import token_bytes

from kedgespec.execution.extension import registration_pin
from kedgespec.execution.operations import Operation
from kedgespec.language import resolve
from kedgespec.operations_cli import load_credential
from kedgespec.serialization import ValidationError, bytes_digest, read_document

EXAMPLES = Path(__file__).resolve().parents[1]
EXTENSION = EXAMPLES / "extensible-governed-execution"
# The application selects an installed implementation. Configuration never supplies a module path.
sys.path.insert(0, str(EXTENSION))
from provider import ConfigurationProvider, install_registry, registration


def _secret(path):
    with os.fdopen(
        os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
    ) as handle:
        value = token_bytes(32)
        handle.write(value)
        return value


def initialize(root):
    root.mkdir(mode=0o700, parents=False)
    state = root / "state"
    state.mkdir(mode=0o700)
    (root / "identity").mkdir(mode=0o700)
    source = EXTENSION / "governance.yaml"
    root.joinpath("governance.yaml").write_bytes(source.read_bytes())
    root.joinpath("projections.yaml").write_bytes(
        (EXAMPLES / "cross-plane-sre" / "providers.yaml").read_bytes()
    )
    evidence = bytes_digest((EXTENSION / "qualification.json").read_bytes())
    record = registration(evidence)
    pin = registration_pin(*record[1:])
    (root / "installation.json").write_text(
        json.dumps({"approved": pin, "record": record}, indent=2)
    )
    provider = reopen(root, create=True)
    actor = _secret(root / "identity/workload.key")
    approver = _secret(root / "identity/approver.key")
    provider.target.enroll("developer", "local-fixture", actor)
    provider.enroll_approver("change-owner", "sandbox", approver)
    for name in ("test-config", "protected-config"):
        provider.seed(name)
    document = resolve(root / "governance.yaml").document
    return {"status": "INITIALIZED", "plan": provider.plan(document)}


def reopen(root, *, create=False):
    if not create and not (root / "state/configuration.sqlite").is_file():
        raise ValidationError("configuration state is unavailable")
    installed = read_document(root / "installation.json")
    registry = install_registry(installed["record"], {installed["approved"]})
    return ConfigurationProvider(
        root / "state/configuration.sqlite",
        registry,
        read_document(root / "projections.yaml"),
    )


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("workspace", type=Path)
    commands = result.add_subparsers(dest="command", required=True)
    for name in (
        "init",
        "plan",
        "activate",
        "approvals",
        "deployment",
        "review",
        "decide",
        "invoke",
        "reconcile",
    ):
        command = commands.add_parser(name)
        if name in {"plan", "activate"}:
            command.add_argument("--source", type=Path)
        if name == "activate":
            command.add_argument("--plan-id", required=True)
        if name in {"review", "decide"}:
            command.add_argument("request")
        if name == "decide":
            command.add_argument("decision", choices=["GRANTED", "DENIED", "REVOKED"])
        if name in {"invoke", "reconcile"}:
            command.add_argument("operation")
        if name == "invoke":
            command.add_argument("--resource", default="test-config")
            command.add_argument(
                "--value", help="initial proposal value, required for a new operation"
            )
            command.add_argument("--state-version", type=int, default=0)
            command.add_argument("--approval", action="append", default=[])
    return result


def run(args):
    root = args.workspace.resolve()
    if args.command == "init":
        return initialize(root)
    if (
        args.command == "deployment"
        and not (root / "state/configuration.sqlite").is_file()
    ):
        return {"status": "UNKNOWN", "reason": "TARGET_UNAVAILABLE"}
    provider = reopen(root)
    if args.command == "deployment":
        return provider.adoption()
    if args.command in {"plan", "activate"}:
        document = resolve(args.source or root / "governance.yaml").document
        return (
            provider.plan(document)
            if args.command == "plan"
            else provider.activate(document, args.plan_id)
        )
    if args.command in {"approvals", "review", "decide"}:
        credential = load_credential(root / "identity/approver.key")
        authority, scope = "change-owner", "sandbox"
        if args.command == "approvals":
            return provider.inspect_approvals(authority, scope, credential)
        review = provider.review_approval(args.request, authority, scope, credential)
        if args.command == "review" or review["status"] != "FOUND":
            return review
        return provider.decide(
            args.request,
            Operation(review["operation"]),
            credential,
            decision=args.decision,
        )
    credential = load_credential(root / "identity/workload.key")
    principal, workload, scope = "developer", "local-fixture", "sandbox"
    operation = provider.load_original(
        args.operation, principal, workload, scope, credential
    )
    if args.command == "reconcile":
        return (
            provider.reconcile(operation, credential)
            if operation
            else {"status": "UNKNOWN", "reason": "NO_SCOPED_ORIGINAL"}
        )
    if operation is None:
        if args.value is None:
            raise ValidationError("a new operation requires --value")
        operation = provider.construct(
            id=args.operation,
            principal=principal,
            workload=workload,
            scope=scope,
            resource=args.resource,
            incarnation="test-incarnation",
            state_version=args.state_version,
            parameters={"value": args.value},
        )
    elif args.value is not None:
        raise ValidationError("an existing operation uses only its saved parameters")
    return provider.invoke(operation, credential, grants=args.approval)


if __name__ == "__main__":
    os.umask(0o077)
    try:
        print(json.dumps(run(parser().parse_args()), indent=2))
    except (OSError, ValidationError) as error:
        print(f"operational-governance: {error}", file=sys.stderr)
        raise SystemExit(2) from error
