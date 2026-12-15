"""Operator-selected transports stay outside untrusted workspace inputs."""

import os
import socket
from pathlib import Path

from ..adapters.kedgeflow.native import LocalPeer
from ..serialization import (
    ValidationError,
    canonical_json,
    decode_document,
    read_document,
)
from .bindings import ACTIONS, GatewayGroup
from .journal import SQLiteJournal, heads
from .workspace import Workspace, write_json


def transport(path):
    # A private, operator-owned broker forwards one frame over its authenticated
    # native session. It holds all mTLS, OAuth and DPoP credentials.
    def send(request):
        if (
            not path.is_absolute()
            or path.is_symlink()
            or not path.is_socket()
            or path.parent.stat().st_uid != os.getuid()
            or path.parent.stat().st_mode & 0o077
            or path.stat().st_uid != os.getuid()
        ):
            raise ValidationError(
                "control requires an operator-owned socket in a private directory"
            )
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(15)
            client.connect(str(path))
            client.sendall(canonical_json(request).encode() + b"\n")
            with client.makefile("rb") as stream:
                data = stream.readline(4 * 1024 * 1024 + 1)
                if len(data) > 4 * 1024 * 1024 or not data.endswith(b"\n"):
                    raise ValidationError("invalid gateway reply")
                return decode_document(data, source="gateway proxy")

    return send


def observer(path):
    raw = read_document(path)
    try:
        return LocalPeer(
            **{**raw, "psql": Path(raw["psql"]), "socket": Path(raw["socket"])}
        ).authority
    except (TypeError, KeyError) as exc:
        raise ValidationError("invalid writer observer configuration") from exc


def arguments(commands):
    for name, choices in (
        ("state", ("list", "show")),
        ("binding", ("plan", "apply", "recover", "drift")),
    ):
        parser = commands.add_parser(
            name,
            help="inspect managed state"
            if name == "state"
            else "manage one enrolled KedgeFlow gateway",
        )
        subs = parser.add_subparsers(dest="verb", required=True)
        for verb in choices:
            sub = subs.add_parser(verb)
            sub.add_argument("--workspace", type=Path, required=True)
            sub.add_argument("--journal", type=Path)
            if verb in ("apply", "recover"):
                sub.add_argument("--proof", type=Path, action="append", default=[])
            if verb == "show":
                sub.add_argument("address")
            if name == "binding":
                sub.add_argument("--control", type=Path, required=True)
                sub.add_argument("--observer", type=Path, required=True)
            if verb in ("plan", "apply"):
                sub.add_argument("--signed", type=Path)
                sub.add_argument(
                    "--assessment", type=Path, help="bind an analyze report to adoption"
                )
                sub.add_argument("--move-from")
                sub.add_argument("--handoff", type=Path)
            if verb == "plan":
                sub.add_argument(
                    "--adopt-only",
                    action="store_true",
                    help="require an existing matching installation and forbid provider writes",
                )
                sub.add_argument("--out", type=Path)
                sub.add_argument("--detailed-exitcode", action="store_true")
            if verb == "apply":
                sub.add_argument("plan_file", type=Path)
                sub.add_argument("--plan-id", required=True)
                sub.add_argument("--operator")


def run(args):
    work = Workspace.load(args.workspace)
    if "binding" not in work.config:
        raise ValidationError("requires a v0.5 external deployment workspace")
    shared = work.config["approval"] == "ed25519_team"
    if shared:
        from .team_cli import backend

        if args.journal:
            raise ValidationError("team workspace requires its enrolled backend")
        journal = backend()
    else:
        journal = SQLiteJournal(
            args.journal or work.path("state_dir") / "bindings.sqlite"
        )
    if args.command == "state":
        history = journal.history()
        rows = list(heads(history).values())
        if args.verb == "list":
            return {
                "bindings": [
                    {
                        key: row[key]
                        for key in (
                            "address",
                            "identity",
                            "workspace",
                            "owner",
                            "generation",
                            "pending",
                        )
                    }
                    for row in rows
                ]
            }, 0
        for row in rows:
            if row["address"] == args.address:
                return {
                    "binding": row,
                    "history": [
                        {"event": event["event"], "id": event["id"]}
                        for event in history
                        if event["state"]["identity"] == row["identity"]
                    ],
                }, 0
        raise ValidationError("unknown binding address")

    def approve(workspace, plan):
        if not args.operator or not args.operator.strip() or plan["id"] != args.plan_id:
            raise ValidationError("explicit operator and exact plan ID required")
        return {
            "mechanism": "local_explicit",
            "operator": args.operator,
            "plan": args.plan_id,
        }

    verifier = approve
    if shared and args.verb in ("apply", "recover"):
        from .team_cli import verifier_for

        verifier = verifier_for(args)
        if args.verb == "apply" and args.plan_id != read_document(args.plan_file).get(
            "id"
        ):
            raise ValidationError("exact reviewed plan ID required")
    assessment = None
    if getattr(args, "assessment", None):
        assessment = read_document(args.assessment)
        if not isinstance(assessment, dict):
            raise ValidationError("expected a saved assessment object")
    group = GatewayGroup(
        work,
        journal,
        transport(args.control),
        observer(args.observer),
        signed=read_document(args.signed) if getattr(args, "signed", None) else None,
        assessment=assessment,
        move_from=getattr(args, "move_from", None),
        handoff=read_document(args.handoff) if getattr(args, "handoff", None) else None,
        approval=verifier,
    )
    if args.verb == "plan":
        plan = group.propose(adopt_only=args.adopt_only)
        if args.out:
            write_json(args.out, plan)
        action = plan["disposition"]
        return (
            plan,
            0
            if not args.detailed_exitcode or action == "NO_CHANGES"
            else 2
            if action in ACTIONS
            else 3,
        )
    if args.verb == "apply":
        result = group.activate(read_document(args.plan_file))
    elif args.verb == "recover":
        result = group.recover()
    else:
        result = group.verify()
    return result, 0 if result["status"] in (
        "IN_SYNC",
        "DEPLOYED",
        "NO_CHANGES",
        "NO_RECOVERY_NEEDED",
    ) else 3
