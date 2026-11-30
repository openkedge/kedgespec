// Included only in a disposable copy of the pinned KedgeFlow governance fixture.
fn m5_compile(f: &mut Fixture, gateway: &str, mode: &str) -> Value {
    let requirement = f.trust.evidence.get_mut("capacity").unwrap();
    requirement.predicates.truncate(1);
    requirement.obligation.predicate_digest =
        kedgeflow::contracts::digest("evidence-predicate", &json!(requirement.predicates)).unwrap();
    let input = json!({
        "mode": mode,
        "tenant": f.trust.tenant, "subject": f.identity.subject,
        "workload": f.identity.workload_id, "required_scope": f.trust.required_scope,
        "resource": f.proposal["resources"][0], "audience": gateway,
        "registered_expected_version": f.proposal["baseline_state"][0]["version"].as_str().unwrap().parse::<u64>().unwrap(),
        "conflict_domain": f.descriptor["concurrency"]["conflict_domain"],
        "parameter_schema_digest": f.descriptor["parameter_schema_digest"],
        "descriptor_digest": f.trust.descriptor_digest, "policy_id": f.trust.policy.id,
        "policy_epoch": 7, "ownership_epoch": f.trust.ownership_epoch,
        "evidence": {
            "source_profile": "external-capacity-v1", "obligation_id": "capacity",
            "provider_id": requirement.provider_id, "provider_version": requirement.provider_version,
            "signer": {"key_id": "key-4", "public_key_hex": hex::encode(keys(4)["key-4"].as_bytes())},
            "question": requirement.question, "result_schema_ref": requirement.result_schema_ref,
        }
    });
    f.trust.obligation_manifest_digest = f.trust.registered_obligations_digest().unwrap();
    let mut child = std::process::Command::new(std::env::var("KEDGESPEC_PYTHON").unwrap())
        .arg(std::env::var("KEDGESPEC_QUALIFICATION_SCRIPT").unwrap())
        .arg("--fixture-compile")
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .spawn().unwrap();
    std::io::Write::write_all(child.stdin.as_mut().unwrap(), &serde_json::to_vec(&input).unwrap()).unwrap();
    let output = child.wait_with_output().unwrap();
    assert!(output.status.success(), "KedgeSpec native projection failed");
    let projected: Value = serde_json::from_slice(&output.stdout).unwrap();
    assert_eq!(projected["policy_definition"]["obligation_manifest_digest"], f.trust.obligation_manifest_digest);
    f.proposal["parameters"] = projected["parameters"].clone();
    f.proposal["intent"] = json!("Set the reservation on one registered resource.");
    projected
}
