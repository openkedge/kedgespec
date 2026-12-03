// Included only in the exact-source KedgeFlow disposable SQL test.
async fn m19_store(
    mode: &str,
    mut database: UnixDatabase,
    db: &tokio_postgres::Client,
    registration: &Registration,
    pki: &support::Pki,
    sql_url: &str,
    query_url: &str,
    gateway_url: &str,
    broker_url: &str,
    listener: &tokio::net::TcpListener,
) -> (tempfile::TempDir, PostgresStore) {
    let directory = tempfile::Builder::new()
        .prefix("m19-keys-")
        .tempdir()
        .unwrap();
    let custody = directory.path().canonicalize().unwrap();
    database.socket_directory = database.socket_directory.canonicalize().unwrap();
    let prefix = format!("enr_{:x}", rand::random::<u64>());
    database.executor_user = format!("{prefix}_exec");
    database.query_user = format!("{prefix}_query");
    let executor = &database.executor_user;
    let reader = &database.query_user;
    let consumer = format!("enr_{:x}_query", rand::random::<u64>());
    db.batch_execute(&format!(
        "CREATE ROLE {executor} LOGIN; CREATE ROLE {reader} LOGIN;
       CREATE ROLE {consumer} LOGIN;
       GRANT USAGE ON SCHEMA kf_reservation,kf_composition TO {executor},{reader};
       GRANT EXECUTE ON FUNCTION kf_composition.apply(jsonb,jsonb,jsonb) TO {executor};
       GRANT EXECUTE ON FUNCTION kf_reservation.lookup(text,text) TO {reader};
       GRANT USAGE ON SCHEMA kf_composition TO {consumer};
       GRANT EXECUTE ON FUNCTION kf_composition.next_effect(text),
         kf_composition.ack_effect(text,bigint,text) TO {consumer};"
    ))
    .await
    .unwrap();
    db.execute("INSERT INTO kf_composition.subscriber(id,login,tenant,target) VALUES($1,$2::text::name,$3,$4)",
       &[&mode,&consumer,&registration.tenant,&registration.target_audience]).await.unwrap();
    let store_file = |name: &str, data: &str| {
        use std::os::unix::fs::PermissionsExt;
        let path = custody.join(name);
        std::fs::write(&path, data).unwrap();
        std::fs::set_permissions(&path, std::fs::Permissions::from_mode(0o600)).unwrap();
        path
    };
    let keys_for = |n| {
        keys(n)
            .iter()
            .map(|(id, k)| {
                (
                    id.clone(),
                    base64::Engine::encode(
                        &base64::engine::general_purpose::STANDARD,
                        k.as_bytes(),
                    ),
                )
            })
            .collect::<BTreeMap<_, _>>()
    };
    let config = json!({
       "listen":listener.local_addr().unwrap().to_string(), "dispatch_url":sql_url,"query_url":query_url,
       "certificate":store_file("server.pem",&pki.server), "private_key":store_file("server.key",&pki.server_key),
       "workload_ca":store_file("ca.pem",&pki.ca), "query_token_file":store_file("query.token",QUERY_TOKEN),
       "database":database,"gateway_audience":gateway_url,"grant_keys":keys_for(5),
       "token_issuer":broker_url,"target_keys":keys_for(29),"registration":registration,
    });
    let config_path = store_file("config.json", &config.to_string());
    let output = std::path::PathBuf::from(std::env::var("KEDGESPEC_QUALIFICATION_DIR").unwrap());
    std::fs::write(
        output.join(format!("{mode}.sql-roles.json")),
        json!({
            "consumer":consumer,"query":reader,"executor":executor,
        })
        .to_string(),
    )
    .unwrap();
    let floor = custody.join("authority.json");
    m19_python(&["publish", mode, floor.to_str().unwrap()]);
    let peer = rustix::process::geteuid().as_raw();
    let loaded = kedgeflow::postgres_custody::LoadedTarget::load_with_floor(
        &custody,
        &config_path,
        Some(peer),
        Some(&floor),
    )
    .unwrap();
    assert_eq!(
        loaded.database.check_database().await.unwrap().status,
        "passed"
    );
    (directory, loaded.database)
}

fn m19_python(args: &[&str]) {
    let command = std::process::Command::new(std::env::var("KEDGESPEC_PYTHON").unwrap())
        .arg(std::env::var("KEDGESPEC_QUALIFICATION_SCRIPT").unwrap())
        .args(args)
        .output()
        .unwrap();
    assert!(
        command.status.success(),
        "{}\n{}",
        String::from_utf8_lossy(&command.stdout),
        String::from_utf8_lossy(&command.stderr)
    );
}
