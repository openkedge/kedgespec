"""Run the pinned KedgeFlow fixtures with a generated SQL-leaf policy."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tarfile
from base64 import b64encode
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from demo import ROOT, assess_candidates, fixture_config

from kedgespec.adapters.kedgeflow import COMMIT
from kedgespec.adapters.kedgeflow.reservation import REGISTRATION
from kedgespec.compiler.pipeline import compile_governance
from kedgespec.execution.portable_operations import operation
from kedgespec.lifecycle.external import inspect, verify_observation
from kedgespec.reasoning.external import verify_history
from kedgespec.serialization import bytes_digest, read_document


def write(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def compile_inputs(inputs):
    topology = {key: value for key, value in inputs.items() if key != "mode"}
    config = {**fixture_config(), **topology}
    document = read_document(ROOT / "governance.yaml")
    if inputs["mode"] == "denied":
        document["revision"] += "-deny"
        document["hard_policies"][0]["selector"]["scopes"] = [config["scope"]]
    compiled = compile_governance(
        document,
        read_document(ROOT / "providers.yaml"),
        execution=config,
        unit="disposable-reservation",
    )
    assert compiled.external_compatible, compiled.manifest["unsupported"]
    op = operation(
        compiled,
        id="sdk:live-operation",
        expected_version=241,
        parameters={
            "resource_id": config["resource"]["id"],
            "expected_version": 241,
            "reservation": "booking:pilot",
        },
    )
    return compiled, op


def fixture_compile():
    inputs = json.load(sys.stdin)
    compiled, op = compile_inputs(inputs)
    directory = Path(os.environ["KEDGESPEC_QUALIFICATION_DIR"])
    write(directory / f"{inputs['mode']}.input.json", inputs)
    registration = json.loads(compiled.artifacts[REGISTRATION])
    evidence = {
        key: {
            **requirement,
            "keys": {
                key_id: b64encode(bytes.fromhex(public)).decode("ascii")
                for key_id, public in requirement["keys"].items()
            },
        }
        for key, requirement in registration["obligation_manifest"][
            "obligations"
        ].items()
    }
    write(directory / f"{inputs['mode']}.evidence.json", evidence)
    print(json.dumps({**registration, "parameters": op["parameters"]}))


def replace(path, old, new):
    source = path.read_text()
    if source.count(old) != 1:
        raise RuntimeError(f"pinned fixture seam changed in {path.name}: {old[:70]!r}")
    path.write_text(source.replace(old, new), encoding="utf-8")


def overlay(root):
    base = root / "crates/kedgeflow/tests"
    fixture = base / "support/admission_fixture.rs"
    replace(
        fixture,
        "pub struct Fixture {",
        "pub struct Fixture {\n    pub(crate) m5_mode: Option<String>,",
    )
    replace(
        fixture,
        "            trust,\n            identity,",
        "            m5_mode: None,\n            trust,\n            identity,",
    )
    harness = base / "governance.rs"
    shutil.copyfile(
        ROOT / "fixture-bridge.rs", base / "support/kedgespec_fixture_bridge.rs"
    )
    replace(
        harness,
        "struct Harness {",
        'include!("support/kedgespec_fixture_bridge.rs");\nstruct Harness {',
    )
    replace(
        harness,
        "        let definition = CedarPolicyDefinition {",
        """
        let m5_mode = f.m5_mode.clone();
        let m5 = m5_mode.as_deref().map(|mode| m5_compile(&mut f, gateway_url.unwrap(), mode));
        let definition = CedarPolicyDefinition {""",
    )
    replace(
        harness,
        "            cedar: POLICY.into(),",
        '            cedar: m5.as_ref().map(|v| v["policy_definition"]["cedar"].as_str().unwrap()).unwrap_or(POLICY).into(),',
    )
    replace(
        harness,
        "        f.trust.policy = definition.reference(7).unwrap();",
        """
        f.trust.policy = definition.reference(7).unwrap();
        if let Some(projected) = m5 {
            assert_eq!(projected["policy"], json!(f.trust.policy));
        }""",
    )
    sql = base / "support/sql_leaf.rs"
    replace(
        sql,
        "async fn run(lost_reply: bool) {",
        'async fn run(lost_reply: bool, denied: bool) {\n    let mode = if denied { "denied" } else if lost_reply { "lost" } else { "committed" };',
    )
    replace(
        sql,
        "        f.sql();",
        "        f.sql();\n        f.m5_mode = Some(mode.into());",
    )
    replace(
        sql,
        "    let first = run_node().await;",
        """
    let response = h.admin.post(&h.url).headers(h.headers())
        .json(&json!({"profile":PROFILE,"operation":"query","request_id":"m5-snapshot"}))
        .send().await.unwrap();
    assert!(response.status().is_success());
    let snapshot: Value = response.json().await.unwrap();
    assert_eq!(snapshot["installation"]["digest"], installed.digest);
    assert!(snapshot["acknowledgement"]["digest"].is_string());
    let output_dir = std::path::PathBuf::from(std::env::var("KEDGESPEC_QUALIFICATION_DIR").unwrap());
    std::fs::write(output_dir.join(format!("{mode}.adoption.json")), serde_json::to_vec(&snapshot).unwrap()).unwrap();
    std::fs::write(output_dir.join(format!("{mode}.observed-at.json")), serde_json::to_vec(&now).unwrap()).unwrap();
    config["m5Denial"] = json!(denied);
    std::fs::write(&file, serde_json::to_vec(&config).unwrap()).unwrap();
    let first = run_node().await;
    if denied {
        let row = db.query_one("SELECT version,last_fence,reservation FROM kf_reservation.resource WHERE tenant=$1 AND resource_id=$2",
            &[&h.f.trust.tenant,&resource.id]).await.unwrap();
        assert_eq!(row.get::<_, i64>(0), 241);
        assert_eq!(row.get::<_, i64>(1), 0);
        assert_eq!(row.get::<_, String>(2), "unreserved");
        assert_eq!(minter.1.load(Ordering::SeqCst), 0);
        assert_eq!(store.calls.load(Ordering::SeqCst), 0);
        println!("KEDGESPEC_M5_NATIVE_DENIED");
        return;
    }""",
    )
    replace(
        sql,
        '    if lost_reply {\n        assert_eq!(\n            recovery.recover(&candidate).await.unwrap().state,\n            "committed"\n        );\n    }',
        """
    assert_eq!(recovery.recover(&candidate).await.unwrap().state, "committed");""",
    )
    replace(
        sql,
        '    println!(\n        "SQL fresh leaf PASS:',
        """
    // The verified native grant carries the real SDK delegation, rather than the
    // admission fixture's placeholder DPoP identity.
    let mut historical_identity = h.f.identity.clone();
    historical_identity.delegation_digest = candidate.grant.delegation_digest.clone();
    historical_identity.dpop_jkt = candidate.grant.dpop_jkt.clone();
    let operation_key = h.f.trust.operation_key(
        &historical_identity, retained["proposal"].as_str().unwrap().as_bytes(),
    ).unwrap();
    let lineage = h.ledger.export_lineage(&candidate, &operation_key).await.unwrap();
    let public_keys = |n| {
        keys(n).iter().map(|(id, key)| (id.clone(), base64::engine::general_purpose::STANDARD.encode(key.as_bytes())))
            .collect::<BTreeMap<_, _>>()
    };
    let public_trust = json!({
        "tenant": h.f.trust.tenant, "workload_id": h.f.identity.workload_id,
        "subjects": [h.f.identity.subject], "delegation_audience": AUD, "gateway_audience": gateway_url,
        "action_scope": h.f.trust.required_scope, "proposal_keys": public_keys(1),
        "registry_keys": public_keys(2), "manifest_keys": public_keys(3), "admission_keys": public_keys(6),
        "grant_keys": public_keys(5), "outcome_keys": public_keys(30), "source_id": "sql-query",
        "descriptor_digest": h.f.trust.descriptor_digest, "ownership_epoch": h.f.trust.ownership_epoch,
        "max_proposal_age_ms": h.f.trust.max_proposal_age_ms,
        "policy": {"id":h.f.trust.policy.id,"epoch":h.f.trust.policy.epoch,
            "cedar":h.definition.cedar,"max_certificate_lifetime_ms":h.definition.max_certificate_lifetime_ms},
        "evidence": serde_json::from_slice::<Value>(
            &std::fs::read(output_dir.join(format!("{mode}.evidence.json"))).unwrap()
        ).unwrap(),
    });
    std::fs::write(output_dir.join(format!("{mode}.trust.json")), serde_json::to_vec(&public_trust).unwrap()).unwrap();
    std::fs::write(output_dir.join(format!("{mode}.bundle.json")), serde_json::to_vec(&lineage).unwrap()).unwrap();
    println!("KEDGESPEC_M5_NATIVE_EFFECT_{mode}");
    println!(
        "SQL fresh leaf PASS:""",
    )
    replace(sql, "    run(false).await;", "    run(false, false).await;")
    replace(sql, "    run(true).await;", "    run(true, false).await;")
    with sql.open("a") as output:
        output.write(
            "\n#[tokio::test]\nasync fn kedgespec_m5_mandatory_denial() {\n    run(false, true).await;\n}\n"
        )
    node = root / "tests/sdk/live-agent.mjs"
    replace(
        node,
        "  observation.status = response.status;",
        """
  observation.status = response.status;
  if (f.m5Denial && request.operation === 'admit' && !response.ok) {
    observation.failure = strictJson(await response.clone().text()).code;
  }""",
    )
    replace(
        node,
        "  if (f.executeOnly) {",
        """
  if (f.m5Denial) {
    assert.equal(result.attempt_id, null);
    assert.equal(retained.grant, undefined);
    assert.equal(wire.filter(w => w.method === 'admit' && w.status === 403 && w.failure === 'admission_denied').length, 1);
    assert.equal(wire.filter(w => w.method === 'issue' || (w.method === 'tools/call' && w.grantPresent)).length, 0);
    console.log(JSON.stringify({ status: 'PASS', state: 'mandatory_denial' }));
  } else if (f.executeOnly) {""",
    )


SCENARIOS = (
    ("governance", "sql_leaf::"),
    (
        "governance",
        "native_control_publication_install_ack_issue_claim_and_dispatch_revocation",
    ),
    ("postgres_target", "native_sql_"),
    ("admission", "stale_missing_unapproved_or_violated_evidence_cannot_supply_inputs"),
    ("ledger", "concurrent_gateway_claims_have_exactly_one_winner_per_root"),
)


def preflight(args):
    def output(command):
        try:
            return subprocess.check_output(
                command, text=True, stderr=subprocess.DEVNULL
            ).strip()
        except (OSError, subprocess.CalledProcessError):
            return ""

    failures = []
    if sys.platform != "linux" or os.geteuid() == 0:
        failures.append("non-root Linux peer-auth fixture host")
    if not output(["rustc", "+1.98.0", "--version"]).startswith("rustc 1.98.0 "):
        failures.append("Rust 1.98.0")
    if output(["node", "--version"]) != "v25.2.1":
        failures.append("Node 25.2.1")
    if (
        not args.upstream
        or output(["git", "-C", args.upstream, "rev-parse", "HEAD"]) != COMMIT
    ):
        failures.append(f"KedgeFlow checkout at {COMMIT}")
    elif not (
        args.upstream
        / "tests/sdk/node_modules/@modelcontextprotocol/client/package.json"
    ).is_file():
        failures.append("pinned Node SDK dependencies (npm ci --prefix tests/sdk)")
    if not args.etcd or "etcd Version: 3.6.5" not in output([args.etcd, "--version"]):
        failures.append("etcd 3.6.5 executable")
    if (
        not args.postgres_bindir
        or output([args.postgres_bindir / "postgres", "--version"])
        != "postgres (PostgreSQL) 18.3"
        or any(
            not (args.postgres_bindir / name).is_file()
            for name in ("psql", "initdb", "pg_ctl")
        )
    ):
        failures.append(
            "PostgreSQL 18.3 binaries including peer authentication support"
        )
    return failures


def qualify(args):
    missing = preflight(args)
    if missing:
        return {
            "status": "BLOCKED_ENVIRONMENT",
            "upstream": COMMIT,
            "missing": missing,
        }, 3
    with TemporaryDirectory(prefix="kedgespec-m5-") as directory:
        root = Path(directory)
        proc = subprocess.Popen(
            ["git", "-C", args.upstream, "archive", COMMIT], stdout=subprocess.PIPE
        )
        with tarfile.open(fileobj=proc.stdout, mode="r|") as archive:
            archive.extractall(root, filter="data")
        if proc.wait() != 0:
            raise RuntimeError("failed to extract the pinned KedgeFlow source")
        (root / "tests/sdk/node_modules").symlink_to(
            args.upstream.resolve() / "tests/sdk/node_modules"
        )
        overlay(root)
        target = Path(
            os.environ.get("CARGO_TARGET_DIR", str(root / "target"))
        ).resolve()
        env = {
            **os.environ,
            "ETCD_BINARY": str(args.etcd.resolve()),
            "KF_REQUIRE_SDK": "1",
            "RUSTUP_TOOLCHAIN": "1.98.0",
            "CARGO_TARGET_DIR": str(target),
            "KEDGESPEC_PYTHON": sys.executable,
            "KEDGESPEC_QUALIFICATION_SCRIPT": str(Path(__file__).resolve()),
            "KEDGESPEC_QUALIFICATION_DIR": str(args.out.resolve()),
        }
        with (args.out / "native.log").open("w", encoding="utf-8") as log:
            for suite, case in SCENARIOS:
                command = [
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
                    "cargo",
                    "test",
                    "--locked",
                    "--test",
                    suite,
                    case,
                    "--",
                    "--nocapture",
                    "--test-threads=1",
                ]
                print(f"Running native {suite} fixture: {case}", flush=True)
                subprocess.run(
                    command,
                    env=env,
                    cwd=root,
                    stderr=subprocess.STDOUT,
                    stdout=log,
                    check=True,
                )
        log = (args.out / "native.log").read_text()
        markers = [
            "KEDGESPEC_M5_NATIVE_EFFECT_committed",
            "KEDGESPEC_M5_NATIVE_EFFECT_lost",
            "KEDGESPEC_M5_NATIVE_DENIED",
        ]
        if (
            any(mark not in log for mark in markers)
            or "test result: ok. 0 passed" in log
            or "SKIP SQL flow:" in log
        ):
            raise RuntimeError("required native qualification path was skipped")
        for mode in ("committed", "lost", "denied"):
            compiled, _ = compile_inputs(read_document(args.out / f"{mode}.input.json"))
            native = json.loads(compiled.artifacts[REGISTRATION])
            snapshot = read_document(args.out / f"{mode}.adoption.json")

            def authenticated_query(frame, saved=snapshot):
                # Native mTLS/DPoP query was made by the upstream Harness.
                assert frame["operation"] == "query"
                return {**saved, "request_id": frame["request_id"]}

            observed = inspect(authenticated_query)
            installed = observed["installation_payload"]["registration"]
            if (
                installed["policy"] != native["policy"]
                or installed["obligation_manifest_digest"]
                != native["policy_definition"]["obligation_manifest_digest"]
            ):
                raise RuntimeError(
                    "the authenticated control snapshot differs from the compiled registration"
                )
            state, detail = verify_observation(
                {"installation_digest": snapshot["installation"]["digest"]},
                observed,
                now_ms=read_document(args.out / f"{mode}.observed-at.json"),
            )
            if state != "OBSERVED_ADOPTION":
                raise RuntimeError(
                    "the authenticated control snapshot lacks the matching active acknowledgement"
                )
            write(
                args.out / f"{mode}.adoption-verification.json",
                {"status": state, **detail},
            )
        verify = target / "debug/kf-verify-lineage"
        for mode in ("committed", "lost"):
            compiled, op = compile_inputs(
                read_document(args.out / f"{mode}.input.json")
            )
            observed_at = read_document(args.out / f"{mode}.observed-at.json")
            alternative = operation(
                compiled,
                id="illustrative-alternative",
                expected_version=241,
                parameters={**op["parameters"], "reservation": "booking:expanded"},
            )
            snapshots = tuple(
                row
                for row in assess_candidates(
                    compiled,
                    [op, alternative],
                    datetime.fromtimestamp(observed_at / 1000, UTC),
                )
                if op["id"]
                in (row.subject.get("snapshot"), row.subject.get("left_snapshot"))
            )
            trust = args.out / f"{mode}.trust.json"
            graph = verify_history(
                compiled,
                op,
                verifier=verify,
                verifier_pin=bytes_digest(verify.read_bytes()),
                trust=trust,
                trust_pin=bytes_digest(trust.read_bytes()),
                bundle=args.out / f"{mode}.bundle.json",
                archive=args.out / "reasoning",
                snapshots=snapshots,
            )
            if graph["judgments"][-1]["detail"]["reported_status"] != "committed":
                raise RuntimeError(
                    "expected a verified committed outcome for the original attempt"
                )
        return {
            "status": "QUALIFIED_DISPOSABLE_FIXTURE",
            "upstream": COMMIT,
            "native_scenarios": [case for _, case in SCENARIOS],
        }, 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path)
    parser.add_argument("--etcd", type=Path)
    parser.add_argument("--postgres-bindir", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        result, code = qualify(args)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        result, code = (
            {"status": "QUALIFICATION_FAILED", "upstream": COMMIT, "detail": str(exc)},
            1,
        )
    write(args.out / "qualification.json", result)
    if code == 1 and (args.out / "native.log").is_file():
        with (args.out / "native.log").open(encoding="utf-8") as native_log:
            sys.stderr.writelines(deque(native_log, maxlen=65))
    print(json.dumps(result, indent=2))
    return code


if __name__ == "__main__":
    if sys.argv[1:] == ["--fixture-compile"]:
        fixture_compile()
    else:
        sys.exit(main())
