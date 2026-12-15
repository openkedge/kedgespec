"""Opt-in shared journal commands. Connection and trust settings are operator inputs."""

import os
from pathlib import Path

from ..serialization import ValidationError, digest, read_document
from .binding_cli import observer, transport
from .bindings import GatewayGroup, gateway_inputs, targets_match
from .journal import SQLiteJournal, heads
from .postgres import PostgresJournal, backup
from .team import TeamApproval, now_ms, sign
from .workspace import Workspace, write_json


def backend():
    return PostgresJournal(
        os.getenv("KEDGESPEC_JOURNAL_DSN"), os.getenv("KEDGESPEC_CHECKPOINT_DSN")
    )


def verifier_for(args):
    if not os.getenv("KEDGESPEC_TRUST"):
        raise ValidationError("configure an operator trust file")
    return TeamApproval(
        Path(os.environ["KEDGESPEC_TRUST"]),
        [read_document(path) for path in args.proof],
    )


def migration(local):
    rows = local.history()
    if not rows:
        raise ValidationError("nothing to migrate")
    return backup(rows, digest({"origin": rows[0]["id"]}))


def cutover(journal, work, group, inventory):
    audit = journal.audit()
    states = list(heads(journal.history()).values())
    if (
        audit["active"]
        or len(states) != 1
        or states[0]["workspace"] != work.id
        or states[0]["pending"]
    ):
        raise ValidationError(
            "cutover requires one isolated verified binding in this workspace"
        )
    state = states[0]
    from .plan import desired

    _, providers, compiled, resolved = desired(work)

    if (
        not compiled.external_compatible
        or not targets_match(work, providers)
        or digest(compiled.manifest) != state["compilation"]
        or gateway_inputs(work, providers, work.execution(), compiled, resolved)
        != state["inputs"]
        or work.config["owner"] != state["owner"]
    ):
        raise ValidationError("workspace pins differ from restored state")
    proof = group.verify()
    if (
        proof["status"] != "IN_SYNC"
        or proof["observed"]["installed"] != state["verified"]["installed"]
    ):
        raise ValidationError("native authority is not reconciled")
    if (
        set(inventory)
        != {"identity", "at_ms", "holds", "duties", "unknown", "receipts"}
        or inventory["identity"] != state["identity"]
        or type(inventory["at_ms"]) is not int
        or not 0 <= now_ms() - inventory["at_ms"] < 300000
        or any(
            not isinstance(inventory[k], list)
            or any(not isinstance(x, str) or not x for x in inventory[k])
            for k in ("holds", "duties", "unknown", "receipts")
        )
    ):
        raise ValidationError(
            "require a fresh operator inventory scoped to this binding"
        )
    body = {
        "action": "CUTOVER",
        "workspace": work.identity,
        "journal": audit,
        "native": proof,
        "retain": inventory,
    }
    return {"id": digest(body), **body}


def promotion(staging, production):
    from .plan import desired
    from .review import fingerprint

    def pins(work):
        _, providers, compiled, resolved = desired(work)
        result = fingerprint(work, providers, compiled, resolved)
        result.pop("workspace")
        return result

    left, right = pins(staging), pins(production)
    if (
        staging.config["unit"] != production.config["unit"]
        or staging.config["environment"] == production.config["environment"]
    ):
        raise ValidationError("promotion needs one unit across two environments")
    if left != right:
        raise ValidationError("promotion input pins differ")
    return {
        "status": "INPUTS_MATCH",
        "source": staging.identity,
        "target": production.identity,
        "inputs": left,
        "next": "reobserve and approve a fresh destination plan",
    }


def arguments(commands):
    actions = commands.add_parser(
        "team", help="manage signed shared deployments"
    ).add_subparsers(dest="verb", required=True)
    for verb in (
        "init",
        "audit",
        "sign",
        "backup",
        "migrate",
        "restore",
        "cutover",
        "promote",
        "monitor",
        "evidence",
    ):
        sub = actions.add_parser(verb)
        if verb in ("backup", "migrate", "sign"):
            sub.add_argument("--out", type=Path, required=True)
        if verb == "sign":
            for name in ("actor", "role", "environment", "subject"):
                sub.add_argument("--" + name, required=True)
            sub.add_argument("--key", required=True, type=Path)
            sub.add_argument("--seconds", type=int, default=600)
        if verb == "migrate":
            sub.add_argument("--local", type=Path, required=True)
        if verb == "restore":
            sub.add_argument("--snapshot", required=True, type=Path)
            sub.add_argument("--id", required=True)
        if verb in ("cutover", "monitor"):
            for key in ("workspace", "observer", "control", "inventory"):
                sub.add_argument("--" + key, type=Path, required=True)
        if verb == "cutover":
            sub.add_argument("--local", type=Path)
            sub.add_argument("--enable")
            sub.add_argument("--proof", action="append", default=[], type=Path)
        if verb == "evidence":
            sub.add_argument("--inventory", type=Path, required=True)
            sub.add_argument("--reference", required=True)
        if verb == "monitor":
            sub.add_argument("--operator", required=True)
        if verb == "promote":
            sub.add_argument("source", type=Path)
            sub.add_argument("target", type=Path)


def run(args):
    if args.verb == "evidence":
        from .monitor import evidence

        return evidence(read_document(args.inventory), args.reference), 0
    if args.verb == "sign":
        if not 0 < args.seconds <= 3600 or args.key.stat().st_mode & 0o077:
            raise ValidationError(
                "use a private key file and a lifetime up to one hour"
            )
        now = now_ms()
        key = args.key.read_bytes()
        if len(key) != 32:
            raise ValidationError("expected raw 32-byte Ed25519 private key")
        proof = sign(
            key,
            args.actor,
            args.role,
            args.environment,
            args.subject,
            issued=now,
            expires=now + 1000 * args.seconds,
        )
        write_json(args.out, proof)
        return proof["claims"], 0
    if args.verb == "promote":
        return promotion(Workspace.load(args.source), Workspace.load(args.target)), 0
    if args.verb in ("backup", "migrate"):
        snapshot = (
            migration(SQLiteJournal(args.local))
            if args.verb == "migrate"
            else backend().export()
        )
        write_json(args.out, snapshot)
        return {k: snapshot[k] for k in ("id", "lineage", "head")}, 0
    journal = backend()
    if args.verb == "init":
        return journal.initialize(), 0
    if args.verb == "restore":
        snapshot = read_document(args.snapshot)
        if snapshot.get("id") != args.id:
            raise ValidationError("backup identity differs")
        return journal.initialize(snapshot), 0
    if args.verb == "audit":
        audit = journal.audit()
        return audit, 0 if audit["active"] else 3
    work = Workspace.load(args.workspace)
    if work.config["approval"] != "ed25519_team":
        raise ValidationError("requires an enrolled team workspace")
    group = GatewayGroup(
        work, journal, transport(args.control), observer(args.observer)
    )
    inventory = read_document(args.inventory)
    if args.verb == "monitor":
        from .monitor import monitor

        report = monitor(group, inventory, args.operator)
        return report, 3 if report["findings"] else 0
    proposal = cutover(journal, work, group, inventory)
    if not args.enable:
        return proposal, 0
    if args.enable != proposal["id"]:
        raise ValidationError("restore review changed")
    approval = verifier_for(args).authorize(
        work.config["environment"], args.enable, ("reviewer", "recovery")
    )
    audit = proposal["journal"]
    if audit["checkpoint"] is None:
        if not args.local:
            raise ValidationError("initial migration requires its local origin")
        source = SQLiteJournal(args.local)
        snapshot = migration(source)
        if snapshot["lineage"] != audit["lineage"] or snapshot["head"] != audit["head"]:
            raise ValidationError("local origin mismatch")
        source.seal(snapshot["head"], audit["instance"])
    return journal.enable(audit, {"review": proposal, "approval": approval}), 0
