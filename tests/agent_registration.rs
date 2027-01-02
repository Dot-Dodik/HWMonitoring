#![cfg(all(feature = "runtime", target_os = "linux"))]
//! Disposable PostgreSQL cluster; only a private Unix socket is enabled.
use http_body_util::{BodyExt, Full};
use hyper::{body::Bytes, client::conn::http1, Request, StatusCode};
use hyper_util::rt::TokioIo;
use ring::{
    digest::{digest, SHA256},
    rand::{SecureRandom, SystemRandom},
};
use rustls::{pki_types::ServerName, ClientConfig, RootCertStore};
use rustmon::{
    agent_pki::{issue_local, provision, Fingerprint, LocalRole},
    agent_pull::{AgentPull, PullConfig},
    agent_receiver::{AgentReceiver, ReceiverConfig},
    agent_registration::{EnrollmentAuthority, RegisterError},
};
use serde_json::json;
use std::{
    fs::{self, DirBuilder},
    net::SocketAddr,
    os::unix::fs::DirBuilderExt,
    path::PathBuf,
    process::Command,
    sync::Arc,
};
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::{TcpListener, TcpStream},
    sync::oneshot,
};
use tokio_postgres::{Client, Config, NoTls};
use tokio_rustls::TlsConnector;

const UUID: &str = "12345678-1234-4234-8234-123456789abc";
const CSR: &str = include_str!("fixtures/agent-csr-good.csr");

struct Lab {
    dir: PathBuf,
    running: bool,
}

impl Lab {
    fn new() -> Self {
        let mut random = [0; 8];
        SystemRandom::new().fill(&mut random).unwrap();
        let dir = PathBuf::from(format!(
            "/tmp/hwmon-enroll-{:016x}",
            u64::from_be_bytes(random)
        ));
        DirBuilder::new().mode(0o700).create(&dir).unwrap();
        let mut lab = Self {
            dir,
            running: false,
        };
        let data = lab.dir.join("data");
        let result = Command::new("initdb")
            .args(["--auth=trust", "--no-locale", "-U", "postgres", "-D"])
            .arg(&data)
            .output()
            .expect("initdb");
        assert!(
            result.status.success(),
            "initdb failed: {:?}",
            result.status
        );
        let options = format!(
            "-h '' -p 5432 -k {} -c unix_socket_permissions=0700",
            lab.dir.display()
        );
        let result = Command::new("pg_ctl")
            .args(["-w", "-D"])
            .arg(&data)
            .arg("-l")
            .arg(lab.dir.join("postgres.log"))
            .args(["-o", &options, "start"])
            .output()
            .expect("pg_ctl start");
        lab.running = result.status.success();
        assert!(lab.running, "private postgres failed: {:?}", result.status);
        lab
    }

    async fn connect(
        &self,
    ) -> (
        Client,
        tokio::task::JoinHandle<Result<(), tokio_postgres::Error>>,
    ) {
        let (db, connection) = Config::new()
            .host_path(&self.dir)
            .port(5432)
            .user("postgres")
            .dbname("postgres")
            .connect(NoTls)
            .await
            .expect("private Unix socket");
        let task = tokio::spawn(connection);
        db.batch_execute("SET statement_timeout = '4s'")
            .await
            .unwrap();
        (db, task)
    }
}

impl Drop for Lab {
    fn drop(&mut self) {
        if self.running {
            let stopped = Command::new("pg_ctl")
                .args(["-w", "-D"])
                .arg(self.dir.join("data"))
                .args(["-m", "immediate", "stop"])
                .output()
                .expect("pg_ctl stop");
            assert!(stopped.status.success(), "private postgres stop failed");
        }
        fs::remove_dir_all(&self.dir).expect("remove disposable lab");
    }
}

async fn stage(db: &Client, site: &str, host: &str, pin: Fingerprint) -> String {
    let token: String = db
        .query_one(
            "SELECT stage_agent_enrollment($1,$2,1,$3,900)",
            &[&site, &host, &pin.as_slice()],
        )
        .await
        .unwrap()
        .get(0);
    format!("CMK-TOKEN {token}")
}

fn body(host: &str, csr: &str) -> Vec<u8> {
    serde_json::to_vec(&json!({"uuid":UUID,"host_name":host,"csr":csr})).unwrap()
}

#[tokio::test]
#[ignore = "requires initdb and pg_ctl on PATH; creates a private disposable cluster"]
async fn registration_signs_only_bound_token_and_commits_once() {
    let lab = Lab::new();
    let (db, db_task) = lab.connect().await;
    let (second, second_task) = lab.connect().await;
    db.batch_execute(
        "CREATE TABLE monitored_hosts(
            id bigint PRIMARY KEY,site text NOT NULL,host text NOT NULL,
            revision bigint NOT NULL,status text NOT NULL,mode text NOT NULL,
            UNIQUE(site,host));
         INSERT INTO monitored_hosts VALUES
           (1,'site-a','host-a',1,'enabled','pull'),
           (2,'site-b','host-b',1,'enabled','hybrid');",
    )
    .await
    .unwrap();
    db.batch_execute(include_str!("../src/agent-enrollment.sql"))
        .await
        .unwrap();

    let ca_a = lab.dir.join("ca-a");
    let ca_b = lab.dir.join("ca-b");
    let pin_a = provision(&ca_a, "site-a").unwrap();
    let pin_b = provision(&ca_b, "site-b").unwrap();
    let a = EnrollmentAuthority::new("site-a".into(), ca_a, pin_a).unwrap();
    let b = EnrollmentAuthority::new("site-b".into(), ca_b, pin_b).unwrap();
    let token_a = stage(&db, "site-a", "host-a", pin_a).await;
    let token_b = stage(&db, "site-b", "host-b", pin_b).await;
    let body_a = body("host-a", CSR);
    let body_b = body("host-b", CSR);
    assert_eq!(
        a.register(&db, "site-b", &token_a, &body_a).await.err(),
        Some(RegisterError::Denied)
    );
    assert_eq!(
        a.register(&db, "site-a", &token_b, &body_a).await.err(),
        Some(RegisterError::Denied)
    );
    assert_eq!(
        a.register(&db, "site-a", &token_a, &body_b).await.err(),
        Some(RegisterError::Denied)
    );
    assert_eq!(
        a.register(&db, "site-a", &token_a, &body("host-a", "bad csr"))
            .await
            .err(),
        Some(RegisterError::BadRequest)
    );

    // Independent DB connections race for one token.
    let (first, next) = tokio::join!(
        a.register(&db, "site-a", &token_a, &body_a),
        a.register(&second, "site-a", &token_a, &body_a)
    );
    let response = match (first, next) {
        (Ok(response), Err(RegisterError::Denied)) | (Err(RegisterError::Denied), Ok(response)) => {
            response
        }
        _ => panic!("expected exactly one registration"),
    };
    assert_eq!(response.connection_mode, "pull");
    let (_, root) = x509_parser::pem::parse_x509_pem(response.root_cert.as_bytes()).unwrap();
    let (_, leaf) = x509_parser::pem::parse_x509_pem(response.agent_cert.as_bytes()).unwrap();
    assert_eq!(digest(&SHA256, &root.contents).as_ref(), pin_a.as_slice());
    let (_, root_cert) = x509_parser::parse_x509_certificate(&root.contents).unwrap();
    let (_, leaf_cert) = x509_parser::parse_x509_certificate(&leaf.contents).unwrap();
    leaf_cert
        .verify_signature(Some(root_cert.public_key()))
        .unwrap();
    let registered: Vec<u8> = db
        .query_one("SELECT certificate_der FROM agent_registrations", &[])
        .await
        .unwrap()
        .get(0);
    assert_eq!(registered, leaf.contents);
    assert_eq!(
        a.register(&db, "site-a", &token_a, &body_a).await.err(),
        Some(RegisterError::Denied)
    );
    // A different site cannot claim the already registered UUID.
    // The conflict retains its token for a corrected CSR.
    assert_eq!(
        b.register(&db, "site-b", &token_b, &body_b).await.err(),
        Some(RegisterError::Denied)
    );
    let remaining: Vec<String> = db
        .query("SELECT site FROM agent_enrollments ORDER BY site", &[])
        .await
        .unwrap()
        .iter()
        .map(|row| row.get(0))
        .collect();
    assert_eq!(remaining, vec!["site-b".to_owned()]);
    drop(second);
    drop(db);
    second_task.await.unwrap().unwrap();
    db_task.await.unwrap().unwrap();
}

const REGISTER_PATH: &str = "/site-a/agent-receiver/register_existing_token";

fn client_tls(root: Vec<u8>) -> Arc<ClientConfig> {
    let mut roots = RootCertStore::empty();
    roots.add(root.into()).unwrap();
    // Match the receiver's locked, classical TLS provider for this lab.
    #[allow(deprecated)]
    let provider = rustls::crypto::ring::default_provider();
    Arc::new(
        ClientConfig::builder_with_provider(Arc::new(provider))
            .with_safe_default_protocol_versions()
            .unwrap()
            .with_root_certificates(roots)
            .with_no_client_auth(),
    )
}

async fn request(
    addr: SocketAddr,
    config: Arc<ClientConfig>,
    path: &str,
    token: &str,
    body: Vec<u8>,
) -> (StatusCode, Vec<u8>) {
    let stream = TcpStream::connect(addr).await.unwrap();
    let tls = TlsConnector::from(config)
        .connect(ServerName::try_from("127.0.0.1").unwrap(), stream)
        .await
        .unwrap();
    let (mut sender, connection) = http1::handshake(TokioIo::new(tls)).await.unwrap();
    let task = tokio::spawn(connection);
    let response = sender
        .send_request(
            Request::post(path)
                .header("Host", addr.to_string())
                .header("Authorization", token)
                .header("Content-Type", "application/json")
                .body(Full::new(Bytes::from(body)))
                .unwrap(),
        )
        .await
        .unwrap();
    let status = response.status();
    assert_eq!(response.headers()["cache-control"], "no-store");
    let bytes = response.into_body().collect().await.unwrap().to_bytes();
    drop(sender);
    task.await.unwrap().unwrap();
    (status, bytes.to_vec())
}

#[tokio::test]
#[ignore = "requires a private disposable PostgreSQL cluster and loopback"]
async fn receiver_https_registration_has_no_plaintext_or_cross_site_fallback() {
    let lab = Lab::new();
    let (db, db_task) = lab.connect().await;
    db.batch_execute(
        "CREATE TABLE monitored_hosts(
            id bigint PRIMARY KEY,site text NOT NULL,host text NOT NULL,
            revision bigint NOT NULL,status text NOT NULL,mode text NOT NULL,
            UNIQUE(site,host));
         INSERT INTO monitored_hosts VALUES (1,'site-a','host-a',1,'enabled','pull');",
    )
    .await
    .unwrap();
    db.batch_execute(include_str!("../src/agent-enrollment.sql"))
        .await
        .unwrap();

    let ca = lab.dir.join("receiver-ca");
    let leaf = lab.dir.join("receiver-leaf");
    let ca_pin = provision(&ca, "site-a").unwrap();
    let leaf_pin = issue_local(
        &ca,
        &leaf,
        "site-a",
        ca_pin,
        LocalRole::Receiver("127.0.0.1"),
    )
    .unwrap();
    let tls = client_tls(fs::read(ca.join("ca.der")).unwrap());
    let foreign = lab.dir.join("foreign-ca");
    provision(&foreign, "site-b").unwrap();
    let foreign_tls = client_tls(fs::read(foreign.join("ca.der")).unwrap());
    let token = stage(&db, "site-a", "host-a", ca_pin).await;

    let db = Arc::new(db);
    let receiver = AgentReceiver::new(
        ReceiverConfig {
            site: "site-a".into(),
            ca,
            ca_pin,
            leaf,
            leaf_pin,
            name: "127.0.0.1".into(),
        },
        db.clone(),
    )
    .unwrap();
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let (stop, shutdown) = oneshot::channel();
    let task = tokio::spawn(receiver.run(listener, shutdown));

    // Foreign roots are rejected by the client before any registration POST.
    let stream = TcpStream::connect(addr).await.unwrap();
    assert!(TlsConnector::from(foreign_tls)
        .connect(ServerName::try_from("127.0.0.1").unwrap(), stream)
        .await
        .is_err());
    // Plain HTTP cannot reach the registration handler.
    let mut plain = TcpStream::connect(addr).await.unwrap();
    plain
        .write_all(b"GET / HTTP/1.1\r\nHost: localhost\r\n\r\n")
        .await
        .unwrap();
    let mut prefix = [0; 5];
    match tokio::time::timeout(
        std::time::Duration::from_secs(4),
        plain.read_exact(&mut prefix),
    )
    .await
    {
        Ok(Ok(_)) => assert_ne!(&prefix, b"HTTP/"),
        Ok(Err(_)) => {}
        Err(_) => panic!("plaintext connection did not close within handshake deadline"),
    }
    drop(plain);

    let renewal_path = format!("/site-a/agent-receiver/renew_certificate/{UUID}");
    let (status, _) = request(
        addr,
        tls.clone(),
        &renewal_path,
        "",
        serde_json::to_vec(&json!({"csr": CSR})).unwrap(),
    )
    .await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);

    let cases = [
        (
            "/site-b/agent-receiver/register_existing_token",
            token.as_str(),
            body("host-a", CSR),
            StatusCode::NOT_FOUND,
        ),
        (
            REGISTER_PATH,
            "Basic ZmFrZTpmYWtl",
            body("host-a", CSR),
            StatusCode::UNAUTHORIZED,
        ),
        (
            REGISTER_PATH,
            token.as_str(),
            vec![b'x'; 16 * 1024 + 1],
            StatusCode::PAYLOAD_TOO_LARGE,
        ),
        (
            REGISTER_PATH,
            token.as_str(),
            body("host-a", "bad csr"),
            StatusCode::BAD_REQUEST,
        ),
    ];
    for (path, auth, payload, expected) in cases {
        let (status, _) = request(addr, tls.clone(), path, auth, payload).await;
        assert_eq!(status, expected);
    }
    let (status, bytes) = request(
        addr,
        tls.clone(),
        REGISTER_PATH,
        &token,
        body("host-a", CSR),
    )
    .await;
    assert_eq!(status, StatusCode::OK);
    let response: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
    assert_eq!(response["connection_mode"], "pull");
    let (_, cert) =
        x509_parser::pem::parse_x509_pem(response["agent_cert"].as_str().unwrap().as_bytes())
            .unwrap();
    let stored: Vec<u8> = db
        .query_one("SELECT certificate_der FROM agent_registrations", &[])
        .await
        .unwrap()
        .get(0);
    assert_eq!(cert.contents, stored);
    let (status, _) = request(addr, tls, REGISTER_PATH, &token, body("host-a", CSR)).await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
    stop.send(()).unwrap();
    task.await.unwrap().unwrap();
    drop(db);
    db_task.await.unwrap().unwrap();
}

const AGENT_SHA256: &str = "0c9373547c6d6510abb2584ec1934e566f766a6d74aee3fc2edf9ef7e889441f";

// Default CI continues testing the original published baseline. A separate,
// non-publishing candidate lab can compile this test binary with an exact
// SHA-256; runtime environment variables cannot change the expected digest.
fn candidate_binary_sha256() -> Option<&'static str> {
    let sha = option_env!("HWMON_AGENT_CANDIDATE_SHA256")?;
    assert_eq!(sha.len(), 64, "candidate digest length");
    assert!(sha
        .bytes()
        .all(|byte| byte.is_ascii_digit() || (b'a'..=b'f').contains(&byte)));
    assert_ne!(sha, AGENT_SHA256, "baseline is not a fixed candidate");
    Some(sha)
}

fn require_binary_lab() {
    // Refuse outside non-root, read-only, loopback-only container.
    assert_ne!(unsafe { libc::geteuid() }, 0);
    let mounts = fs::read_to_string("/proc/self/mountinfo").unwrap();
    assert!(mounts.lines().any(|line| {
        let fields: Vec<_> = line.split_whitespace().collect();
        fields.get(4) == Some(&"/")
            && fields
                .get(5)
                .is_some_and(|opts| opts.split(',').any(|v| v == "ro"))
    }));
    let interfaces: Vec<_> = fs::read_dir("/sys/class/net")
        .unwrap()
        .map(|entry| entry.unwrap().file_name())
        .collect();
    assert_eq!(interfaces, vec![std::ffi::OsString::from("lo")]);
    let binary = "/input/cmkagent";
    assert!(fs::metadata(binary).unwrap().len() <= 4 * 1024 * 1024);
    let bytes = fs::read(binary).unwrap();
    assert_eq!(
        data_encoding::HEXLOWER.encode(digest(&SHA256, &bytes).as_ref()),
        candidate_binary_sha256().unwrap_or(AGENT_SHA256)
    );
}

#[tokio::test]
#[ignore = "requires the pinned binary in a disposable network-none container"]
async fn receiver_registers_pinned_binary_in_networkless_lab() {
    verify_registered_endpoint("127.0.0.1", "127.0.0.1").await;
}

#[tokio::test]
#[ignore = "requires pinned binary and private IPv4 alias in network-none container"]
async fn receiver_pulls_private_ipv4_in_networkless_lab() {
    verify_registered_endpoint("192.168.250.10", "192.168.250.20").await;
}

async fn verify_registered_endpoint(target_ip: &str, receiver_ip: &str) {
    use std::{process::Stdio, time::Duration};

    require_binary_lab();
    let lab = Lab::new();
    let (db, db_task) = lab.connect().await;
    let ca = lab.dir.join("ca");
    let leaf = lab.dir.join("receiver");
    let ca_pin = provision(&ca, "site-a").unwrap();
    let leaf_pin = issue_local(
        &ca,
        &leaf,
        "site-a",
        ca_pin,
        LocalRole::Receiver(receiver_ip),
    )
    .unwrap();
    let agent_port = std::net::TcpListener::bind((target_ip, 0)).unwrap();
    let endpoint = agent_port.local_addr().unwrap();
    let setup = json!({
        "site":"site-a", "ca":ca, "poller":lab.dir.join("poller"),
        "dynamic_ports":[endpoint.port()],
        "dynamic_cidrs":["127.0.0.1/32","192.168.250.0/24"],
        "ca_pin":data_encoding::HEXLOWER.encode(&ca_pin),
        "poller_pin":"ab".repeat(32)
    });
    let (mut bootstrap, admin_addr) = candidate_server(&lab.dir, "", &setup, None, false).await;
    let mut host = json!({
        "site":"site-a", "host":"lab-node", "mode":"pull",
        "status":"enabled", "alias":"Synthetic mTLS discovery",
        "pull_endpoint":format!("127.0.0.2:{}", endpoint.port())
    });
    assert_eq!(
        admin_api(admin_addr, "/api/hosts", LAB_ADMIN, Some(&host.to_string()))
            .await
            .0,
        StatusCode::UNPROCESSABLE_ENTITY
    );
    host["pull_endpoint"] = json!(endpoint.to_string());
    let (status, saved, _) =
        admin_api(admin_addr, "/api/hosts", LAB_ADMIN, Some(&host.to_string())).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(saved["dynamic_pull_endpoint"], endpoint.to_string());
    let poll = format!("/api/hosts/{}/poll", saved["id"]);
    assert_eq!(
        admin_api(admin_addr, &poll, LAB_ADMIN, Some("{}")).await.0,
        StatusCode::CONFLICT
    );
    host["host"] = json!("lan-probe");
    host["pull_endpoint"] = json!(format!("192.168.251.10:{}", endpoint.port()));
    assert_eq!(
        admin_api(admin_addr, "/api/hosts", LAB_ADMIN, Some(&host.to_string()))
            .await
            .0,
        StatusCode::UNPROCESSABLE_ENTITY
    );
    host["pull_endpoint"] = json!(format!("192.168.250.11:{}", endpoint.port()));
    let (status, saved, _) =
        admin_api(admin_addr, "/api/hosts", LAB_ADMIN, Some(&host.to_string())).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(saved["dynamic_pull_endpoint"], host["pull_endpoint"]);
    let poll = format!("/api/hosts/{}/poll", saved["id"]);
    assert_eq!(
        admin_api(admin_addr, &poll, LAB_ADMIN, Some("{}")).await.0,
        StatusCode::CONFLICT
    );
    bootstrap.kill().await.unwrap();
    db.execute(
        "UPDATE monitored_hosts SET next_poll=now() WHERE site='site-a' AND host='lab-node'",
        &[],
    )
    .await
    .unwrap();
    let token = stage(&db, "site-a", "lab-node", ca_pin).await;
    let db = Arc::new(db);
    let receiver = AgentReceiver::new(
        ReceiverConfig {
            site: "site-a".into(),
            ca: ca.clone(),
            ca_pin,
            leaf,
            leaf_pin,
            name: receiver_ip.into(),
        },
        db.clone(),
    )
    .unwrap();
    let listener = TcpListener::bind((receiver_ip, 0)).await.unwrap();
    let addr = listener.local_addr().unwrap();
    let (stop, shutdown) = oneshot::channel();
    let private = !addr.ip().is_loopback();
    let receiver_task = tokio::spawn(async move {
        if private {
            let policy = rustmon::agent_pull::PullNetworkPolicy::parse(
                &["192.168.250.10/32".into(), "192.168.250.20/32".into()],
                &[addr.port()],
            )
            .unwrap();
            receiver.run_private(listener, shutdown, policy).await
        } else {
            receiver.run(listener, shutdown).await
        }
    });
    if private {
        // A locally bound address outside the allowlist must close before TLS.
        let denied = tokio::net::TcpSocket::new_v4().unwrap();
        denied.bind("192.168.250.30:0".parse().unwrap()).unwrap();
        let mut denied = denied.connect(addr).await.unwrap();
        let mut byte = [0; 1];
        let result = tokio::time::timeout(Duration::from_secs(2), denied.read(&mut byte))
            .await
            .expect("out-of-policy peer must close before TLS");
        assert!(
            matches!(result, Ok(0))
                || result.is_err_and(|error| error.kind() == std::io::ErrorKind::ConnectionReset)
        );
    }

    let agent_dir = lab.dir.join("agent");
    DirBuilder::new().mode(0o700).create(&agent_dir).unwrap();
    let cfg = agent_dir.join("agent.toml");
    fs::write(
        &cfg,
        format!(
            "[agent]\nhostname = \"lab-node\"\n[network]\nallowed_servers = \"{receiver_ip}\"\nallow_all_private = false\n[ping]\nenabled = false\n[push]\nenabled = false\n[update]\nenabled = false\nallow_restart = false\n[tls]\nmode = \"required\"\nauto_import_legacy = false\nauto_renew = false\n[paths]\ndata_dir = \"{}\"\n",
            agent_dir.display()
        ),
    )
    .unwrap();
    register_pinned_binary(&agent_dir, &cfg, addr, "site-a", leaf_pin, &token).await;

    let registry: serde_json::Value =
        serde_json::from_slice(&fs::read(agent_dir.join("registered_connections.json")).unwrap())
            .unwrap();
    let registry_key = format!("{receiver_ip}/site-a");
    let connection = &registry["pull"][registry_key.as_str()];
    let uuid = connection["uuid"].as_str().unwrap();
    assert_eq!(
        connection["receiver_port"].as_u64(),
        Some(u64::from(addr.port()))
    );
    let (_, root) =
        x509_parser::pem::parse_x509_pem(connection["root_cert"].as_str().unwrap().as_bytes())
            .unwrap();
    assert_eq!(digest(&SHA256, &root.contents).as_ref(), ca_pin.as_slice());
    let (_, cert) =
        x509_parser::pem::parse_x509_pem(connection["certificate"].as_str().unwrap().as_bytes())
            .unwrap();
    let row = db
        .query_one(
            "SELECT agent_uuid::text,certificate_der FROM agent_registrations WHERE site='site-a' AND host='lab-node'",
            &[],
        )
        .await
        .unwrap();
    assert_eq!(row.get::<_, String>(0), uuid);
    assert_eq!(row.get::<_, Vec<u8>>(1), cert.contents);
    let count: i64 = db
        .query_one("SELECT count(*) FROM agent_enrollments", &[])
        .await
        .unwrap()
        .get(0);
    assert_eq!(count, 0);
    let agent_pin = digest(&SHA256, &cert.contents).as_ref().try_into().unwrap();
    verify_binary_pull(
        &agent_dir,
        &cfg,
        &ca,
        ca_pin,
        (uuid, agent_pin, receiver_ip),
        agent_port,
        &db,
    )
    .await;
    let renewed = tokio::time::timeout(
        Duration::from_secs(15),
        tokio::process::Command::new("/input/cmkagent")
            .args(["renew-cert", "--force", "--config"])
            .arg(&cfg)
            .current_dir(&agent_dir)
            .env_clear()
            .env("PATH", "/usr/bin:/bin")
            .env("HOME", &agent_dir)
            .env("TMPDIR", &agent_dir)
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .kill_on_drop(true)
            .status(),
    )
    .await
    .expect("pinned agent renewal deadline")
    .unwrap();
    assert!(renewed.success());
    let registry: serde_json::Value =
        serde_json::from_slice(&fs::read(agent_dir.join("registered_connections.json")).unwrap())
            .unwrap();
    let renewed = &registry["pull"][registry_key.as_str()];
    assert_eq!(renewed["uuid"], uuid);
    let (_, renewed_cert) =
        x509_parser::pem::parse_x509_pem(renewed["certificate"].as_str().unwrap().as_bytes())
            .unwrap();
    let pins = db
        .query_one(
            "SELECT r.leaf_pin AS current,e.previous_pin,e.next_pin
             FROM agent_registrations r JOIN agent_retired_leaves e USING (agent_uuid,site)
             WHERE r.site='site-a' AND r.host='lab-node'",
            &[],
        )
        .await
        .expect("renewal must rotate the registry pin and record the previous leaf");
    let new_pin = digest(&SHA256, &renewed_cert.contents);
    assert_eq!(pins.get::<_, &[u8]>(0), new_pin.as_ref());
    assert_eq!(pins.get::<_, &[u8]>(1), agent_pin.as_slice());
    assert_eq!(pins.get::<_, &[u8]>(2), new_pin.as_ref());
    assert_ne!(new_pin.as_ref(), agent_pin.as_slice());
    stop.send(()).unwrap();
    receiver_task.await.unwrap().unwrap();
    drop(db);
    db_task.await.unwrap().unwrap();
}

async fn register_pinned_binary(
    agent_dir: &std::path::Path,
    cfg: &std::path::Path,
    addr: SocketAddr,
    site: &str,
    leaf_pin: Fingerprint,
    token: &str,
) {
    use std::{process::Stdio, time::Duration};

    let fingerprint = leaf_pin
        .iter()
        .map(|byte| format!("{byte:02X}"))
        .collect::<Vec<_>>()
        .join(":");

    tokio::time::timeout(Duration::from_secs(30), async {
        let mut child = tokio::process::Command::new("/input/cmkagent")
            .args(["register", "--server", &addr.to_string(), "--site", site])
            .args(["--hostname", "lab-node", "--config"])
            .arg(cfg)
            .current_dir(agent_dir)
            .env_clear()
            .env("PATH", "/usr/bin:/bin")
            .env("HOME", agent_dir)
            .env("TMPDIR", agent_dir)
            .env(
                "CMKAGENT_TLS_OTT",
                token.strip_prefix("CMK-TOKEN ").unwrap(),
            )
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .kill_on_drop(true)
            .spawn()
            .expect("pinned binary");
        let mut output = child.stdout.take().unwrap();
        let mut input = child.stdin.take().unwrap();
        let mut seen = Vec::new();
        let mut chunk = [0_u8; 1024];
        loop {
            let n = output.read(&mut chunk).await.unwrap();
            assert!(n > 0, "binary ended before certificate confirmation");
            seen.extend_from_slice(&chunk[..n]);
            assert!(seen.len() <= 16 * 1024, "unexpected agent output");
            let text = String::from_utf8_lossy(&seen);
            if text.contains("Percayai sertifikat server ini untuk registrasi TLS?") {
                assert!(
                    text.contains(&format!("SHA-256    : {fingerprint}")),
                    "receiver pin mismatch; refuse confirmation"
                );
                break;
            }
        }
        input.write_all(b"y\n").await.unwrap();
        drop(input);
        // Do not log stdout, registry, token or agent key.
        let mut tail = Vec::new();
        output.take(16 * 1024).read_to_end(&mut tail).await.unwrap();
        assert!(
            child.wait().await.unwrap().success(),
            "agent registration failed"
        );
    })
    .await
    .expect("binary registration deadline");
}

async fn verify_binary_pull(
    agent_dir: &std::path::Path,
    cfg: &std::path::Path,
    ca: &std::path::Path,
    ca_pin: Fingerprint,
    identity: (&str, Fingerprint, &str),
    port: std::net::TcpListener,
    db: &Client,
) {
    use std::{process::Stdio, time::Duration};

    let (uuid, agent_pin, source_ip) = identity;
    let poller = ca.parent().unwrap().join("poller");
    let poller_pin = issue_local(ca, &poller, "site-a", ca_pin, LocalRole::Poller).unwrap();
    let address = port.local_addr().unwrap();
    let config = fs::read_to_string(cfg).unwrap().replace(
        "hostname = \"lab-node\"",
        &format!("hostname = \"lab-node\"\nport = {}", address.port()),
    );
    let mut config = config + "\n[sections]\nagent_status = true\n";
    for name in "uptime cpu_load cpu_util memory win_license hw_sw_inventory transport_status cpu_info fan_health battery_health ram_usage ram_health storage_usage storage_health network_info os_office_info remote_support".split_whitespace() {
        config.push_str(name);
        config.push_str(if name == "transport_status" {
            " = true\n"
        } else {
            " = false\n"
        });
    }
    fs::write(cfg, config).unwrap();
    drop(port);
    let mut agent = tokio::process::Command::new("/input/cmkagent")
        .args(["run", "--config"])
        .arg(cfg)
        .current_dir(agent_dir)
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .env("HOME", agent_dir)
        .env("TMPDIR", agent_dir)
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .kill_on_drop(true)
        .spawn()
        .unwrap();
    tokio::time::timeout(Duration::from_secs(15), async {
        loop {
            if let Ok(stream) = TcpStream::connect(address).await {
                assert_eq!(
                    stream.local_addr().unwrap().ip(),
                    source_ip.parse::<std::net::IpAddr>().unwrap()
                );
                break;
            }
            assert!(agent.try_wait().unwrap().is_none());
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
    })
    .await
    .expect("pinned agent startup deadline");

    let connect = |pin, expected_uuid, host| {
        AgentPull::new(PullConfig {
            site: "site-a",
            ca,
            ca_pin,
            poller: &poller,
            poller_pin,
            uuid: expected_uuid,
            host,
            agent_pin: pin,
        })
        .unwrap()
    };
    let policy = rustmon::agent_pull::PullNetworkPolicy::parse(
        &["127.0.0.1/32".into(), "192.168.250.0/24".into()],
        &[address.port()],
    )
    .unwrap();
    let mut wrong_pin = agent_pin;
    wrong_pin[0] ^= 1;
    assert!(connect(wrong_pin, uuid, "lab-node")
        .fetch_dynamic(address, &policy)
        .await
        .is_err());
    assert!(connect(agent_pin, uuid, "other-node")
        .fetch_dynamic(address, &policy)
        .await
        .is_err());
    let wrong_uuid = "00000000-0000-4000-8000-000000000003";
    assert!(connect(agent_pin, wrong_uuid, "lab-node")
        .fetch_dynamic(address, &policy)
        .await
        .is_err());
    if address.ip().is_loopback() {
        assert!(connect(agent_pin, uuid, "lab-node")
            .fetch(address)
            .await
            .is_ok());
    } else {
        assert_eq!(
            connect(agent_pin, uuid, "lab-node")
                .fetch(address)
                .await
                .unwrap_err()
                .kind(),
            std::io::ErrorKind::PermissionDenied
        );
        let denied = rustmon::agent_pull::PullNetworkPolicy::parse(&[], &[address.port()]).unwrap();
        assert_eq!(
            connect(agent_pin, uuid, "lab-node")
                .fetch_dynamic(address, &denied)
                .await
                .unwrap_err()
                .kind(),
            std::io::ErrorKind::PermissionDenied
        );
    }
    let payload = connect(agent_pin, uuid, "lab-node")
        .fetch_dynamic(address, &policy)
        .await
        .unwrap();
    assert!(payload.lines().any(|line| line == "Hostname: lab-node"));
    let settings = json!({
        "site": "site-a", "ca": ca, "poller": poller,
        "dynamic_ports":[address.port()],
        "dynamic_cidrs":["127.0.0.1/32","192.168.250.0/24"],
        "ca_pin": data_encoding::HEXLOWER.encode(&ca_pin),
        "poller_pin": data_encoding::HEXLOWER.encode(&poller_pin)
    });
    let (mut scheduler, admin_addr) =
        candidate_server(ca.parent().unwrap(), "", &settings, None, true).await;
    tokio::time::timeout(Duration::from_secs(20), async {
        loop {
            let stored: bool = db
                .query_one(
                    "SELECT EXISTS(SELECT 1 FROM checks
                     WHERE site='site-a' AND host='lab-node' AND service='Agent_Status'
                     AND decision='new' AND agent_output IS NOT NULL)",
                    &[],
                )
                .await
                .unwrap()
                .get(0);
            if stored {
                break;
            }
            assert!(scheduler.try_wait().unwrap().is_none());
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
    })
    .await
    .expect("scheduler did not ingest the agent local check");
    check_binary_discovery(admin_addr, db).await;
    scheduler.kill().await.unwrap();
    agent.kill().await.unwrap();
}

async fn check_binary_discovery(address: SocketAddr, db: &Client) {
    let id: i64 = db
        .query_one(
            "SELECT id FROM monitored_hosts WHERE site='site-a' AND host='lab-node'",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    let path = format!("/api/hosts/{id}");
    let poll = format!("{path}/poll");
    assert_eq!(
        admin_api(address, &poll, LAB_ADMIN, Some("{}")).await.0,
        StatusCode::NO_CONTENT
    );
    let (status, first, _) = admin_api(address, &path, LAB_ADMIN, None).await;
    assert_eq!(status, StatusCode::OK);
    let services = first["services"].as_array().unwrap();
    assert!(services.len() >= 2);
    let ignored = services
        .iter()
        .find(|service| service["name"] == "Agent_Status")
        .unwrap();
    let ignored_id = ignored["id"].as_i64().unwrap();
    let ignore = json!({
        "decision":"ignored", "seen":ignored["seen"], "misses":ignored["misses"],
        "previous":ignored["decision"]
    })
    .to_string();
    let decision = format!("{path}/services/{ignored_id}");
    assert_eq!(
        admin_api(address, &decision, LAB_ADMIN, Some(&ignore))
            .await
            .0,
        StatusCode::NO_CONTENT
    );
    assert_eq!(
        admin_api(address, &poll, LAB_ADMIN, Some("{}")).await.0,
        StatusCode::NO_CONTENT
    );
    let (status, second, _) = admin_api(address, &path, LAB_ADMIN, None).await;
    assert_eq!(status, StatusCode::OK);
    let after = second["services"].as_array().unwrap();
    assert_eq!(services.len(), after.len());
    assert!(services.iter().all(|old| {
        after
            .iter()
            .filter(|new| new["id"] == old["id"] && new["name"] == old["name"])
            .count()
            == 1
    }));
    assert!(after
        .iter()
        .any(|item| item["id"] == ignored_id && item["decision"] == "ignored"));
    let pending: Vec<_> = after
        .iter()
        .filter(|item| item["decision"] == "new")
        .collect();
    assert!(!pending.is_empty());
    let accept = json!({
        "revision": second["host"]["revision"],
        "ids": pending.iter().map(|item| &item["id"]).collect::<Vec<_>>(),
        "seen": pending.iter().map(|item| &item["seen"]).collect::<Vec<_>>()
    })
    .to_string();
    let accept_path = format!("{path}/accept-all");
    assert_eq!(
        admin_api(address, &accept_path, LAB_ADMIN, Some(&accept))
            .await
            .0,
        StatusCode::NO_CONTENT
    );
    let (status, final_state, _) = admin_api(address, &path, LAB_ADMIN, None).await;
    assert_eq!(status, StatusCode::OK);
    let final_services = final_state["services"].as_array().unwrap();
    assert_eq!(final_services.len(), services.len());
    assert!(final_services.iter().all(|item| {
        let expected = if item["id"] == ignored_id {
            "ignored"
        } else {
            "active"
        };
        item["decision"] == expected
    }));
    check_binary_folder_activation(address, db, id, ignored_id).await;
}

async fn check_binary_folder_activation(
    address: SocketAddr,
    db: &Client,
    host_id: i64,
    ignored_id: i64,
) {
    const BINDING: &str = "SELECT h.revision, r.host_revision, r.agent_uuid::text, r.leaf_pin,
        h.folder_activation_id
        FROM monitored_hosts h JOIN agent_registrations r ON r.host_id=h.id
        WHERE h.id=$1 AND r.revoked_at IS NULL";
    let before = db.query_one(BINDING, &[&host_id]).await.unwrap();
    let revision: i64 = before.get(0);
    assert_eq!(before.get::<_, i64>(1), revision);
    assert!(before.get::<_, Option<i64>>(4).is_none());

    let targets = json!([{"id":host_id,"revision":revision}]);
    let mut input = json!({
        "site":"site-a", "targets":targets, "revision":0,
        "save":{
            "site":"site-a", "targets":targets,
            "folders":[{"name":"mtls-fixture","tags":{"zone":"lab"},"attributes":{}}],
            "overrides":{"name":"","tags":{},"attributes":{}}
        }
    });
    let drafts = "/api/folder-drafts";
    let body = input.to_string();
    let (status, saved, _) = admin_api(address, drafts, LAB_ADMIN, Some(&body)).await;
    assert_eq!(status, StatusCode::OK);
    input["revision"] = saved["revision"].clone();
    input["activate"] = json!(true);
    let body = input.to_string();
    let (status, applied, _) = admin_api(address, drafts, LAB_ADMIN, Some(&body)).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(applied["changed"], 1);
    let activation_id = applied["activation"].as_i64().unwrap();

    let after = db.query_one(BINDING, &[&host_id]).await.unwrap();
    assert_eq!(after.get::<_, i64>(0), revision + 1);
    assert_eq!(after.get::<_, i64>(1), revision + 1);
    assert_eq!(after.get::<_, String>(2), before.get::<_, String>(2));
    assert_eq!(after.get::<_, Vec<u8>>(3), before.get::<_, Vec<u8>>(3));
    assert_eq!(after.get::<_, Option<i64>>(4), Some(activation_id));

    let path = format!("/api/hosts/{host_id}");
    let poll = format!("{path}/poll");
    assert_eq!(
        admin_api(address, &poll, LAB_ADMIN, Some("{}")).await.0,
        StatusCode::NO_CONTENT
    );
    let (status, host, _) = admin_api(address, &path, LAB_ADMIN, None).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(host["host"]["revision"], revision + 1);
    assert!(host["services"]
        .as_array()
        .unwrap()
        .iter()
        .any(|item| item["id"] == ignored_id && item["decision"] == "ignored"));
    println!("PASS folder activation preserves pinned binary mTLS polling and discovery state");
}

const LAB_ADMIN: &str = "synthetic_admin_0000000000000000";

async fn candidate_server(
    directory: &std::path::Path,
    target: &str,
    config: &serde_json::Value,
    receiver: Option<&serde_json::Value>,
    embedded: bool,
) -> (tokio::process::Child, SocketAddr) {
    candidate_server_at(
        "/input/server",
        directory,
        target,
        config,
        receiver,
        embedded,
    )
    .await
}

async fn candidate_server_at(
    binary: &str,
    directory: &std::path::Path,
    target: &str,
    config: &serde_json::Value,
    receiver: Option<&serde_json::Value>,
    embedded: bool,
) -> (tokio::process::Child, SocketAddr) {
    use std::{process::Stdio, time::Duration};
    use tokio::io::AsyncBufReadExt;

    let reserve = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let address = reserve.local_addr().unwrap();
    let mut command = tokio::process::Command::new(binary);
    command
        .env_clear()
        .env("BIND_ADDR", address.to_string())
        .env("ADMIN_TOKEN", LAB_ADMIN)
        .env("POLL_ROLE", if embedded { "embedded" } else { "central" })
        .env("PULL_TARGETS", target)
        .env("HWMON_AGENT_PULL_LAB", config.to_string())
        .env("AGENT_TOKEN", "synthetic_agent_0000000000000000")
        .env(
            "DATABASE_URL",
            format!("host={} user=postgres dbname=postgres", directory.display()),
        )
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .kill_on_drop(true);
    if let Some(config) = receiver {
        command.env("HWMON_AGENT_RECEIVER_LAB", config.to_string());
    }
    drop(reserve);
    let mut server = command.spawn().expect("candidate server");
    let mut stdout = tokio::io::BufReader::new(server.stdout.take().unwrap());
    tokio::time::timeout(Duration::from_secs(15), async {
        let mut line = String::new();
        loop {
            assert!(stdout.read_line(&mut line).await.unwrap() > 0);
            if line.starts_with("RustMon listening on ") {
                break;
            }
            line.clear();
        }
    })
    .await
    .expect("candidate server startup deadline");
    // Keep the stdout pipe open for the lifetime of the server.
    server.stdout = Some(stdout.into_inner());
    (server, address)
}

struct SiteProbe {
    server: tokio::process::Child,
    api: SocketAddr,
    receiver: SocketAddr,
    id: i64,
    ca: PathBuf,
    ca_pin: Fingerprint,
    receiver_pin: Fingerprint,
    poller_pin: Fingerprint,
}

async fn build_isolation_site(lab: &Lab, site: &str, agent: SocketAddr) -> SiteProbe {
    let ca = lab.dir.join(format!("{site}-ca"));
    let leaf = lab.dir.join(format!("{site}-receiver"));
    let poller = lab.dir.join(format!("{site}-poller"));
    let ca_pin = provision(&ca, site).unwrap();
    let receiver_pin =
        issue_local(&ca, &leaf, site, ca_pin, LocalRole::Receiver("127.0.0.1")).unwrap();
    let poller_pin = issue_local(&ca, &poller, site, ca_pin, LocalRole::Poller).unwrap();
    start_isolation_site(lab, site, agent, [ca_pin, receiver_pin, poller_pin], None).await
}

async fn start_isolation_site(
    lab: &Lab,
    site: &str,
    agent: SocketAddr,
    pins: [Fingerprint; 3],
    existing_id: Option<i64>,
) -> SiteProbe {
    let [ca_pin, receiver_pin, poller_pin] = pins;
    let ca = lab.dir.join(format!("{site}-ca"));
    let leaf = lab.dir.join(format!("{site}-receiver"));
    let poller = lab.dir.join(format!("{site}-poller"));
    let reserve = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let receiver = reserve.local_addr().unwrap();
    let receiver_config = json!({
        "bind":receiver.to_string(), "site":site, "ca":ca, "leaf":leaf,
        "ca_pin":data_encoding::HEXLOWER.encode(&ca_pin),
        "leaf_pin":data_encoding::HEXLOWER.encode(&receiver_pin)
    });
    let pull_config = json!({
        "site":site, "ca":ca, "poller":poller,
        "ca_pin":data_encoding::HEXLOWER.encode(&ca_pin),
        "poller_pin":data_encoding::HEXLOWER.encode(&poller_pin)
    });
    let target = format!("{site}/lab-node=cmkagent-mtls:{agent}");
    drop(reserve);
    let (server, api) = candidate_server(
        &lab.dir,
        &target,
        &pull_config,
        Some(&receiver_config),
        false,
    )
    .await;
    let id = if let Some(id) = existing_id {
        id
    } else {
        let host = json!({
            "site":site, "host":"lab-node", "mode":"pull", "status":"enabled", "alias":"Isolation lab"
        })
        .to_string();
        let (status, data, _) = admin_api(api, "/api/hosts", LAB_ADMIN, Some(&host)).await;
        assert_eq!(status, StatusCode::OK);
        data["id"].as_i64().unwrap()
    };
    tokio::time::timeout(std::time::Duration::from_secs(5), async {
        while TcpStream::connect(receiver).await.is_err() {
            tokio::time::sleep(std::time::Duration::from_millis(30)).await;
        }
    })
    .await
    .expect("site receiver startup deadline");
    SiteProbe {
        server,
        api,
        receiver,
        id,
        ca,
        ca_pin,
        receiver_pin,
        poller_pin,
    }
}

// Use the correct destination CA and UUID but deliberately present the other
// site's poller certificate. An EOF, local verification error, timeout or
// partial payload is not sufficient: the peer must send the unknown-CA alert.
async fn require_cross_site_unknown_ca(
    address: SocketAddr,
    target: &SiteProbe,
    target_uuid: &str,
    foreign_poller: &std::path::Path,
    foreign_pin: Fingerprint,
) {
    use rustls::pki_types::PrivatePkcs8KeyDer;
    use std::time::Duration;

    assert!(address.ip().is_loopback());
    let root = fs::read(target.ca.join("ca.der")).unwrap();
    assert_eq!(digest(&SHA256, &root).as_ref(), &target.ca_pin);
    let mut roots = RootCertStore::empty();
    roots.add(root.into()).unwrap();
    let cert = fs::read(foreign_poller.join("leaf.der")).unwrap();
    assert_eq!(digest(&SHA256, &cert).as_ref(), &foreign_pin);
    let key = fs::read(foreign_poller.join("leaf.pkcs8")).unwrap();
    // Match the locked classical TLS provider used by the other lab probes.
    #[allow(deprecated)]
    let provider = Arc::new(rustls::crypto::ring::default_provider());
    let config = ClientConfig::builder_with_provider(provider)
        .with_safe_default_protocol_versions()
        .unwrap()
        .with_root_certificates(roots)
        .with_client_auth_cert(vec![cert.into()], PrivatePkcs8KeyDer::from(key).into())
        .unwrap();
    let name = ServerName::try_from(target_uuid.to_owned()).unwrap();
    let rejected = tokio::time::timeout(Duration::from_secs(8), async {
        let mut socket = TcpStream::connect(address).await.unwrap();
        let mut prefix = [0; 2];
        socket.read_exact(&mut prefix).await.unwrap();
        assert_eq!(&prefix, b"16");
        let mut data = Vec::new();
        let error = match TlsConnector::from(Arc::new(config))
            .connect(name, socket)
            .await
        {
            Err(error) => error,
            Ok(stream) => stream
                .take(rustmon::agent_pull::MAX_FRAME_BYTES as u64 + 1)
                .read_to_end(&mut data)
                .await
                .expect_err("cross-site connection returned no TLS rejection"),
        };
        assert!(data.is_empty(), "cross-site connection leaked payload");
        let rustls_error = error
            .get_ref()
            .and_then(|inner| inner.downcast_ref::<rustls::Error>());
        matches!(
            rustls_error,
            Some(rustls::Error::AlertReceived(
                rustls::AlertDescription::UnknownCA
            ))
        )
    })
    .await
    .expect("cross-site TLS deadline");
    assert!(rejected, "peer must explicitly reject the foreign CA");
}

#[tokio::test]
#[ignore = "requires pinned binary and networkless disposable lab"]
async fn m_tls_site_revocation_and_restore_isolated_in_networkless_lab() {
    use std::{process::Stdio, time::Duration};

    require_binary_lab();
    let lab = Lab::new();
    let (db, db_task) = lab.connect().await;
    let reserve = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let address = reserve.local_addr().unwrap();
    let mut a = build_isolation_site(&lab, "site-a", address).await;
    let mut b = build_isolation_site(&lab, "site-b", address).await;
    assert_ne!(a.ca_pin, b.ca_pin);

    let directory = lab.dir.join("isolated-agent");
    DirBuilder::new().mode(0o700).create(&directory).unwrap();
    let cfg = directory.join("agent.toml");
    let mut settings = format!(
        "[agent]\nhostname = \"lab-node\"\nport = {}\n[network]\nallowed_servers = \"127.0.0.1\"\nallow_all_private = false\n[ping]\nenabled = false\n[push]\nenabled = false\n[update]\nenabled = false\nallow_restart = false\n[tls]\nmode = \"required\"\nauto_import_legacy = false\nauto_renew = false\n[paths]\ndata_dir = \"{}\"\n",
        address.port(),
        directory.display()
    );
    settings.push_str("\n[sections]\nagent_status = true\n");
    for name in "uptime cpu_load cpu_util memory win_license hw_sw_inventory transport_status cpu_info fan_health battery_health ram_usage ram_health storage_usage storage_health network_info os_office_info remote_support".split_whitespace() {
        settings.push_str(name);
        settings.push_str(" = false\n");
    }
    fs::write(&cfg, settings).unwrap();
    let token_a = stage(&db, "site-a", "lab-node", a.ca_pin).await;
    let token_b = stage(&db, "site-b", "lab-node", b.ca_pin).await;
    let tls_b = client_tls(fs::read(b.ca.join("ca.der")).unwrap());
    let (status, _) = request(
        b.receiver,
        tls_b,
        "/site-b/agent-receiver/register_existing_token",
        &token_a,
        body("lab-node", CSR),
    )
    .await;
    assert_eq!(status, StatusCode::UNAUTHORIZED);
    register_pinned_binary(
        &directory,
        &cfg,
        a.receiver,
        "site-a",
        a.receiver_pin,
        &token_a,
    )
    .await;
    let before_second: serde_json::Value =
        serde_json::from_slice(&fs::read(directory.join("registered_connections.json")).unwrap())
            .unwrap();
    assert!(before_second["pull"]["127.0.0.1/site-a"]["uuid"].is_string());
    drop(reserve);
    let mut agent = tokio::process::Command::new("/input/cmkagent")
        .args(["run", "--config"])
        .arg(&cfg)
        .current_dir(&directory)
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .env("HOME", &directory)
        .env("TMPDIR", &directory)
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .kill_on_drop(true)
        .spawn()
        .unwrap();
    tokio::time::timeout(Duration::from_secs(15), async {
        while TcpStream::connect(address).await.is_err() {
            assert!(agent.try_wait().unwrap().is_none());
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
    })
    .await
    .expect("dual-site agent startup deadline");

    let path_a = format!("/api/hosts/{}/poll", a.id);
    let path_b = format!("/api/hosts/{}/poll", b.id);
    // The first registration is already in service when the second is added.
    // The same running process must reload the registry without losing site A.
    assert_eq!(
        admin_api(a.api, &path_a, LAB_ADMIN, Some("{}")).await.0,
        StatusCode::NO_CONTENT
    );
    register_pinned_binary(
        &directory,
        &cfg,
        b.receiver,
        "site-b",
        b.receiver_pin,
        &token_b,
    )
    .await;
    let registry: serde_json::Value =
        serde_json::from_slice(&fs::read(directory.join("registered_connections.json")).unwrap())
            .unwrap();
    assert!(
        registry["pull"]["127.0.0.1/site-a"] == before_second["pull"]["127.0.0.1/site-a"],
        "registering another site must preserve the first registration"
    );
    let uuid_a = registry["pull"]["127.0.0.1/site-a"]["uuid"]
        .as_str()
        .unwrap();
    let uuid_b = registry["pull"]["127.0.0.1/site-b"]["uuid"]
        .as_str()
        .unwrap();
    assert_ne!(uuid_a, uuid_b);

    assert!(agent.try_wait().unwrap().is_none());
    for (site, path) in [(&a, &path_a), (&b, &path_b)] {
        assert_eq!(
            admin_api(site.api, path, LAB_ADMIN, Some("{}")).await.0,
            StatusCode::NO_CONTENT
        );
    }
    if let Some(sha) = candidate_binary_sha256() {
        require_cross_site_unknown_ca(
            address,
            &a,
            uuid_a,
            &lab.dir.join("site-b-poller"),
            b.poller_pin,
        )
        .await;
        require_cross_site_unknown_ca(
            address,
            &b,
            uuid_b,
            &lab.dir.join("site-a-poller"),
            a.poller_pin,
        )
        .await;
        for (site, path) in [(&a, &path_a), (&b, &path_b)] {
            assert_eq!(
                admin_api(site.api, path, LAB_ADMIN, Some("{}")).await.0,
                StatusCode::NO_CONTENT
            );
        }
        eprintln!(
            "direct_registration_site_isolation_verified=true authorized_before_and_after=true binary_sha256={sha}"
        );
    }
    let saved: String = db
        .query_one(
            "SELECT last_seen::text FROM monitored_hosts WHERE id=$1",
            &[&a.id],
        )
        .await
        .unwrap()
        .get(0);
    let b_pin: String = db
        .query_one(
            "SELECT encode(leaf_pin,'hex') FROM agent_registrations WHERE host_id=$1",
            &[&b.id],
        )
        .await
        .unwrap()
        .get(0);
    let wrong_site = format!("/api/hosts/{}/agent-enrollment", b.id);
    assert_eq!(
        admin_api(a.api, &wrong_site, LAB_ADMIN, None).await.0,
        StatusCode::NOT_FOUND
    );
    let revoke = format!("/api/hosts/{}/agent-enrollment/revoke", a.id);
    let pin: String = db
        .query_one(
            "SELECT encode(leaf_pin,'hex') FROM agent_registrations WHERE host_id=$1",
            &[&a.id],
        )
        .await
        .unwrap()
        .get(0);
    let input = json!({"revision":1, "leaf_pin":pin}).to_string();
    assert_eq!(
        admin_api(a.api, &revoke, LAB_ADMIN, Some(&input)).await.0,
        StatusCode::NO_CONTENT
    );
    assert_eq!(
        admin_api(a.api, &path_a, LAB_ADMIN, Some("{}")).await.0,
        StatusCode::CONFLICT
    );
    assert_eq!(
        admin_api(b.api, &path_b, LAB_ADMIN, Some("{}")).await.0,
        StatusCode::NO_CONTENT
    );
    let unchanged: String = db
        .query_one(
            "SELECT last_seen::text FROM monitored_hosts WHERE id=$1",
            &[&a.id],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(saved, unchanged);
    let isolated: bool = db
        .query_one(
            "SELECT revoked_at IS NULL AND leaf_pin=decode($2,'hex')
             FROM agent_registrations WHERE host_id=$1",
            &[&b.id, &b_pin],
        )
        .await
        .unwrap()
        .get(0);
    assert!(isolated);

    // Record history from the unchanged pinned agent before the backup.
    let activated = db
        .execute(
            "UPDATE checks SET decision='active' WHERE site='site-b' AND host='lab-node'",
            &[],
        )
        .await
        .unwrap();
    assert!(activated > 0);
    assert_eq!(
        admin_api(b.api, &path_b, LAB_ADMIN, Some("{}")).await.0,
        StatusCode::NO_CONTENT
    );
    assert_eq!(
        db.query_one("SELECT count(*) FROM samples", &[])
            .await
            .unwrap()
            .get::<_, i64>(0),
        activated as i64
    );
    let registry_file = directory.join("registered_connections.json");
    let agent_registry = fs::read(&registry_file).unwrap();
    a.server.kill().await.unwrap();
    b.server.kill().await.unwrap();
    restore_dual_site(&lab, &db, &a, &b, address, activated, [uuid_a, uuid_b]).await;
    // No re-enrollment, certificate renewal, or agent process restart.
    assert!(agent.try_wait().unwrap().is_none());
    assert_eq!(fs::read(registry_file).unwrap(), agent_registry);
    require_binary_lab();
    agent.kill().await.unwrap();
    drop(db);
    db_task.await.unwrap().unwrap();
}

async fn admin_api(
    addr: SocketAddr,
    path: &str,
    bearer: &str,
    body: Option<&str>,
) -> (StatusCode, serde_json::Value, bool) {
    let stream = TcpStream::connect(addr).await.unwrap();
    let (mut sender, connection) = http1::handshake(TokioIo::new(stream)).await.unwrap();
    let task = tokio::spawn(connection);
    let mut request = Request::builder()
        .method(if body.is_some() { "POST" } else { "GET" })
        .uri(path)
        .header("Host", addr.to_string())
        .header("Connection", "close")
        .header("Content-Type", "application/json");
    if !bearer.is_empty() {
        request = request.header("Authorization", format!("Bearer {bearer}"));
    }
    let response = sender
        .send_request(
            request
                .body(Full::new(Bytes::copy_from_slice(
                    body.unwrap_or_default().as_bytes(),
                )))
                .unwrap(),
        )
        .await
        .unwrap();
    let status = response.status();
    let no_store = response
        .headers()
        .get("cache-control")
        .is_some_and(|h| h == "no-store");
    let bytes = response.into_body().collect().await.unwrap().to_bytes();
    drop(sender);
    task.await.unwrap().unwrap();
    (
        status,
        serde_json::from_slice(&bytes).unwrap_or_default(),
        no_store,
    )
}

#[tokio::test]
#[ignore = "requires disposable PostgreSQL and loopback"]
async fn server_issues_enrollment_only_to_admin_and_audits_without_token() {
    use std::{process::Stdio, time::Duration};

    const ADMIN: &str = "synthetic_admin_0000000000000000";
    const VIEWER: &str = "synthetic_viewer_000000000000000";
    const AGENT: &str = "synthetic_agent_0000000000000000";
    let lab = Lab::new();
    let (db, db_task) = lab.connect().await;
    let ca = lab.dir.join("ca");
    let leaf = lab.dir.join("leaf");
    let ca_pin = provision(&ca, "site-a").unwrap();
    let leaf_pin = issue_local(
        &ca,
        &leaf,
        "site-a",
        ca_pin,
        LocalRole::Receiver("127.0.0.1"),
    )
    .unwrap();
    let poller = lab.dir.join("poller");
    let poller_pin = issue_local(&ca, &poller, "site-a", ca_pin, LocalRole::Poller).unwrap();
    let unopened_agent = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    unopened_agent.set_nonblocking(true).unwrap();
    let target = format!(
        "site-a/lab-node=cmkagent-mtls:{}",
        unopened_agent.local_addr().unwrap()
    );
    let pull = json!({
        "site": "site-a", "ca": ca, "poller": poller,
        "ca_pin": data_encoding::HEXLOWER.encode(&ca_pin),
        "poller_pin": data_encoding::HEXLOWER.encode(&poller_pin)
    });
    let reserve = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let addr = reserve.local_addr().unwrap();
    let config = json!({
        "bind": "127.0.0.1:0", "site": "site-a", "ca": ca, "leaf": leaf,
        "ca_pin": data_encoding::HEXLOWER.encode(&ca_pin),
        "leaf_pin": data_encoding::HEXLOWER.encode(&leaf_pin)
    });
    drop(reserve);
    let mut server = tokio::process::Command::new(env!("CARGO_BIN_EXE_server"))
        .env_clear()
        .env("POLL_ROLE", "central")
        .env("BIND_ADDR", addr.to_string())
        .env("ADMIN_TOKEN", ADMIN)
        .env("VIEWER_TOKEN", VIEWER)
        .env("OPERATOR_TOKEN", OPERATOR)
        .env("AGENT_TOKEN", AGENT)
        .env("HWMON_AGENT_RECEIVER_LAB", config.to_string())
        .env("HWMON_AGENT_PULL_LAB", pull.to_string())
        .env("PULL_TARGETS", target)
        .env(
            "DATABASE_URL",
            format!("host={} user=postgres dbname=postgres", lab.dir.display()),
        )
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .kill_on_drop(true)
        .spawn()
        .unwrap();
    let mut output = tokio::io::BufReader::new(server.stdout.take().unwrap());
    tokio::time::timeout(Duration::from_secs(15), async {
        use tokio::io::AsyncBufReadExt;
        let mut line = String::new();
        loop {
            assert!(output.read_line(&mut line).await.unwrap() > 0);
            if line.starts_with("Agent receiver lab listening on ") {
                break;
            }
            line.clear();
        }
    })
    .await
    .expect("lab server did not start receiver");
    let id: i64 = db
        .query_one(
            "INSERT INTO monitored_hosts(site,host,mode)
             VALUES ('site-a','lab-node','pull') RETURNING id",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    let path = format!("/api/hosts/{id}/agent-enrollment");
    let inputs = Some(r#"{"revision":1,"ttl_seconds":60}"#);
    const OPERATOR: &str = "synthetic_operator_000000000000";
    let (status, data, no_store) = admin_api(addr, &path, OPERATOR, None).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(data["status"], "unregistered");
    assert!(no_store);
    assert!(data.get("leaf_pin").is_none());
    assert!(data.get("receiver_pin").is_none());
    assert!(data.get("receiver").is_none());
    assert_eq!(
        admin_api(addr, &path, VIEWER, None).await.0,
        StatusCode::FORBIDDEN
    );
    assert_eq!(
        admin_api(addr, &path, "", inputs).await.0,
        StatusCode::UNAUTHORIZED
    );
    assert_eq!(
        admin_api(addr, &path, VIEWER, inputs).await.0,
        StatusCode::FORBIDDEN
    );
    let (status, issued, no_store) = admin_api(addr, &path, ADMIN, inputs).await;
    assert_eq!(status, StatusCode::OK);
    assert!(no_store);
    let token = issued["token"].as_str().unwrap();
    let (status, data, _) = admin_api(addr, &path, OPERATOR, None).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(data["status"], "pending");
    assert!(data.get("token").is_none());
    assert_eq!(
        admin_api(addr, &path, OPERATOR, inputs).await.0,
        StatusCode::FORBIDDEN
    );
    let row = db
        .query_one(
            "SELECT token_digest FROM agent_enrollments WHERE host_id=$1",
            &[&id],
        )
        .await
        .unwrap();
    assert!(row.get::<_, Vec<u8>>(0) == digest(&SHA256, token.as_bytes()).as_ref());
    let (status, audit, _) = admin_api(addr, "/api/audit", ADMIN, None).await;
    assert_eq!(status, StatusCode::OK);
    assert!(
        !audit.to_string().contains(token),
        "audit contained credential"
    );
    assert!(audit.as_array().unwrap().iter().any(|entry| {
        entry["role"] == "admin" && entry["action"] == path && entry["status"] == 200
    }));
    let poll_path = format!("/api/hosts/{id}/poll");
    assert_eq!(
        admin_api(addr, &poll_path, ADMIN, Some("{}")).await.0,
        StatusCode::CONFLICT
    );
    assert!(matches!(
        unopened_agent.accept(),
        Err(error) if error.kind() == std::io::ErrorKind::WouldBlock
    ));
    let token_digest = digest(&SHA256, token.as_bytes());
    let marker = b"synthetic-public-leaf";
    let committed: bool = db
        .query_one(
            "SELECT consume_agent_enrollment('site-a','lab-node',$1,$2::text::uuid,$3,$4)",
            &[
                &token_digest.as_ref(),
                &UUID,
                &ca_pin.as_slice(),
                &marker.as_slice(),
            ],
        )
        .await
        .unwrap()
        .get(0);
    assert!(committed);
    let revoke_path = format!("{path}/revoke");
    let leaf = data_encoding::HEXLOWER.encode(digest(&SHA256, marker).as_ref());
    let request = json!({"revision": 1, "leaf_pin": leaf}).to_string();
    assert_eq!(
        admin_api(addr, &revoke_path, VIEWER, Some(&request))
            .await
            .0,
        StatusCode::FORBIDDEN
    );
    let stale = json!({"revision": 2, "leaf_pin": leaf}).to_string();
    assert_eq!(
        admin_api(addr, &revoke_path, ADMIN, Some(&stale)).await.0,
        StatusCode::CONFLICT
    );
    assert_eq!(
        admin_api(addr, &revoke_path, ADMIN, Some(&request)).await.0,
        StatusCode::NO_CONTENT
    );
    assert_eq!(
        admin_api(addr, &revoke_path, ADMIN, Some(&request)).await.0,
        StatusCode::CONFLICT
    );
    assert_eq!(
        admin_api(addr, &poll_path, ADMIN, Some("{}")).await.0,
        StatusCode::CONFLICT
    );
    assert!(matches!(
        unopened_agent.accept(),
        Err(error) if error.kind() == std::io::ErrorKind::WouldBlock
    ));
    let actor: String = db
        .query_one(
            "SELECT revoked_by FROM agent_registrations
             WHERE host_id=$1 AND revoked_at IS NOT NULL",
            &[&id],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(actor, "token/admin");
    let (status, data, _) = admin_api(addr, &path, ADMIN, None).await;
    assert_eq!(status, StatusCode::OK);
    assert_eq!(data["status"], "revoked");
    assert_eq!(data["leaf_pin"], leaf);
    assert_eq!(data["revision"], 1);
    let recover_path = format!("{path}/recover");
    let recovery = json!({"revision": 1, "leaf_pin": leaf, "ttl_seconds": 30}).to_string();
    let (status, issued, no_store) = admin_api(addr, &recover_path, ADMIN, Some(&recovery)).await;
    assert_eq!(status, StatusCode::OK);
    assert!(no_store);
    let new_token = issued["token"].as_str().unwrap();
    assert!(new_token != token);
    let archived: bool = db
        .query_one(
            "SELECT EXISTS(SELECT 1 FROM agent_revocation_archive
             WHERE site='site-a' AND host='lab-node' AND agent_uuid=$1::text::uuid)",
            &[&UUID],
        )
        .await
        .unwrap()
        .get(0);
    assert!(archived);
    assert_eq!(
        admin_api(addr, &poll_path, ADMIN, Some("{}")).await.0,
        StatusCode::CONFLICT
    );
    server.kill().await.unwrap();
    drop(db);
    db_task.await.unwrap().unwrap();
}

fn copy_recovery_leaf(source: &std::path::Path, destination: &std::path::Path) {
    DirBuilder::new().mode(0o700).create(destination).unwrap();
    for name in ["leaf.der", "leaf.pkcs8"] {
        fs::copy(source.join(name), destination.join(name)).unwrap();
    }
}

async fn recovery_server(
    lab: &Lab,
    target: SocketAddr,
    ca_pin: Fingerprint,
    receiver_pin: Fingerprint,
    poller_pin: Fingerprint,
) -> (tokio::process::Child, SocketAddr, SocketAddr) {
    let reserve = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let receiver = reserve.local_addr().unwrap();
    let target = ["lab-node", "old-node", "pending-node"]
        .map(|host| format!("site-a/{host}=cmkagent-mtls:{target}"))
        .join(",");
    let ca = lab.dir.join("recovery-ca");
    let config = json!({
        "site":"site-a", "ca":ca, "poller":lab.dir.join("recovery-poller"),
        "ca_pin":data_encoding::HEXLOWER.encode(&ca_pin),
        "poller_pin":data_encoding::HEXLOWER.encode(&poller_pin)
    });
    let receiver_config = json!({
        "bind":receiver.to_string(), "site":"site-a", "ca":ca,
        "leaf":lab.dir.join("recovery-receiver"),
        "ca_pin":data_encoding::HEXLOWER.encode(&ca_pin),
        "leaf_pin":data_encoding::HEXLOWER.encode(&receiver_pin)
    });
    drop(reserve);
    let (server, api) = candidate_server_at(
        env!("CARGO_BIN_EXE_server"),
        &lab.dir,
        &target,
        &config,
        Some(&receiver_config),
        false,
    )
    .await;
    tokio::time::timeout(std::time::Duration::from_secs(5), async {
        while TcpStream::connect(receiver).await.is_err() {
            tokio::time::sleep(std::time::Duration::from_millis(30)).await;
        }
    })
    .await
    .expect("restored receiver startup deadline");
    (server, api, receiver)
}

// Real candidate pull code and certificate verification, with a synthetic
// protocol peer. No upstream binary, external network or persistent agent key.
async fn recovery_pull(
    listener: &TcpListener,
    tls: Arc<rustls::ServerConfig>,
    poller_pin: Fingerprint,
    api: SocketAddr,
    path: &str,
    value: u32,
) {
    use std::time::Duration;

    let peer = async {
        let (mut socket, _) = listener.accept().await.unwrap();
        socket.write_all(b"16").await.unwrap();
        let mut stream = tokio_rustls::TlsAcceptor::from(tls)
            .accept(socket)
            .await
            .unwrap();
        let client = &stream.get_ref().1.peer_certificates().unwrap()[0];
        assert_eq!(digest(&SHA256, client.as_ref()).as_ref(), &poller_pin);
        let body = format!(
            "<<<check_mk>>>\nHostname: lab-node\n<<<local:sep(0)>>>\n0 \"Recovery metric\" value={value}% synthetic\n"
        );
        let mut frame = vec![0, 0, 1];
        frame.extend(miniz_oxide::deflate::compress_to_vec_zlib(
            body.as_bytes(),
            1,
        ));
        stream.write_all(&frame).await.unwrap();
        stream.shutdown().await.unwrap();
    };
    let ((), response) = tokio::time::timeout(Duration::from_secs(12), async {
        tokio::join!(peer, admin_api(api, path, LAB_ADMIN, Some("{}")))
    })
    .await
    .expect("mutually authenticated pull deadline");
    assert_eq!(response.0, StatusCode::NO_CONTENT);
}

async fn recovery_inventory(db: &Client) -> String {
    db.query_one(
        "SELECT jsonb_build_object(
            'registrations',(SELECT jsonb_agg(to_jsonb(r) ORDER BY host_id) FROM agent_registrations r),
            'hosts',(SELECT jsonb_agg(to_jsonb(h) ORDER BY id) FROM monitored_hosts h),
            'checks',(SELECT jsonb_agg(to_jsonb(c) ORDER BY id) FROM checks c),
            'samples',(SELECT jsonb_agg(to_jsonb(s) ORDER BY check_id,ts) FROM samples s)
         )::text",
        &[],
    )
    .await
    .unwrap()
    .get(0)
}

#[tokio::test]
#[ignore = "requires openssl, pg_dump, pg_restore and two disposable PostgreSQL clusters"]
async fn m_tls_registry_and_pki_restore_preserves_pull_and_revocation() {
    use rustls::{
        pki_types::{CertificateDer, PrivatePkcs8KeyDer},
        server::WebPkiClientVerifier,
        ServerConfig,
    };
    use std::{process::Stdio, time::Duration};

    const ACTIVE_UUID: &str = "12345678-1234-4234-8234-123456789abd";
    const PENDING_UUID: &str = "12345678-1234-4234-8234-123456789abe";
    let source = Lab::new();
    let (db, db_task) = source.connect().await;
    let ca = source.dir.join("recovery-ca");
    let leaf = source.dir.join("recovery-receiver");
    let poller = source.dir.join("recovery-poller");
    let ca_pin = provision(&ca, "site-a").unwrap();
    let receiver_pin = issue_local(
        &ca,
        &leaf,
        "site-a",
        ca_pin,
        LocalRole::Receiver("127.0.0.1"),
    )
    .unwrap();
    let poller_pin = issue_local(&ca, &poller, "site-a", ca_pin, LocalRole::Poller).unwrap();

    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let target = listener.local_addr().unwrap();
    let (mut server, api, receiver) =
        recovery_server(&source, target, ca_pin, receiver_pin, poller_pin).await;
    let mut ids = Vec::new();
    for host in ["lab-node", "old-node", "pending-node"] {
        let input = json!({
            "site":"site-a","host":host,"mode":"pull","status":"enabled","alias":"Recovery lab"
        })
        .to_string();
        let (status, data, _) = admin_api(api, "/api/hosts", LAB_ADMIN, Some(&input)).await;
        assert_eq!(status, StatusCode::OK);
        ids.push(data["id"].as_i64().unwrap());
    }

    // Generate the peer's key inside the private disposable directory; the
    // RSA-4096 CSR uses the same production issuance policy as the real agent.
    let key = source.dir.join("synthetic-agent.pem");
    let csr = source.dir.join("synthetic-agent.csr");
    let der = source.dir.join("synthetic-agent.pkcs8");
    let pending_csr = source.dir.join("pending-agent.csr");
    assert!(Command::new("openssl")
        .args(["req", "-new", "-newkey", "rsa:4096", "-nodes", "-sha256", "-subj"])
        .arg(format!("/CN={ACTIVE_UUID}"))
        .arg("-keyout")
        .arg(&key)
        .arg("-out")
        .arg(&csr)
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .unwrap()
        .success());
    assert!(Command::new("openssl")
        .args(["pkcs8", "-topk8", "-nocrypt", "-outform", "DER", "-in"])
        .arg(&key)
        .arg("-out")
        .arg(&der)
        .status()
        .unwrap()
        .success());

    assert!(Command::new("openssl")
        .args(["req", "-new", "-sha256", "-subj"])
        .arg(format!("/CN={PENDING_UUID}"))
        .arg("-key")
        .arg(&key)
        .arg("-out")
        .arg(&pending_csr)
        .status()
        .unwrap()
        .success());
    let pending_body = serde_json::to_vec(&json!({
        "uuid":PENDING_UUID, "host_name":"pending-node",
        "csr":fs::read_to_string(pending_csr).unwrap()
    }))
    .unwrap();

    let active_token = stage(&db, "site-a", "lab-node", ca_pin).await;
    let active_body = serde_json::to_vec(&json!({
        "uuid":ACTIVE_UUID, "host_name":"lab-node", "csr":fs::read_to_string(csr).unwrap()
    }))
    .unwrap();
    let root = fs::read(ca.join("ca.der")).unwrap();
    let tls = client_tls(root.clone());
    assert_eq!(
        request(
            receiver,
            tls.clone(),
            REGISTER_PATH,
            &active_token,
            active_body.clone()
        )
        .await
        .0,
        StatusCode::OK
    );
    let old_token = stage(&db, "site-a", "old-node", ca_pin).await;
    assert_eq!(
        request(
            receiver,
            tls.clone(),
            REGISTER_PATH,
            &old_token,
            body("old-node", CSR)
        )
        .await
        .0,
        StatusCode::OK
    );
    let pending_token = stage(&db, "site-a", "pending-node", ca_pin).await;
    let registered: Vec<u8> = db
        .query_one(
            "SELECT certificate_der FROM agent_registrations WHERE host_id=$1",
            &[&ids[0]],
        )
        .await
        .unwrap()
        .get(0);
    let mut roots = RootCertStore::empty();
    roots.add(root.into()).unwrap();
    #[allow(deprecated)]
    let provider = Arc::new(rustls::crypto::ring::default_provider());
    let verifier = WebPkiClientVerifier::builder_with_provider(Arc::new(roots), provider.clone())
        .build()
        .unwrap();
    let peer_tls = Arc::new(
        ServerConfig::builder_with_provider(provider)
            .with_safe_default_protocol_versions()
            .unwrap()
            .with_client_cert_verifier(verifier)
            .with_single_cert(
                vec![CertificateDer::from(registered)],
                PrivatePkcs8KeyDer::from(fs::read(der).unwrap()).into(),
            )
            .unwrap(),
    );
    let old_pin: String = db
        .query_one(
            "SELECT encode(leaf_pin,'hex') FROM agent_registrations WHERE host_id=$1",
            &[&ids[1]],
        )
        .await
        .unwrap()
        .get(0);
    let revoke_old = format!("/api/hosts/{}/agent-enrollment/revoke", ids[1]);
    let revoke = json!({"revision":1,"leaf_pin":old_pin}).to_string();
    assert_eq!(
        admin_api(api, &revoke_old, LAB_ADMIN, Some(&revoke))
            .await
            .0,
        StatusCode::NO_CONTENT
    );

    let poll = format!("/api/hosts/{}/poll", ids[0]);
    recovery_pull(&listener, peer_tls.clone(), poller_pin, api, &poll, 17).await;
    // Activate the discovered check in this fixture before recording history.
    assert_eq!(
        db.execute(
            "UPDATE checks SET decision='active' WHERE host='lab-node'",
            &[]
        )
        .await
        .unwrap(),
        1
    );
    recovery_pull(&listener, peer_tls.clone(), poller_pin, api, &poll, 17).await;
    server.kill().await.unwrap();
    let source_inventory = recovery_inventory(&db).await;
    let enrollment_query = "SELECT to_jsonb(e)::text FROM agent_enrollments e";
    let pending_digest: String = db.query_one(enrollment_query, &[]).await.unwrap().get(0);
    let source_count: i64 = db
        .query_one("SELECT count(*) FROM samples WHERE value=17", &[])
        .await
        .unwrap()
        .get(0);
    assert_eq!(source_count, 1);

    let backup_ca = source.dir.join("backup-ca");
    let backup_leaf = source.dir.join("backup-receiver");
    let backup_poller = source.dir.join("backup-poller");
    rustmon::agent_pki::restore(&ca, &backup_ca, "site-a", ca_pin).unwrap();
    copy_recovery_leaf(&leaf, &backup_leaf);
    copy_recovery_leaf(&poller, &backup_poller);
    let dump = source.dir.join("recovery.dump");
    assert!(Command::new("pg_dump")
        .args(["-Fc", "-U", "postgres", "-h"])
        .arg(&source.dir)
        .args(["-p", "5432", "-f"])
        .arg(&dump)
        .arg("postgres")
        .status()
        .unwrap()
        .success());

    let copy = Lab::new();
    let copy_ca = copy.dir.join("recovery-ca");
    let mut wrong_pin = ca_pin;
    wrong_pin[0] ^= 1;
    assert!(rustmon::agent_pki::restore(&backup_ca, &copy_ca, "site-a", wrong_pin).is_err());
    assert!(!copy_ca.exists());
    rustmon::agent_pki::restore(&backup_ca, &copy_ca, "site-a", ca_pin).unwrap();
    copy_recovery_leaf(&backup_leaf, &copy.dir.join("recovery-receiver"));
    copy_recovery_leaf(&backup_poller, &copy.dir.join("recovery-poller"));
    assert!(Command::new("pg_restore")
        .args([
            "--single-transaction",
            "--exit-on-error",
            "-U",
            "postgres",
            "-h"
        ])
        .arg(&copy.dir)
        .args(["-p", "5432", "-d", "postgres"])
        .arg(&dump)
        .status()
        .unwrap()
        .success());
    let (restored, restored_task) = copy.connect().await;
    assert_eq!(recovery_inventory(&restored).await, source_inventory);
    assert_eq!(
        restored
            .query_one(enrollment_query, &[])
            .await
            .unwrap()
            .get::<_, String>(0),
        pending_digest
    );
    assert_eq!(
        restored
            .execute("DELETE FROM agent_enrollments", &[])
            .await
            .unwrap(),
        1
    );

    let (mut copy_server, copy_api, copy_receiver) =
        recovery_server(&copy, target, ca_pin, receiver_pin, poller_pin).await;
    for (id, expected) in [
        (ids[0], "registered"),
        (ids[1], "revoked"),
        (ids[2], "unregistered"),
    ] {
        let path = format!("/api/hosts/{id}/agent-enrollment");
        let (status, data, _) = admin_api(copy_api, &path, LAB_ADMIN, None).await;
        assert_eq!(status, StatusCode::OK);
        assert_eq!(data["status"], expected);
    }
    // A previously consumed enrollment and a pending source token may not
    // authorize enrollment on the restored listener.
    for (token, payload) in [(&active_token, active_body), (&pending_token, pending_body)] {
        assert_eq!(
            request(copy_receiver, tls.clone(), REGISTER_PATH, token, payload)
                .await
                .0,
            StatusCode::UNAUTHORIZED
        );
    }

    let old_poll = format!("/api/hosts/{}/poll", ids[1]);
    assert_eq!(
        admin_api(copy_api, &old_poll, LAB_ADMIN, Some("{}"))
            .await
            .0,
        StatusCode::CONFLICT
    );
    assert!(
        tokio::time::timeout(Duration::from_millis(200), listener.accept())
            .await
            .is_err()
    );
    recovery_pull(&listener, peer_tls, poller_pin, copy_api, &poll, 47).await;
    let values: Vec<f64> = restored
        .query("SELECT value FROM samples ORDER BY value", &[])
        .await
        .unwrap()
        .iter()
        .map(|row| row.get(0))
        .collect();
    assert_eq!(values, vec![17.0, 47.0]);

    let active_pin: String = restored
        .query_one(
            "SELECT encode(leaf_pin,'hex') FROM agent_registrations WHERE host_id=$1",
            &[&ids[0]],
        )
        .await
        .unwrap()
        .get(0);
    let revoke_path = format!("/api/hosts/{}/agent-enrollment/revoke", ids[0]);
    let revoke_body = json!({"revision":1,"leaf_pin":active_pin}).to_string();
    assert_eq!(
        admin_api(copy_api, &revoke_path, LAB_ADMIN, Some(&revoke_body))
            .await
            .0,
        StatusCode::NO_CONTENT
    );
    let after = recovery_inventory(&restored).await;
    assert_eq!(
        admin_api(copy_api, &poll, LAB_ADMIN, Some("{}")).await.0,
        StatusCode::CONFLICT
    );
    assert!(
        tokio::time::timeout(Duration::from_millis(200), listener.accept())
            .await
            .is_err()
    );
    assert_eq!(recovery_inventory(&restored).await, after);
    assert_eq!(recovery_inventory(&db).await, source_inventory);
    assert_eq!(
        db.query_one(enrollment_query, &[])
            .await
            .unwrap()
            .get::<_, String>(0),
        pending_digest
    );
    copy_server.kill().await.unwrap();
    drop(restored);
    restored_task.await.unwrap().unwrap();
    drop(db);
    db_task.await.unwrap().unwrap();
    println!("PASS restored CA, receiver, poller and registry authorize mTLS pull; revoked / pending source credentials rejected; source unchanged");
}

// Copy only disposable PKI material using the real pinned CA restore verifier.
// The caller creates the destination directory first.
fn backup_dual_site_pki(
    source: &std::path::Path,
    destination: &std::path::Path,
    site: &str,
    pin: Fingerprint,
) {
    let name = format!("{site}-ca");
    rustmon::agent_pki::restore(&source.join(&name), &destination.join(&name), site, pin).unwrap();
    for role in ["receiver", "poller"] {
        let name = format!("{site}-{role}");
        copy_recovery_leaf(&source.join(&name), &destination.join(&name));
    }
}

async fn restore_dual_site(
    lab: &Lab,
    source: &Client,
    a: &SiteProbe,
    b: &SiteProbe,
    address: SocketAddr,
    activated: u64,
    uuids: [&str; 2],
) {
    // The original agent continues running; only the two source pollers are
    // stopped before the backup. All database traffic uses private Unix sockets.
    let source_inventory = recovery_inventory(source).await;
    let source_history_sql =
        "SELECT jsonb_agg(to_jsonb(s) ORDER BY check_id,ts)::text FROM samples s";
    let source_history: String = source
        .query_one(source_history_sql, &[])
        .await
        .unwrap()
        .get(0);
    let a_seen: String = source
        .query_one(
            "SELECT last_seen::text FROM monitored_hosts WHERE id=$1",
            &[&a.id],
        )
        .await
        .unwrap()
        .get(0);
    let registry_sql =
        "SELECT jsonb_agg(to_jsonb(r) ORDER BY host_id)::text FROM agent_registrations r";
    let source_registry: String = source.query_one(registry_sql, &[]).await.unwrap().get(0);
    let boundary: String = source
        .query_one("SELECT max(ts)::text FROM samples", &[])
        .await
        .unwrap()
        .get(0);
    let backup = lab.dir.join("dual-site-backup");
    DirBuilder::new().mode(0o700).create(&backup).unwrap();
    let dump = backup.join("database.dump");
    for (site, probe) in [("site-a", a), ("site-b", b)] {
        backup_dual_site_pki(&lab.dir, &backup, site, probe.ca_pin);
    }
    assert!(Command::new("pg_dump")
        .args(["-Fc", "-U", "postgres", "-h"])
        .arg(&lab.dir)
        .args(["-p", "5432", "-f"])
        .arg(&dump)
        .arg("postgres")
        .status()
        .unwrap()
        .success());

    let copy = Lab::new();
    for (site, probe) in [("site-a", a), ("site-b", b)] {
        backup_dual_site_pki(&backup, &copy.dir, site, probe.ca_pin);
    }
    assert!(Command::new("pg_restore")
        .args([
            "--single-transaction",
            "--exit-on-error",
            "-U",
            "postgres",
            "-h"
        ])
        .arg(&copy.dir)
        .args(["-p", "5432", "-d", "postgres"])
        .arg(&dump)
        .status()
        .unwrap()
        .success());
    let (restored, restored_task) = copy.connect().await;
    assert_eq!(recovery_inventory(&restored).await, source_inventory);
    assert_eq!(
        restored
            .execute("DELETE FROM agent_enrollments", &[])
            .await
            .unwrap(),
        0
    );
    let mut copy_a = start_isolation_site(
        &copy,
        "site-a",
        address,
        [a.ca_pin, a.receiver_pin, a.poller_pin],
        Some(a.id),
    )
    .await;
    let mut copy_b = start_isolation_site(
        &copy,
        "site-b",
        address,
        [b.ca_pin, b.receiver_pin, b.poller_pin],
        Some(b.id),
    )
    .await;

    for (probe, status, uuid) in [
        (&copy_a, "revoked", uuids[0]),
        (&copy_b, "registered", uuids[1]),
    ] {
        let path = format!("/api/hosts/{}/agent-enrollment", probe.id);
        let (code, data, _) = admin_api(probe.api, &path, LAB_ADMIN, None).await;
        assert_eq!(code, StatusCode::OK);
        assert_eq!(data["status"], status);
        assert_eq!(data["uuid"], uuid);
    }

    let poll_a = format!("/api/hosts/{}/poll", copy_a.id);
    let poll_b = format!("/api/hosts/{}/poll", copy_b.id);
    let before = recovery_inventory(&restored).await;
    assert_eq!(
        admin_api(copy_a.api, &poll_a, LAB_ADMIN, Some("{}"))
            .await
            .0,
        StatusCode::CONFLICT
    );
    assert_eq!(recovery_inventory(&restored).await, before);
    assert_eq!(
        admin_api(copy_b.api, &poll_b, LAB_ADMIN, Some("{}"))
            .await
            .0,
        StatusCode::NO_CONTENT
    );
    // Each accepted check contributes one new sample. The restored old
    // history must remain byte-identical, not only retain the same count.
    let old_history: String = restored
        .query_one(
            "SELECT jsonb_agg(to_jsonb(s) ORDER BY check_id,ts)::text
             FROM samples s WHERE ts<=$1::text::timestamptz",
            &[&boundary],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(old_history, source_history);
    assert_eq!(
        restored
            .query_one("SELECT count(*) FROM samples", &[])
            .await
            .unwrap()
            .get::<_, i64>(0),
        2 * activated as i64
    );
    let unchanged_a: String = restored
        .query_one(
            "SELECT last_seen::text FROM monitored_hosts WHERE id=$1",
            &[&copy_a.id],
        )
        .await
        .unwrap()
        .get(0);
    assert_eq!(unchanged_a, a_seen);
    assert_eq!(
        restored
            .query_one(registry_sql, &[])
            .await
            .unwrap()
            .get::<_, String>(0),
        source_registry
    );
    let b_pin: String = restored
        .query_one(
            "SELECT encode(leaf_pin,'hex') FROM agent_registrations WHERE host_id=$1",
            &[&copy_b.id],
        )
        .await
        .unwrap()
        .get(0);

    let revoke_b = format!("/api/hosts/{}/agent-enrollment/revoke", copy_b.id);
    let request = json!({"revision":1,"leaf_pin":b_pin}).to_string();
    assert_eq!(
        admin_api(copy_b.api, &revoke_b, LAB_ADMIN, Some(&request))
            .await
            .0,
        StatusCode::NO_CONTENT
    );
    let after = recovery_inventory(&restored).await;
    for (probe, path) in [(&copy_a, &poll_a), (&copy_b, &poll_b)] {
        assert_eq!(
            admin_api(probe.api, path, LAB_ADMIN, Some("{}")).await.0,
            StatusCode::CONFLICT
        );
    }
    assert_eq!(recovery_inventory(&restored).await, after);
    assert_eq!(recovery_inventory(source).await, source_inventory);
    copy_a.server.kill().await.unwrap();
    copy_b.server.kill().await.unwrap();
    drop(restored);
    restored_task.await.unwrap().unwrap();
    println!(
        "PASS pinned cmkagent dual-site database/PKI restore: {activated} prior and {activated} new samples; source and revocation unchanged"
    );
}

#[path = "agent_registration/fleet.rs"]
mod fleet;
