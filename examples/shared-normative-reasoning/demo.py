"""Explain a shared-capacity decision across three independent plane records."""

from argparse import ArgumentParser
from contextlib import nullcontext
from copy import deepcopy
from datetime import timedelta
from pathlib import Path
from runpy import run_path
from tempfile import TemporaryDirectory

from kedgespec.case import Proposal
from kedgespec.lifecycle.runtime import active_harness
from kedgespec.lifecycle.workspace import write_json
from kedgespec.reasoning.ingest import project
from kedgespec.reasoning.ledger import (
    Context,
    Ledger,
    Present,
    View,
    Writer,
    make_record,
    support,
)
from kedgespec.serialization import digest

HERE = Path(__file__).resolve().parent
Fleet = run_path(str(HERE.parent / "multi-agent-governance" / "demo.py"))["Fleet"]


def subject(operation):
    doc = operation.document
    return {
        "scope": doc["scope"],
        "resource": doc["resource"]["id"],
        "principal": doc["actor"]["principal"],
        "workload": doc["actor"]["workload"],
        "action": doc["action"]["type"],
        "operation": operation.digest,
        "operation_id": operation.id,
        "parameters": doc["parameters_digest"],
    }


def demo(directory: Path):
    fleet = Fleet(directory / "workspace")
    ledger = Ledger(directory / "reasoning.sqlite")
    governance = fleet.runtime.current_contract()["governance"]
    reference = {
        key: governance[src]
        for key, src in (
            ("unit", "unit"),
            ("revision", "revision"),
            ("digest", "source_digest"),
        )
    }
    view = View("fixture", "operator", frozenset({"fleet"}), privileged=True)
    viewer_b = View("fixture", "maintenance", frozenset({"fleet"}))
    harness, _ = active_harness(fleet.workspace)
    occupied = fleet.operation("incident", 1)
    preferred = fleet.operation("deployment", 2)
    alternative = fleet.operation("deployment", 4)
    action_a, action_b = preferred[0], alternative[0]
    clock = fleet.clock
    stamp = clock.now()
    expires = (stamp + timedelta(seconds=10)).isoformat()

    authority = fleet.runtime.current_contract()["governance"]["enforcement_digest"]
    tenet = digest(fleet.source["tenets"][0])
    observed = fleet.runtime.target.resource(action_a.action["resource"])
    assert observed["unhealthy"]
    observation = make_record(
        claim="observation",
        verdict="UNHEALTHY_OBSERVED",
        issuer="independent-health",
        tenant="fixture",
        owner="deployment",
        subject=subject(action_a),
        governance=reference,
        at=stamp.isoformat(),
        plane="control",
        assurance="ATTRIBUTED_OBSERVATION",
        summary="The verifier observed the resource as unhealthy.",
        disclosure="SHARED",
        coverage="COMPLETE",
        valid_until=expires,
        support_sets=((support("evidence", "health", "health-v1", expires),),),
    )
    ledger.append(observation, Writer("fixture", "independent-health", "operator"))

    pair = harness.compare_candidates(
        {
            "preferred": Proposal(action_a.action, fleet.snapshot(action_a)),
            "alternative": Proposal(
                action_b.action, fleet.snapshot(action_b, local=False)
            ),
        }
    )
    comparison = harness.compare(
        action_a.action,
        action_b.action,
        (fleet.snapshot(action_a), fleet.snapshot(action_b, local=False)),
    )
    assert comparison.verdict == "LEFT_PREFERRED"
    snapshot_authority = next(
        item
        for item in harness.assess(action_a.action, fleet.snapshot(action_a))
        if item.type == "authorization"
    )
    assert snapshot_authority.verdict == "AUTHORIZED_AT_SNAPSHOT"
    preference = make_record(
        claim="preference",
        verdict="PREFERRED",
        issuer="reference",
        tenant="fixture",
        owner="deployment",
        subject=subject(action_a),
        governance=reference,
        at=stamp.isoformat(),
        plane="reference",
        assurance="FORMAL_REFERENCE",
        summary="The local option is preferred under the recorded tenet.",
        disclosure="SHARED",
        coverage="COMPLETE",
        rules=("prefer-fast-local",),
        support_sets=((support("tenet", "prefer-fast-local", tenet),),),
        source={"domain": "kedgespec/judgment/v0.2", "id": comparison.id},
    )
    ledger.append(preference, Writer("fixture", "reference", "reference"))
    assert fleet.runtime.reserve(*occupied)["status"] == "RESERVED"
    refusal = fleet.runtime.reserve(*preferred)
    assert refusal["code"] == "CAPACITY_EXHAUSTED"
    coordinator = Writer("fixture", "local_sqlite_aggregate", "provider")
    refused = project(
        refusal["judgment"],
        coordinator,
        subject=subject(action_a),
        governance=reference,
        owner="deployment",
        disclosure="SHARED",
    )
    ledger.append(refused, coordinator)

    assert fleet.runtime.reserve(*alternative)["status"] == "RESERVED"
    result = fleet.execute(alternative)
    assert result["status"] == "COMMITTED"
    projected = {}
    for native in result["records"]:
        writer = Writer("fixture", native["issuer"], "provider")
        item = project(
            native,
            writer,
            subject=subject(action_b),
            governance=reference,
            owner="deployment",
            disclosure="SHARED",
        )
        ledger.append(item, writer)
        projected[native["event"]] = item
    committed = projected["EFFECT_COMMITTED"]
    ledger.link(
        committed["id"], projected["ADMISSION_PERMITTED"]["id"], "AUTHORIZED_BY", view
    )
    duty = next(
        row
        for row in fleet.runtime.aggregate_records()
        if row["kind"] == "DUTY_CREATED"
    )
    duty_record = project(
        duty,
        coordinator,
        subject=subject(action_b),
        governance=reference,
        owner="deployment",
        disclosure="SHARED",
    )
    ledger.append(duty_record, coordinator)
    ledger.link(duty_record["id"], committed["id"], "TRIGGERS", view)

    b = fleet.operation("maintenance", 2)
    context_b = Context(
        stamp,
        subject(b[0]),
        reference["digest"],
        frozenset({"independent-health"}),
        {("evidence", "health"): Present("health-v1")},
    )
    reuse = ledger.reuse(observation["id"], "observation", context_b, viewer_b)
    assert reuse["status"] == "REUSABLE"
    # Release only a proven unused hold, then B checks its own credentials and requirements.
    assert fleet.runtime.reconcile(*occupied)["receipt"] is None
    assert fleet.runtime.reserve(*b)["status"] == "RESERVED"

    pending = make_record(
        claim="authorization",
        verdict="AUTHORIZED_AT_SNAPSHOT",
        issuer="reference",
        tenant="fixture",
        owner="maintenance",
        subject=subject(b[0]),
        governance=reference,
        at=stamp.isoformat(),
        plane="reference",
        assurance="FORMAL_REFERENCE",
        summary="The pending snapshot conclusion depends on current evidence and authority.",
        coverage="COMPLETE",
        support_sets=(
            (
                support("authority_epoch", "maintenance", "1"),
                support("policy", "effect-policy", authority),
                support("judgment", observation["id"], observation["id"]),
            ),
        ),
    )
    ledger.append(pending, Writer("fixture", "reference", "reference"))

    changed = deepcopy(fleet.source)
    changed["revision"] = "fleet-2"
    changed["tenets"][0]["modality"] = "SHOULD_NOT"
    updated = fleet.install(changed)
    digest2 = updated["declared"]["digest"]
    true_issuers = frozenset({"reference", "independent-health", committed["issuer"]})
    changed_pins = {
        ("tenet", "prefer-fast-local"): Present(digest(changed["tenets"][0])),
        ("evidence", "health"): Present("health-v1"),
        ("authority_epoch", "maintenance"): Present("1"),
        ("policy", "effect-policy"): Present(authority),
    }
    same_time = Context(stamp, subject(b[0]), digest2, true_issuers, changed_pins)
    assert ledger.revalidate(preference["id"], same_time, view)["status"] == "STALE"
    assert ledger.revalidate(pending["id"], same_time, view)["status"] == "SUPPORTED"
    clock.value += timedelta(seconds=11)
    expired = Context(clock.now(), subject(b[0]), digest2, true_issuers, changed_pins)
    assert ledger.revalidate(pending["id"], expired, view)["status"] == "STALE"
    fleet.runtime.target.revoke_authority("maintenance", fleet.workload("maintenance"))
    revoked_pins = {
        **changed_pins,
        ("authority_epoch", "maintenance"): Present("2", "SUPERSEDED"),
    }
    revoked = Context(clock.now(), subject(b[0]), digest2, true_issuers, revoked_pins)
    assert ledger.revalidate(pending["id"], revoked, view)["status"] == "SUPERSEDED"
    assert fleet.execute(b)["code"] == "AUTHORITY_REVOKED"
    assert ledger.revalidate(committed["id"], revoked, view)["status"] == "HISTORICAL"

    explanation = ledger.why_not(action_a.digest, view)
    assert any(row["reason"] == "BUDGET_UNAVAILABLE" for row in explanation["grounds"])
    lines = [
        "The tenet preferred the local restart. Authoritative capacity was unavailable.",
        "The smaller restart committed and created a mandatory verification duty.",
        "The maintenance agent reused the scoped observation and acquired its own reservation.",
        "A tenet edit invalidated the preference. Evidence expiry and revocation invalidated the pending authority judgment.",
        "The original committed effect remains in the historical record.",
    ]
    write_json(
        directory / "reasoning.json",
        {
            "preference": pair,
            "why_not": explanation,
            "reuse": reuse,
            "effect": ledger.why(committed["id"], view),
            "duty": ledger.why(duty_record["id"], view),
            "revocation": ledger.revalidate(pending["id"], revoked, view),
        },
    )
    (directory / "explanation.txt").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )
    print("\n".join(lines))


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() if args.out is None else nullcontext(args.out) as output:
        demo(Path(output))
