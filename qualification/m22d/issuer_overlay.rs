// Fixture bridge only. The compiled policy and successor frame are produced by
// the installed Python consumer. The native control service and SQL are unchanged.
fn m22d_source(h: &Harness) -> Value {
    let pin = &h.f.trust.evidence["capacity"];
    json!({
        "proposal":h.f.proposal,
        "configuration":{
            "tenant": h.f.trust.tenant,"subject":h.f.identity.subject,"workload":h.f.identity.workload_id,
            "resource":h.f.proposal["resources"][0],"registered_expected_version":241,
            "required_scope":h.f.trust.required_scope,"audience":h.f.descriptor["gateway_audience"],
            "conflict_domain":h.f.descriptor["concurrency"]["conflict_domain"],
            "descriptor_digest":h.f.trust.descriptor_digest,
            "parameter_schema_digest":h.f.descriptor["parameter_schema_digest"],
            "target_audience":TARGET,"policy_id":h.f.trust.policy.id,
            "policy_epoch":h.f.trust.policy.epoch,"ownership_epoch":h.f.trust.ownership_epoch,
            "max_certificate_lifetime_ms":h.definition.max_certificate_lifetime_ms,
            "evidence":{
                "source_profile":"external-capacity-v1","obligation_id":"capacity",
                "provider_id":pin.provider_id,"provider_version":pin.provider_version,
                "signer":{"key_id":"key-4","public_key_hex":hex::encode(keys(4)["key-4"].as_bytes())},
                "question":pin.question,"result_schema_ref":pin.result_schema_ref,
            }
        }
    })
}

fn m22d_bridge(mode: &str) -> std::process::Child {
    std::process::Command::new(std::env::var("KF_TEST_M22D_PYTHON").unwrap())
        .args([std::env::var("KF_TEST_M22D_BRIDGE").unwrap(), mode.into()])
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .spawn().unwrap()
}

fn m22d_compile(h: &mut Harness) -> Value {
    use std::io::Write;
    let source = m22d_source(h);
    let mut child = m22d_bridge("compile");
    writeln!(child.stdin.take().unwrap(), "{source}").unwrap();
    let output = child.wait_with_output().unwrap();
    assert!(output.status.success());
    let result: Value = serde_json::from_slice(&output.stdout).unwrap();
    let registration = &result["registration"];
    h.f.proposal = result["proposal"].clone();
    h.f.trust.policy = serde_json::from_value(registration["policy"].clone()).unwrap();
    h.definition.cedar = registration["policy_definition"]["cedar"].as_str().unwrap().into();
    h.definition.obligation_manifest_digest = registration["policy_definition"]["obligation_manifest_digest"].as_str().unwrap().into();
    h.f.trust.obligation_manifest_digest = h.definition.obligation_manifest_digest.clone();
    let requirement = h.f.trust.evidence.get_mut("capacity").unwrap();
    requirement.predicates.truncate(1);
    requirement.obligation.predicate_digest = registration["obligation_manifest"]["obligations"]["capacity"]["obligation"]["predicate_digest"].as_str().unwrap().into();
    assert_eq!(h.f.trust.registered_obligations_digest().unwrap(), h.f.trust.obligation_manifest_digest);
    source
}

async fn m22d_issue(h: &Harness, server: &Running, source: Value, original: &Value,
    context: &Value, proof: &Value, signed: &Value, certificate: &str, socket: &str
) -> Value {
    use std::io::{BufRead, BufReader, Write};
    let args = json!({
        "source":source,"original":original,"context":context,"proof":proof,
        "signed_successor":signed,"certificate":certificate,
        "peer":{
            "psql":std::path::Path::new(&std::env::var("KF_POSTGRES_TEST_BINDIR").unwrap()).join("psql"),
            "owner":std::env::var("KF_POSTGRES_TEST_USER").unwrap(),
            "socket":std::fs::canonicalize(socket).unwrap(),
        }
    });
    let mut child = m22d_bridge("issue");
    let mut input = child.stdin.take().unwrap();
    let mut output = BufReader::new(child.stdout.take().unwrap());
    writeln!(input, "{args}").unwrap();
    let mut request = String::new();
    assert!(output.read_line(&mut request).unwrap()>0, "adapter did not send a successor issuance frame");
    let request: Value = serde_json::from_str(&request).unwrap();
    let (status, issued) = h.post(&server.issue, &request["request"]).await;
    assert!(status.is_success(), "{issued}");
    writeln!(input, "{issued}").unwrap();
    let mut result = String::new();
    assert!(output.read_line(&mut result).unwrap()>0, "adapter did not verify native issuance");
    assert!(child.wait().unwrap().success());
    let result: Value = serde_json::from_str(&result).unwrap();
    assert_eq!(result["state"], "ISSUED");
    println!("KEDGESPEC_NATIVE_ISSUANCE {}", result);
    issued
}
