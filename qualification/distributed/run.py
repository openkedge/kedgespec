"""Exercise the pinned KedgeFlow SQL composition with the official SDK and peer roles."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "examples/external-protected-reservation"))
import qualify as leaf

from kedgespec.adapters.kedgeflow.composition import (
    EffectJournal,
    authority_publication,
    observe_authority,
)
from kedgespec.adapters.kedgeflow.reservation import DISTRIBUTED_COMMIT
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.execution.portable_operations import operation
from kedgespec.lifecycle.external import inspect
from kedgespec.reasoning.external import verify_history
from kedgespec.serialization import (
    ValidationError,
    bytes_digest,
    read_document,
)

HERE = Path(__file__).resolve().parent


def compile_inputs(inputs):
    config = {
        **leaf.fixture_config(),
        **{k: v for k, v in inputs.items() if k != "mode"},
    }
    config["revocation"] = "at_target_commit"
    document = read_document(leaf.ROOT / "governance.yaml")
    document["revision"] = "m19-reservation-1"
    document["obligations"] = [
        {
            "id": "review-reservation",
            "trigger": document["mandates"][0]["selector"],
            "outcome": "reservation_reviewed",
            "deadline_seconds": 1,
            "responsible": {"event_principal": True},
            "violation_disposition": "operator_review",
        }
    ]
    if inputs["mode"] == "denied":
        document["hard_policies"][0]["selector"]["scopes"] = [config["scope"]]
    compiled = compile_governance(
        document,
        read_document(leaf.ROOT / "providers.yaml"),
        execution=config,
        unit="m19-reservation",
    )
    assert compiled.external_compatible, compiled.manifest["unsupported"]
    return compiled, operation(
        compiled,
        id="sdk:live-operation",
        expected_version=config["registered_expected_version"],
        parameters={
            "resource_id": config["resource"]["id"],
            "expected_version": config["registered_expected_version"],
            "reservation": "booking:pilot",
        },
    )


def overlay(root):
    leaf.overlay(root)
    base = root / "crates/kedgeflow/tests/support"
    replace = leaf.replace
    shutil.copyfile(HERE / "fixture.rs", base / "kedgespec_m19_fixture.rs")
    fixture = base / "admission_fixture.rs"
    replace(
        fixture,
        "pub(crate) m5_mode: Option<String>,",
        "pub(crate) m5_mode: Option<String>,\n    pub(crate) m19_target: Option<String>,",
    )
    replace(fixture, "m5_mode: None,", "m5_mode: None, m19_target: None,")
    bridge = base / "kedgespec_fixture_bridge.rs"
    replace(
        bridge,
        '"mode": mode,',
        '"mode": mode, "target_audience": f.m19_target.as_ref().unwrap(),',
    )
    sql = base / "sql_leaf.rs"
    replace(
        sql,
        "const QUERY_TOKEN:",
        'include!("kedgespec_m19_fixture.rs");\nconst QUERY_TOKEN:',
    )
    replace(
        sql,
        '    let sql_listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();\n    let sql_origin = format!("https://{}", sql_listener.local_addr().unwrap());\n    let sql_url = format!("{sql_origin}/dispatch");\n    let query_url = format!("{sql_origin}/query");\n',
        "",
    )
    replace(
        sql,
        "    let Some(h) = Harness::with_setup",
        """    let sql_listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let sql_origin = format!("https://{}", sql_listener.local_addr().unwrap());
    let sql_url = format!("{sql_origin}/dispatch");
    let query_url = format!("{sql_origin}/query");
    let Some(h) = Harness::with_setup""",
    )
    replace(
        sql,
        "f.m5_mode = Some(mode.into());",
        "f.m5_mode = Some(mode.into()); f.m19_target = Some(sql_url.clone());",
    )
    replace(
        sql,
        "    let store = Arc::new(Store {\n        real: PostgresStore::new(database).unwrap(),",
        """    let (_custody, profile_store) = m19_store(mode, database, &db, &registration,
        &sql_pki[0], &sql_url, &query_url, &gateway_url, &broker_url, &sql_listener).await;
    let store = Arc::new(Store {
        real: profile_store,""",
    )
    replace(
        sql,
        "    async fn apply(&self, request: &DispatchRequest) -> Result<Outcome> {",
        """    async fn apply(&self, _request: &DispatchRequest) -> Result<Outcome> {
        panic!("verified authority context was not carried by native target");
    }
    async fn apply_current(&self, request: &DispatchRequest,
        authority: &kedgeflow::postgres_authority::AuthorityContext) -> Result<Outcome> {""",
    )
    replace(
        sql,
        "let result = self.real.apply(request).await?;",
        "let result = self.real.apply_current(request, authority).await?;",
    )
    replace(
        sql,
        'config["m5Denial"] = json!(denied);',
        'config["m5Denial"] = json!(denied); config["m19Mode"] = json!(mode);',
    )
    replace(
        sql,
        'println!("KEDGESPEC_M5_NATIVE_DENIED");',
        'm19_python(&["denied", mode]); println!("KEDGESPEC_M19_NATIVE_DENIED");',
    )
    replace(
        sql,
        'println!("KEDGESPEC_M5_NATIVE_EFFECT_{mode}");',
        """m19_python(&["consume", mode, "persist"]);
    m19_python(&["consume", mode, "ack-lost"]);
    m19_python(&["consume", mode, "restart"]);
    println!("KEDGESPEC_M19_NATIVE_EFFECT_{mode}");""",
    )
    node = root / "tests/sdk/live-agent.mjs"
    replace(
        node,
        "import assert from",
        'import { spawnSync } from "node:child_process";\nimport assert from',
    )
    replace(
        node,
        "  return put(qid, record);",
        """  if (f.m19Mode && record.grant) {
    const proposal = strictJson(record.grant).payload.proposal_digest;
    const bridge = spawnSync(process.env.KEDGESPEC_PYTHON,
      [process.env.KEDGESPEC_QUALIFICATION_SCRIPT, 'retain', f.m19Mode, proposal], {encoding: 'utf8'});
    assert.equal(bridge.status, 0, bridge.stderr);
  }
  return put(qid, record);""",
    )


def sql(statement, login=None, *, socket=None, **values):
    env = os.environ
    command = [
        str(Path(env["KF_POSTGRES_TEST_BINDIR"]) / "psql"),
        "-XqAtw",
        "-h",
        socket or env["KF_POSTGRES_TEST_SOCKET"],
        "-U",
        login or env["KF_POSTGRES_TEST_USER"],
        "-d",
        "postgres",
        "-v",
        "ON_ERROR_STOP=1",
    ]
    for key, value in values.items():
        command += ["-v", f"{key}={value}"]
    result = subprocess.run(
        command,
        input=statement,
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    if result.returncode:
        raise OSError(result.stderr.strip())
    return json.loads(result.stdout) if result.stdout.strip() else None


def archived(mode):
    out = Path(os.environ["KEDGESPEC_QUALIFICATION_DIR"])
    compiled, op = compile_inputs(read_document(out / f"{mode}.input.json"))
    return out, compiled, op


def target_reader(tenant, resource):
    return sql(
        "SELECT acknowledgement FROM kf_composition.authority WHERE tenant=:'tenant' AND resource_id=:'resource';",
        tenant=tenant,
        resource=resource,
    )


def publish(mode, floor):
    out, compiled, _ = archived(mode)
    registration = json.loads(compiled.artifacts["kedgeflow.registration.json"])
    publication_id = hashlib.sha256(
        registration["scope"]["resource"]["id"].encode()
    ).hexdigest()
    publication = authority_publication(compiled, publication_id)
    request = out / f"{mode}.publication.json"
    leaf.write(request, publication)
    script = Path(os.environ["M19_PROVIDER_SOURCE"]) / "scripts/postgres-authority.py"
    cli = [sys.executable, str(script), "--state", floor]
    subprocess.run(
        cli + ["stage", "--request", str(request)], capture_output=True, check=True
    )
    partial = observe_authority(
        compiled,
        publication_id,
        None,
        target_reader,
        now_ms=time.time_ns() // 1_000_000,
    )
    assert partial["revocation"] == "PENDING_OR_UNOBSERVED"
    subprocess.run(
        cli
        + [
            "propagate",
            "--psql",
            str(Path(os.environ["KF_POSTGRES_TEST_BINDIR"]) / "psql"),
            "--socket",
            os.environ["KF_POSTGRES_TEST_SOCKET"],
            "--publisher",
            "kf_inverse_barrier",
            "--database",
            "postgres",
        ],
        capture_output=True,
        check=True,
    )
    leaf.write(out / f"{mode}.partial.json", partial)


def retain(mode, proposal):
    out, compiled, op = archived(mode)
    pub = read_document(out / f"{mode}.publication.json")
    journal = EffectJournal(out / f"{mode}.sqlite")
    journal.retain(compiled, op, proposal, pub["id"])
    before = out / f"{mode}.before-dispatch.json"
    if not before.exists():
        leaf.write(before, observations(out, compiled, mode))


def observations(out, compiled, mode):
    publication = read_document(out / f"{mode}.publication.json")
    snapshot = read_document(out / f"{mode}.adoption.json")
    gateway = inspect(lambda request: {**snapshot, "request_id": request["request_id"]})
    now_ms = read_document(out / f"{mode}.observed-at.json")
    install = snapshot["installation"]["digest"]
    adoption = observe_authority(
        compiled,
        publication["id"],
        install,
        target_reader,
        gateway=gateway,
        now_ms=now_ms,
    )
    assert adoption["adoption"] == "SCOPED_ADOPTION_OBSERVED"

    def unreachable_target(tenant, resource):
        return sql(
            "SELECT acknowledgement FROM kf_composition.authority WHERE tenant=:'tenant' AND resource_id=:'resource';",
            socket=str(out / "no-postgres-socket"),
            tenant=tenant,
            resource=resource,
        )

    unreachable = observe_authority(
        compiled,
        publication["id"],
        install,
        unreachable_target,
        gateway=gateway,
        now_ms=now_ms,
    )
    assert unreachable["adoption"] == "PARTIAL_ADOPTION"
    row = sql(
        "SELECT jsonb_build_array(version,last_fence,reservation) FROM kf_reservation.resource WHERE tenant=:'tenant' AND resource_id=:'resource';",
        tenant=publication["tenant"],
        resource=publication["resource"]["id"],
    )
    return {
        "adoption": adoption,
        "unreachable": unreachable,
        "target": row,
        "before_target_install": read_document(out / f"{mode}.partial.json"),
    }


def refused_substitutions(publication, delivery, executor):
    event = delivery["event"]
    context = {
        "authority": event["authority"],
        "action": event["action_descriptor"],
        "proposal_digest": event["operation"],
        "target": event["target"],
    }
    request = event["native_receipt"]["request"]
    wrong_resource = {
        **request,
        "resource": {**request["resource"], "incarnation": "superseded"},
    }
    stale_context = {
        **context,
        "authority": {
            **context["authority"],
            "ownership_epoch": context["authority"]["ownership_epoch"] - 1,
        },
    }
    results = []
    for case, altered_request, altered_context in (
        ("wrong_incarnation", wrong_resource, context),
        ("stale_authority", request, stale_context),
    ):
        try:
            sql(
                "SELECT kf_composition.apply(:'attempt'::jsonb,:'context'::jsonb,:'floor'::jsonb);",
                executor,
                attempt=json.dumps(altered_request),
                context=json.dumps(altered_context),
                floor=json.dumps(publication),
            )
        except OSError as exc:
            assert "unknown protected resource" in str(
                exc
            ) or "target authority is unresolved" in str(exc), str(exc)
            results.append(case)
        else:
            raise AssertionError(f"protected target accepted {case}")
    return results


def consume(mode, step):
    out, compiled, op = archived(mode)
    journal = EffectJournal(out / f"{mode}.sqlite")
    roles = read_document(out / f"{mode}.sql-roles.json")
    verifier = Path(os.environ["CARGO_TARGET_DIR"]) / "debug/kf-verify-lineage"
    trust = out / f"{mode}.trust.json"
    history = verify_history(
        compiled,
        op,
        verifier=verifier,
        verifier_pin=bytes_digest(verifier.read_bytes()),
        trust=trust,
        trust_pin=bytes_digest(trust.read_bytes()),
        bundle=out / f"{mode}.bundle.json",
        archive=out / "archive",
    )

    def lookup(tenant, attempt):
        return sql(
            "SELECT kf_reservation.lookup(:'tenant',:'attempt');",
            roles["query"],
            tenant=tenant,
            attempt=attempt,
        )

    def ack(position, event):
        return sql(
            "SELECT kf_composition.ack_effect(:'mode',:'position'::bigint,:'event');",
            roles["consumer"],
            mode=mode,
            position=position,
            event=event,
        )

    delivery = sql(
        "SELECT kf_composition.next_effect(:'mode');", roles["consumer"], mode=mode
    )
    delivery_file = out / f"{mode}.event.json"
    if step == "restart":
        assert delivery is None
        delivery = read_document(delivery_file)
        assert journal.consume(
            compiled, op, delivery, history, lookup, ack
        ) == journal.duties(op["digest"])
        duties = journal.duties(op["digest"])
        assert len(duties) == 1 and duties[0]["trigger"] == delivery["event"]["id"]
        assert duties[0]["due_at_ms"] == delivery["event"]["commit_sample_ms"] + 1000
        report = read_document(out / f"{mode}.before-dispatch.json")
        pub = read_document(out / f"{mode}.publication.json")
        negatives = refused_substitutions(pub, delivery, roles["executor"])
        row = sql(
            "SELECT jsonb_build_array(version,last_fence,reservation) FROM kf_reservation.resource WHERE tenant=:'tenant' AND resource_id=:'resource';",
            tenant=pub["tenant"],
            resource=pub["resource"]["id"],
        )
        assert row[0] == 242 and row[2] == "booking:pilot"
        leaf.write(
            out / f"{mode}.result.json",
            {
                **report,
                "before_dispatch_target": report["target"],
                "target": row,
                "refused_native_substitutions": negatives,
                "consumer_interruption": read_document(
                    out / f"{mode}.interruption.json"
                ),
                "delivery": delivery,
                "duty": duties[0],
                "history": history["native_execution"],
                "duty_count": len(duties),
                "lineage_graph": history["id"],
                "lineage_pins": {
                    key: history[key]
                    for key in ("verifier_pin", "trust_pin", "retained_bundle")
                },
                "original_receipt": lookup(
                    delivery["event"]["tenant"], delivery["event"]["attempt_id"]
                ),
            },
        )
        return

    assert delivery is not None
    if step == "persist":
        assert journal.status(op["digest"])["state"] == "UNKNOWN_LIABILITY_RETAINED"
        leaf.write(delivery_file, delivery)
        try:
            journal.consume(compiled, op, delivery, history, lambda *args: None, ack)
        except ValidationError:
            assert not journal.duties(op["digest"])
        else:
            raise AssertionError("missing original outcome accepted")
        delay = (delivery["event"]["commit_sample_ms"] + 1001) / 1000 - time.time()
        if delay > 0:
            time.sleep(delay)
        try:
            ack(delivery["position"] + 1, delivery["event"]["id"])
        except OSError:
            pass
        else:
            raise AssertionError("future cursor position acknowledged")
        observed_ms = time.time_ns() // 1_000_000
        assert observed_ms > delivery["event"]["commit_sample_ms"] + 1000
        leaf.write(
            out / f"{mode}.interruption.json",
            {
                "missing_receipt": journal.status(op["digest"])["state"],
                "future_cursor_refused": True,
                "observation_ms": observed_ms,
            },
        )
    else:
        assert delivery == read_document(delivery_file)

    def interrupted(position, event):
        if step == "ack-lost":
            assert ack(position, event)["status"] == "acknowledged"
        raise ConnectionError("consumer stopped before completion")

    try:
        journal.consume(compiled, op, delivery, history, lookup, interrupted)
    except ConnectionError:
        assert len(journal.duties(op["digest"])) == 1
    else:
        raise AssertionError("interruption was not exercised")


def denied(mode):
    out, compiled, _ = archived(mode)
    roles = read_document(out / f"{mode}.sql-roles.json")
    assert (
        sql("SELECT kf_composition.next_effect(:'mode');", roles["consumer"], mode=mode)
        is None
    )
    report = observations(out, compiled, mode)
    assert report["target"] == [241, 0, "unreserved"]
    leaf.write(out / f"{mode}.result.json", report)


def fixture_run():
    for migration in (
        "0003-acknowledged-authority.sql",
        "0004-native-effect-outbox.sql",
    ):
        sql(
            (
                Path(os.environ["M19_PROVIDER_SOURCE"])
                / "migrations/postgres"
                / migration
            ).read_text()
        )
    sql(
        "GRANT USAGE ON SCHEMA kf_composition TO kf_inverse_barrier; GRANT EXECUTE ON FUNCTION kf_composition.install_authority(jsonb) TO kf_inverse_barrier;"
    )
    for suite, pattern in (
        ("governance", "sql_leaf::"),
        (
            "admission",
            "stale_missing_unapproved_or_violated_evidence_cannot_supply_inputs",
        ),
        ("ledger", "concurrent_gateway_claims_have_exactly_one_winner_per_root"),
    ):
        subprocess.run(
            [
                "cargo",
                "test",
                "--locked",
                "--test",
                suite,
                pattern,
                "--",
                "--nocapture",
                "--test-threads=1",
            ],
            check=True,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", required=True, type=Path)
    parser.add_argument("--postgres-bindir", required=True, type=Path)
    parser.add_argument("--etcd", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        parser.error("use an empty directory for new qualification evidence")
    commit = subprocess.check_output(
        ["git", "-C", args.upstream, "rev-parse", "HEAD"], text=True
    ).strip()
    assert commit == DISTRIBUTED_COMMIT, commit
    downstream = subprocess.check_output(
        ["git", "-C", ROOT, "rev-parse", "HEAD"], text=True
    ).strip()
    cache = os.environ.get("M19_FIXTURE_SOURCE")
    if cache:
        Path(cache).mkdir(parents=True, exist_ok=True)
    with (
        nullcontext(cache) if cache else TemporaryDirectory(prefix="kedgespec-m19-")
    ) as temporary:
        root = Path(temporary).resolve()
        proc = subprocess.Popen(
            ["git", "-C", args.upstream, "archive", commit], stdout=subprocess.PIPE
        )
        with tarfile.open(fileobj=proc.stdout, mode="r|") as archive:
            archive.extractall(root, filter="data")
        assert proc.wait() == 0
        modules = root / "tests/sdk/node_modules"
        wanted = args.upstream.resolve() / "tests/sdk/node_modules"
        if not modules.exists():
            modules.symlink_to(wanted)
        assert modules.is_symlink() and modules.resolve() == wanted
        overlay(root)
        env = {
            **os.environ,
            "ETCD_BINARY": str(args.etcd.resolve()),
            "KF_REQUIRE_SDK": "1",
            "CARGO_TARGET_DIR": os.environ.get(
                "CARGO_TARGET_DIR", str(root / "target")
            ),
            "KEDGESPEC_PYTHON": sys.executable,
            "KEDGESPEC_QUALIFICATION_SCRIPT": str(Path(__file__).resolve()),
            "KEDGESPEC_QUALIFICATION_DIR": str(args.out.resolve()),
            "M19_PROVIDER_SOURCE": str(root),
            "PYTHONPATH": str(ROOT / "src"),
        }
        with (args.out / "native.log").open("w") as log:
            subprocess.run(
                [
                    sys.executable,
                    "scripts/test-postgres.py",
                    "--bindir",
                    str(args.postgres_bindir.resolve()),
                    "--peer",
                    "--command",
                    "scripts/start-etcd.sh",
                    "--",
                    sys.executable,
                    "scripts/run-protected-tests.py",
                    "--",
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "fixture-run",
                ],
                cwd=root,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=True,
            )
    log = (args.out / "native.log").read_bytes()
    assert all(
        marker.encode() in log
        for marker in (
            "KEDGESPEC_M19_NATIVE_EFFECT_committed",
            "KEDGESPEC_M19_NATIVE_EFFECT_lost",
            "KEDGESPEC_M19_NATIVE_DENIED",
            "stale_missing_unapproved_or_violated_evidence_cannot_supply_inputs ... ok",
            "concurrent_gateway_claims_have_exactly_one_winner_per_root ... ok",
        )
    )
    report = {
        "status": "PASSED_DISPOSABLE_NATIVE",
        "upstream": commit,
        "downstream_build_commit": downstream,
        "provider_checks": [
            "expired_or_unapproved_evidence_refused",
            "one_claim_winner_for_concurrent_requests",
        ],
        "remote": "BLOCKED_REMOTE_ENVIRONMENT",
        "cases": {
            mode: read_document(args.out / f"{mode}.result.json")
            for mode in ("committed", "lost", "denied")
        },
        "log_sha256": bytes_digest(log),
    }
    leaf.write(args.out / "evidence.json", report)
    print(report["status"])


if __name__ == "__main__":
    if sys.argv[1:2] == ["--fixture-compile"]:
        leaf.compile_inputs = compile_inputs
        leaf.fixture_compile()
    elif sys.argv[1:2] == ["fixture-run"]:
        fixture_run()
    elif sys.argv[1:2] == ["publish"]:
        publish(*sys.argv[2:])
    elif sys.argv[1:2] == ["retain"]:
        retain(*sys.argv[2:])
    elif sys.argv[1:2] == ["consume"]:
        consume(*sys.argv[2:])
    elif sys.argv[1:2] == ["denied"]:
        denied(*sys.argv[2:])
    else:
        main()
