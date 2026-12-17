#!/usr/bin/env python3
"""Replay the installed consumer against the exact provider's disposable SQL writer."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pwd
import runpy
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from kedgespec.adapters.kedgeflow import m22, native
from kedgespec.adapters.kedgeflow.composition import (
    EffectJournal,
    authority_publication,
)
from kedgespec.adapters.kedgeflow.reservation import REGISTRATION, stage_proposal
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.execution.portable_operations import operation
from kedgespec.reasoning.composition import composition_trace
from kedgespec.serialization import ValidationError, read_document

ROOT = Path(__file__).resolve().parents[2]
LEAF = ROOT / "examples/external-protected-reservation"
DELIVERY = "9d43ef3cff1c6ed3b39d1a27e1d142874dd9f307"
ROLE = {
    "source": "enr_22d01_exec",
    "resolver": "enr_22d02_exec",
    "reader": "enr_22d03_query",
    "approval": "enr_22d04_exec",
    "evidence": "enr_22d05_exec",
    "allocation-a": "enr_22d06_exec",
    "allocation-b": "enr_22d07_exec",
    "recovery": "enr_22d08_exec",
    "subscriber": "enr_22d09_query",
}
TENANT = "sandbox"
SUBSCRIBER = "kedgespec-m22d"


def literal(value):
    return "'" + json.dumps(value).replace("'", "''") + "'::jsonb"


def sql(statement, login=None, *, refuse=False):
    psql = Path(os.environ["KF_POSTGRES_TEST_BINDIR"]) / "psql"
    result = subprocess.run(
        [
            str(psql),
            "-XqAtw",
            "-v",
            "ON_ERROR_STOP=1",
            "--username",
            login or os.environ["KF_POSTGRES_TEST_USER"],
        ],
        input=statement,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if refuse:
        assert result.returncode, statement
        return result.stderr
    assert not result.returncode, result.stderr
    return result.stdout.strip()


def objects(raw):
    decoder = json.JSONDecoder()
    pending = raw.lstrip()
    while pending:
        value, end = decoder.raw_decode(pending)
        yield value
        pending = pending[end:].lstrip()


def verify_provider(path):
    def git(*args):
        return subprocess.check_output(["git", "-C", path, *args], text=True).strip()

    actual = git("rev-parse", "HEAD")
    assert actual == DELIVERY and not git(
        "status", "--porcelain", "--untracked-files=no"
    )
    subprocess.run(
        ["git", "-C", path, "merge-base", "--is-ancestor", m22.COMMIT, actual],
        check=True,
    )
    qualification = path / "docs/qualification"
    caps = (qualification / "m22-capabilities-v0.1.json").read_bytes()
    assert "sha256:" + hashlib.sha256(caps).hexdigest() == m22.REVIEW
    manifest = json.loads(caps)
    assert manifest["locally_qualified_source"]["commit"] == m22.COMMIT
    assert (
        git("rev-parse", f"{m22.COMMIT}^{{tree}}")
        == manifest["locally_qualified_source"]["tree"]
    )
    evidence = qualification / "m22-evidence"
    for tier, (profiles, digest) in m22.TIERS.items():
        assert set(profiles) <= {
            p["id"]
            for p in manifest["profiles"].values()
            if p["status"] == "QUALIFIED_LOCAL"
        }
        log = (evidence / f"replay-issuer-{tier}.log").read_bytes()
        assert "sha256:" + hashlib.sha256(log).hexdigest() == digest
        assert b"1 passed; 0 failed; 0 ignored" in log
        record = next(
            json.loads(line)
            for line in log.splitlines()
            if line.startswith(b'{"proof":')
        )
        assert record["original_receipt"] is None and record["target_row"] == [
            242,
            2,
            "booking:pilot",
        ]
        if tier in {"witnesses", "occupancy"}:
            assert (
                record["successor_witness_receipt"]["native_receipt"]
                == record["successor_receipt"]
            )
        if tier == "occupancy":
            assert [row["status"] for row in record["accounting"]] == [
                "terminal",
                "committed",
            ]
    return manifest


def configuration(resource, expected_version=1):
    base = runpy.run_path(str(LEAF / "demo.py"))["fixture_config"]()
    slot = {"id": resource, "incarnation": "m22d-generation-1"}
    holder = "allocation-a" if resource == "m22d-alpha" else "allocation-b"
    base.update(
        resource=slot,
        registered_expected_version=expected_version,
        target_audience="https://m22d-target.invalid/dispatch",
        revocation="at_target_commit",
    )
    tier = {
        "artifact": m22.COMMIT,
        "review": m22.REVIEW,
        "tier": "occupancy",
        "gateway_workload": "spiffe://m22d.test/gateway",
        "witnesses": {
            "approval": {
                "type": "postgres_exact_operation",
                "issuer": ROLE["approval"],
                "epoch": 1,
                "max_lifetime_ms": 20000,
            },
            "evidence": {
                "fact": "observed_resource_version",
                "issuer": ROLE["evidence"],
                "epoch": 1,
                "max_lifetime_ms": 20000,
            },
        },
        "budget": {
            "id": "native-slots",
            "scope": base["scope"],
            "unit": "slot",
            "resource": slot,
            "quantity": 1,
            "epoch": 1,
            "ceiling": 1,
            "empty_value": "free",
            "allocations": {
                base["principal"]: {"login": ROLE[holder], "epoch": 1, "ceiling": 1}
            },
            "recovery_issuer": ROLE["recovery"],
        },
    }
    return {**base, "external_composition": tier}


def inputs(resource, expected_version=1):
    config = configuration(resource, expected_version)
    doc = read_document(LEAF / "governance.yaml")
    doc["revision"] = "m22d-native-composition"
    doc["facts"]["observed_resource_version"] = "integer"
    requirement = doc["mandates"][0]["requirements"]
    requirement.extend(
        [
            {
                "id": "approval",
                "kind": "approval",
                "payload": {
                    "approval_type": "postgres_exact_operation",
                    "authority": ROLE["approval"],
                    "binding": "exact_action",
                },
            },
            {
                "id": "fresh-version",
                "kind": "fresh_evidence",
                "payload": {
                    "fact": "observed_resource_version",
                    "subject": "action_resource",
                    "source_profile": m22.OBSERVED_VERSION,
                    "max_age_seconds": 20,
                },
            },
            {
                "id": "provider-reservation",
                "kind": "reservation",
                "payload": {
                    "budget": "native-slots",
                    "unit": "slot",
                    "quantity": {"op": "literal", "type": "integer", "value": 1},
                    "scope": "action_resource",
                },
            },
        ]
    )
    doc["obligations"].append(
        {
            "id": "review-native-effect",
            "trigger": doc["mandates"][0]["selector"],
            "outcome": "reservation_reviewed",
            "deadline_seconds": 5,
            "responsible": {"event_principal": True},
            "violation_disposition": "operator_review",
        }
    )
    return doc, read_document(LEAF / "providers.yaml"), config


def compiled(resource, version=1):
    from gateway import descriptor_for

    from kedgespec.adapters.kedgeflow import wire_digest

    doc, providers, config = inputs(resource, version)
    # Pin the enrolled descriptor across all later physical resource versions.
    config["descriptor_digest"] = wire_digest(
        "ctd", descriptor_for(configuration(resource))
    )
    result = compile_governance(
        doc, providers, execution=config, unit="m22d-protected-occupancy"
    )
    assert result.external_compatible, result.manifest["unsupported"]
    return result


def endpoint(role):
    return native.LocalPeer(
        Path(os.environ["KF_POSTGRES_TEST_BINDIR"]) / "psql",
        Path(os.environ["KF_POSTGRES_TEST_SOCKET"]).resolve(),
        pwd.getpwuid(os.getuid()).pw_name,
        os.environ["PGDATABASE"],
        ROLE.get(role, role),
    )


def enrolled_operation(profile, name, fence, reservation, *, successor=None):
    config = profile.manifest["execution"]["configuration"]
    version = config["registered_expected_version"]
    registration = json.loads(profile.artifacts[REGISTRATION])
    qid = m22.SUCCESSOR_PREFIX + successor["id"] if successor else name
    op = operation(
        profile,
        id=qid,
        expected_version=version,
        parameters={
            "resource_id": config["resource"]["id"],
            "expected_version": version,
            "reservation": reservation,
        },
    )
    at = int(time.time() * 1000)
    delegation = {
        "expires_at": at + 20000,
        "scopes": [config["required_scope"]],
        "access_token_digest": "1" * 64,
        "authorization_server": config["subject"]["iss"],
        "dpop_jkt": "A" * 43,
        "token_audience": "urn:kedgespec:m22d-fixture",
    }
    baseline = {
        "resource": config["resource"],
        "version": str(version),
        "observed_at": at - 10,
        "expires_at": at + 20000,
        "state_digest": "2" * 64,
    }
    staged = stage_proposal(
        profile, op, delegation=delegation, baseline=baseline, created_at_ms=at
    )
    grant = hashlib.sha256(name.encode()).hexdigest()
    scope = registration["scope"]
    q = {
        "profile": "KF-POSTGRES-RESERVATION-0.1-draft",
        "action": scope["action"]["id"],
        "tenant": scope["tenant"],
        "conflict_domain": scope["conflict_domain"],
        "resource": scope["resource"],
        "attempt_id": name,
        "root_id": "root-" + name,
        "grant_digest": grant,
        "expected_version": version,
        "fence": fence,
        "reservation": reservation,
        "gateway_workload": config["external_composition"]["gateway_workload"],
    }
    # Disposable exact source-custody coordinates. The independently pinned
    # native issuer/etcd replay provides the signed authority part of the profile.
    history = {
        "id": "fixture-lineage-" + name,
        "operation": op["digest"],
        "contract": op["contract"],
        "policy": registration["policy"],
        "native_execution": {
            "upstream_commit": registration["upstream_commit"],
            "proposal": staged["proposal_digest"],
            "grant": grant,
            "root": q["root_id"],
            "attempt": name,
            "status": "unknown",
            "witnesses": ["fixture-source-admission"],
        },
    }
    original = native.bind_original(profile, op, q, history)
    q, ctx = original.pair
    sql(
        f"SELECT kf_composition.register_original({literal(q)},{literal(ctx)});",
        ROLE["source"],
    )
    return original, op, history, staged


def setup(upstream, profiles):
    for path in sorted((upstream / "migrations/postgres").glob("000[3-7]-*.sql")):
        sql(path.read_text())
    sql("\n".join(f"CREATE ROLE {role} LOGIN;" for role in ROLE.values()))
    sql(f"""GRANT USAGE ON SCHEMA kf_composition TO kf_executor,{",".join(ROLE.values())};
        GRANT EXECUTE ON FUNCTION kf_composition.apply(jsonb,jsonb,jsonb) TO kf_executor;
        GRANT EXECUTE ON FUNCTION kf_composition.register_original(jsonb,jsonb),
             kf_composition.bind_witness_set(jsonb,jsonb,text[]) TO {ROLE["source"]};
        GRANT EXECUTE ON FUNCTION kf_composition.resolve_original(jsonb,jsonb),
             kf_composition.bind_successor(jsonb,jsonb,text,text) TO {ROLE["resolver"]};
        GRANT EXECUTE ON FUNCTION kf_composition.inspect_original(jsonb,jsonb),
             kf_composition.successor_lineage(text,text,text),kf_composition.inspect_witness_receipt(jsonb,jsonb),
             kf_composition.inspect_occupancy(jsonb,jsonb) TO {ROLE["reader"]};
        GRANT EXECUTE ON FUNCTION kf_composition.issue_operation_witness(jsonb,jsonb,text,jsonb,bigint)
             TO {ROLE["approval"]},{ROLE["evidence"]};
        GRANT EXECUTE ON FUNCTION kf_composition.reserve_occupancy(jsonb,jsonb,text,bigint,bigint)
             TO {ROLE["allocation-a"]},{ROLE["allocation-b"]};
        GRANT EXECUTE ON FUNCTION kf_composition.prepare_occupancy_recovery(jsonb,jsonb,text,bigint,bigint)
             TO {ROLE["recovery"]};
        GRANT EXECUTE ON FUNCTION kf_composition.next_effect(text),kf_composition.ack_effect(text,bigint,text)
             TO {ROLE["subscriber"]};
        INSERT INTO kf_composition.occupancy_budget VALUES ('{TENANT}','native-slots','slot',1,1,false,0);
        INSERT INTO kf_composition.occupancy_allocation VALUES
            ('{TENANT}','native-slots','{ROLE["allocation-a"]}',1,1,true),
            ('{TENANT}','native-slots','{ROLE["allocation-b"]}',1,1,true);
        INSERT INTO kf_composition.occupancy_admin VALUES ('{TENANT}','native-slots','{ROLE["recovery"]}','recover');
    """)
    floors = {}
    for label, profile in zip("12", profiles, strict=True):
        floor = authority_publication(profile, label * 64)
        resource, incarnation, target = (
            floor["resource"]["id"],
            floor["resource"]["incarnation"],
            floor["target"],
        )
        sql(f"""
            INSERT INTO kf_reservation.resource VALUES ('{TENANT}','{floor["conflict_domain"]}','{resource}','{incarnation}',1,0,'free',true);
            SELECT kf_composition.install_authority({literal(floor)});
            INSERT INTO kf_composition.recovery_role VALUES
                ('{ROLE["source"]}','source','{TENANT}','{resource}','{incarnation}','{target}'),
                ('{ROLE["resolver"]}','resolver','{TENANT}','{resource}','{incarnation}','{target}'),
                ('{ROLE["reader"]}','reader','{TENANT}','{resource}','{incarnation}','{target}');
            INSERT INTO kf_composition.witness_scope VALUES ('{TENANT}','{resource}','{incarnation}','{target}');
            INSERT INTO kf_composition.witness_issuer VALUES
                ('{TENANT}','{resource}','approval','{ROLE["approval"]}',1,20000,true),
                ('{TENANT}','{resource}','evidence','{ROLE["evidence"]}',1,20000,true);
            INSERT INTO kf_composition.occupancy_member VALUES
                ('{TENANT}','{resource}','{incarnation}','{target}','native-slots',1,'free');
        """)
        floors[resource] = floor
    sql(
        f"INSERT INTO kf_composition.subscriber VALUES ('{SUBSCRIBER}','{ROLE['subscriber']}','{TENANT}','{floor['target']}',0);"
    )
    return floors


def issue_witness(original, kind, *, role=None, expire=None, refuse=False):
    q, ctx = original.pair
    payload = (
        {"decision": "approve"}
        if kind == "approval"
        else {"observed_version": q["expected_version"]}
    )
    until = expire or int(time.time() * 1000) + 12000
    result = sql(
        f"""SELECT kf_composition.issue_operation_witness(
        {literal(q)},{literal(ctx)},'{kind}',{literal(payload)},{until});""",
        ROLE[role or kind],
        refuse=refuse,
    )
    return result if refuse else json.loads(result)


def effect(original, floor, *, refuse=False, expires=None):
    q, ctx = original.pair
    q["expires_at"] = expires or int(time.time() * 1000) + 30000
    result = sql(
        f"SELECT kf_composition.apply({literal(q)},{literal(ctx)},{literal(floor)});",
        "kf_executor",
        refuse=refuse,
    )
    return result if refuse else json.loads(result)


def physical(resource):
    return sql(
        f"SELECT version,reservation FROM kf_reservation.resource WHERE resource_id='{resource}';"
    )


def campaign(upstream, directory):
    import fulfillment

    assert os.environ["KF_POSTGRES_TEST_PEER"] == "1"
    names = ("m22d-alpha", "m22d-beta")
    profiles = [compiled(name) for name in names]
    floors = setup(upstream, profiles)
    reader, resolver, original_reader = (
        endpoint("reader"),
        endpoint("resolver"),
        endpoint("kf_reader"),
    )
    subscriber = endpoint("subscriber")
    journal = EffectJournal(directory / "consumer.sqlite")
    fulfillment.enroll(directory, journal)
    candidates = [
        enrolled_operation(profile, name, 11, "booking:pilot")
        for name, profile in zip(names, profiles, strict=True)
    ]
    for profile, (original, op, history, _) in zip(profiles, candidates, strict=True):
        journal.retain(
            profile,
            op,
            history["native_execution"]["proposal"],
            floors[original.pair[0]["resource"]["id"]]["id"],
        )
    with ThreadPoolExecutor(max_workers=2) as workers:
        values = list(
            workers.map(
                native.reserve,
                [item[0] for item in candidates],
                [endpoint("allocation-a"), endpoint("allocation-b")],
            )
        )
    (owner,) = [
        index for index, value in enumerate(values) if value["state"] == "RESERVED"
    ]
    profile = profiles[owner]
    original, _, _, _ = candidates[owner]
    resource = names[owner]
    floor = floors[resource]
    other = candidates[1 - owner][0]
    assert (
        native.occupancy(other, reader)["status"] == "unknown"
        and physical(names[1 - owner]) == "1|free"
    )
    assert (
        journal.recover(original, reader, original_reader)["state"]
        == "UNKNOWN_LIABILITY_RETAINED"
    )
    pending = native.occupancy(original, reader)
    assert pending["status"] == "reserved"
    assert "issuer is outside" in issue_witness(
        original, "approval", role="evidence", refuse=True
    )
    assert "validity" in issue_witness(original, "approval", expire=1, refuse=True)
    approval = issue_witness(original, "approval")
    observed = issue_witness(original, "evidence")
    native.bind_witness_set(original, endpoint("source"), approval, observed)
    closed = journal.recover(original, reader, original_reader, resolver=resolver)
    assert closed["state"] == "TERMINAL_NON_COMMIT" and physical(resource) == "1|free"
    assert "terminal fence" in effect(original, floor, refuse=True)
    terminal_hold = native.occupancy(original, reader)
    assert terminal_hold["status"] == "terminal"
    new, op, chain, staged = enrolled_operation(
        profile, "successor", 12, "booking:pilot", successor=closed["proof"]
    )
    proposal = staged["proposal"]
    assert (
        native.stage_successor(
            original,
            profile,
            op,
            closed["proof"],
            reader,
            original_reader,
            delegation=proposal["delegation"],
            baseline=proposal["baseline_state"][0],
            created_at_ms=proposal["created_at"],
        )
        == staged
    )
    lineage = resolver.bind_successor(
        *original.pair, closed["proof"]["id"], staged["proposal_digest"]
    )
    assert (
        reader.successor(TENANT, closed["proof"]["id"], staged["proposal_digest"])
        == lineage
    )
    assert reader.successor(TENANT, closed["proof"]["id"], "0" * 64) is None
    new_evidence = issue_witness(new, "evidence")
    try:
        native.bind_witness_set(new, endpoint("source"), approval, new_evidence)
    except ValidationError:
        pass
    else:
        raise AssertionError("old approval crossed into the successor")
    issuer = endpoint("allocation-a" if owner == 0 else "allocation-b")
    assert native.reserve(new, issuer)["state"] == "RESERVED"
    fresh = native.bind_witness_set(
        new, endpoint("source"), issue_witness(new, "approval"), new_evidence
    )
    journal.retain(profile, op, staged["proposal_digest"], floor["id"])
    committed_receipt = effect(new, floor)
    assert (
        committed_receipt["status"] == "committed"
        and physical(resource) == "2|booking:pilot"
    )
    committed = journal.recover(new, reader, original_reader)
    assert committed["state"] == "HISTORICAL_COMMIT_AWAITING_DELIVERY"
    chain["native_execution"]["status"] = "committed"
    delivery = subscriber.next_effect(SUBSCRIBER)
    duties = journal.consume(
        profile,
        op,
        delivery,
        chain,
        original_reader.lookup,
        lambda position, event: subscriber.acknowledge(SUBSCRIBER, position, event),
    )
    assert len(duties) == 1 and subscriber.next_effect(SUBSCRIBER) is None
    assert EffectJournal(directory / "consumer.sqlite").duties(op["digest"]) == duties

    # Replay a delayed delivery from the retained historical receipt.
    def redeliver():
        return journal.consume(
            profile, op, delivery, chain, original_reader.lookup, lambda *_: None
        )

    assert redeliver() == duties
    witness_consumption = native.witness_consumption(
        new, fresh, reader, original_reader
    )
    assert witness_consumption["native_receipt"] == committed_receipt

    recovery_profile = compiled(resource, 2)
    recovery, _, _, _ = enrolled_operation(recovery_profile, "recovery", 13, "free")
    recovery_set = native.bind_witness_set(
        recovery,
        endpoint("source"),
        issue_witness(recovery, "approval"),
        issue_witness(recovery, "evidence"),
    )
    plan = native.prepare_recovery(
        recovery,
        new,
        reader,
        endpoint("recovery"),
        valid_until_ms=int(time.time() * 1000) + 20000,
    )
    assert plan and plan["original_receipt"] == committed_receipt
    recovery_receipt = effect(recovery, floor)
    q, _ = recovery.pair
    replayed = json.loads(
        sql(
            f"SELECT kf_reservation.lookup('{q['tenant']}','{q['attempt_id']}');",
            "kf_reader",
        )
    )
    assert replayed == recovery_receipt
    assert (
        native.witness_consumption(recovery, recovery_set, reader, original_reader)[
            "native_receipt"
        ]
        == replayed
    )
    credit = native.recovery_credit(new, recovery, reader, original_reader)
    assert (
        credit["native_receipt"] == recovery_receipt and physical(resource) == "3|free"
    )
    assert native.recovery_credit(new, recovery, reader, original_reader) == credit
    reuse, _, _, _ = enrolled_operation(
        compiled(resource, 3), "recovery-reuse", 14, "free"
    )
    reuse_q, reuse_ctx = reuse.pair
    rejected = sql(
        f"SELECT kf_composition.prepare_occupancy_recovery({literal(reuse_q)},{literal(reuse_ctx)},"
        f"'successor',1,{int(time.time() * 1000) + 10000});",
        ROLE["recovery"],
        refuse=True,
    )
    assert "original receipt does not establish occupied recovery state" in rejected
    assert (
        sql(
            "SELECT count(*) FROM kf_composition.occupancy_recovery WHERE status='credited';"
        )
        == "1"
    )
    assert original_reader.lookup(TENANT, original.pair[0]["attempt_id"]) is None
    expired, _, _, _ = enrolled_operation(
        compiled(resource, 3), "expired-fact", 15, "another-booking"
    )
    assert native.reserve(expired, issuer)["state"] == "RESERVED"
    expired_approval = issue_witness(expired, "approval")
    expired_evidence = issue_witness(
        expired, "evidence", expire=int(time.time() * 1000) + 1500
    )
    native.bind_witness_set(
        expired, endpoint("source"), expired_approval, expired_evidence
    )
    expired_q, expired_ctx = expired.pair
    expired_q["expires_at"] = int(time.time() * 1000) + 12000
    refused_expiry = sql(
        f"BEGIN; SELECT kf_composition.apply({literal(expired_q)},{literal(expired_ctx)},{literal(floor)});"
        "SELECT pg_sleep(1.7); COMMIT;",
        "kf_executor",
        refuse=True,
    )
    assert "witness expired" in refused_expiry
    assert physical(resource) == "3|free"
    assert native.occupancy(expired, reader)["status"] == "reserved"
    assert original_reader.lookup(TENANT, expired_q["attempt_id"]) is None
    from team_gateway import restore_liabilities

    retained = restore_liabilities(
        directory, inputs, floor, expired, duties[0], committed_receipt, physical
    )
    settled = fulfillment.campaign(directory, duties[0])
    assert redeliver() == duties
    assert (
        native.outcome(expired, reader, original_reader, resolver=resolver)[
            "disposition"
        ]
        == "TERMINAL_NON_COMMIT"
    )
    rollover = {
        **floor,
        "id": "9" * 64,
        "authority": {
            **floor["authority"],
            "ownership_epoch": floor["authority"]["ownership_epoch"] + 1,
        },
    }
    sql(f"SELECT kf_composition.install_authority({literal(rollover)});")
    assert "target authority" in effect(new, floor, refuse=True)
    assert native.outcome(new, reader, original_reader)["receipt"] == committed_receipt
    import gateway

    before = {name: physical(name) for name in names}
    lifecycle = gateway.campaign(directory / "gateway", inputs, endpoint, sql, literal)
    assert before == {name: physical(name) for name in names}
    return {
        "gateway_lifecycle": lifecycle,
        "liability_restore": retained,
        "status": "PASSED_DISPOSABLE_CONSUMER",
        "profile": "postgres-occupancy",
        "evidence": {
            "concurrent_requests": values,
            "unknown_liability": pending,
            "terminal_hold": terminal_hold,
            "successor_selection": lineage,
            "successor_receipt": committed_receipt,
            "witness_consumption": witness_consumption,
            "expired_evidence": "protected write rolled back and the exact hold survived until fenced",
            "duplicate_recovery_plan": "refused against an already credited original liability",
            "duties": duties,
            "settlement": settled,
            "credit": credit,
            "rows": {name: physical(name) for name in names},
        },
        "trace": [
            composition_trace(
                original,
                {"disposition": "TERMINAL_NON_COMMIT", "proof": closed["proof"]},
                successor={"lineage": lineage},
                accounting=terminal_hold,
            ),
            composition_trace(
                new,
                native.outcome(new, reader, original_reader),
                witnesses=witness_consumption,
                accounting=native.occupancy(new, reader),
                credit=credit,
            ),
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path, required=True)
    parser.add_argument("--postgres-bindir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--fixture", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.fixture:
        print(json.dumps(campaign(args.upstream, args.out), sort_keys=True, indent=2))
        return
    manifest = verify_provider(args.upstream)
    args.out.mkdir(parents=True, exist_ok=True)
    args.out = args.out.resolve()
    command = [
        sys.executable,
        str(args.upstream / "scripts/test-postgres.py"),
        "--bindir",
        str(args.postgres_bindir.resolve()),
        "--peer",
        "--command",
        sys.executable,
        str(Path(__file__).resolve()),
        "--upstream",
        str(args.upstream.resolve()),
        "--postgres-bindir",
        str(args.postgres_bindir.resolve()),
        "--out",
        str(args.out),
        "--fixture",
    ]
    with (args.out / "native.log").open("w") as log:
        subprocess.run(
            command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=90
        )
    run, regressions = objects((args.out / "native.log").read_text())
    assert run["status"] == "PASSED_DISPOSABLE_CONSUMER" and regressions["passed"] == 23
    (args.out / "report.json").write_text(
        json.dumps(
            {
                **run,
                "provider": manifest["locally_qualified_source"],
                "upstream_delivery": DELIVERY,
                "legacy_sql_regressions": regressions["passed"],
                "cross_host": "BLOCKED_REMOTE_ENVIRONMENT",
            },
            sort_keys=True,
            indent=2,
        )
        + "\n"
    )


if __name__ == "__main__":
    main()
