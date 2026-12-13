// Test-only authenticated bridge. The service, ledger and gateway signer are native.
const TARGET: &str = "https://terminal-target.fixture/reservations";
struct BindingFixture<'a> {
    f: &'a mut Fixture,
    definition: &'a mut CedarPolicyDefinition,
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn kedgespec_gateway_roundtrip() {
    use std::io::{BufRead, BufReader, Write};
    let mut h = Harness::with_setup(None, NOW, |f| f.sql()).await.unwrap();
    let installed = h.bootstrap().await;
    assert!(h.post(&h.ack(&installed), true).await.0.is_success());
    let mut successor: Installation = installed.payload("install").unwrap();
    successor.revision = 2;
    successor.expected_revision = 1;
    let signed = json!({
        "publish_policy":sign_control("publish_policy",&PolicyPublication{
            registration:h.registration.clone(),definition:h.definition.clone()
        },"key-10",&SigningKey::from_bytes(&[10;32])).unwrap(),
        "register_descriptor":sign_control("register_descriptor",&DescriptorPublication{
            registration:h.registration.clone(),descriptor:String::from_utf8(h.f.packet().descriptor).unwrap()
        },"key-11",&SigningKey::from_bytes(&[11;32])).unwrap(),
        "install":installed.record,
    });
    let next = sign_control(
        "install",
        &successor,
        "key-12",
        &SigningKey::from_bytes(&[12; 32]),
    )
    .unwrap();
    let source = m22d_source(&BindingFixture {
        f: &mut h.f,
        definition: &mut h.definition,
    });
    let setup = json!({"source":source,"signed":signed,"next":next,"now":NOW});
    let mut child = m22d_bridge("gateway");
    let mut input = child.stdin.take().unwrap();
    let mut output = BufReader::new(child.stdout.take().unwrap());
    writeln!(input, "{setup}").unwrap();
    let mut installs = 0;
    loop {
        let mut line = String::new();
        assert!(
            output.read_line(&mut line).unwrap() > 0,
            "gateway client unexpectedly exited"
        );
        let frame: Value = serde_json::from_str(&line).unwrap();
        if frame["status"] == "RECOVERED" {
            assert_eq!(installs, 1);
            println!("KEDGESPEC_NATIVE_GATEWAY {frame}");
            break;
        }
        let response = h
            .admin
            .post(&h.url)
            .headers(h.headers())
            .json(&frame)
            .send()
            .await
            .unwrap();
        let status = response.status();
        let reply: Value = response.json().await.unwrap();
        assert!(status.is_success(), "{reply}");
        if reply["kind"] == "install" {
            installs += 1;
            let current = StoredControl {
                digest: reply["digest"].as_str().unwrap().into(),
                record: next.clone(),
            };
            assert!(h.post(&h.ack(&current), true).await.0.is_success());
            // Simulate a dropped reply after the native CAS and gateway acknowledgement.
            writeln!(input, "{{\"lost\":true}}").unwrap();
        } else {
            writeln!(input, "{reply}").unwrap();
        }
    }
    assert!(child.wait().unwrap().success());
}
