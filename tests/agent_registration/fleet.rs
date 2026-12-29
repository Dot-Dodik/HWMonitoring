use super::*;
use rustls::{
    pki_types::{CertificateDer, PrivatePkcs8KeyDer},
    server::WebPkiClientVerifier,
    ServerConfig,
};
use std::{
    collections::{HashMap, HashSet},
    process::Stdio,
    time::{Duration, Instant},
};
use tokio::task::JoinSet;

const HOSTS: usize = 100;
const CONCURRENT: usize = 16;
const SITE: &str = "fleet-lab";

fn hostname(i: usize) -> String {
    format!("mtls-{i:03}")
}

fn uuid(i: usize) -> String {
    format!("12345678-1234-4234-8234-{i:012x}")
}

fn generate_identity(dir: PathBuf, i: usize) -> (String, Vec<u8>) {
    let key = dir.join(format!("fleet-{i}.pem"));
    let csr = dir.join(format!("fleet-{i}.csr"));
    let der = dir.join(format!("fleet-{i}.pkcs8"));
    assert!(Command::new("openssl")
        .args(["req", "-new", "-newkey", "rsa:4096", "-nodes", "-sha256", "-subj"])
        .arg(format!("/CN={}", uuid(i)))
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
    let result = (fs::read_to_string(&csr).unwrap(), fs::read(&der).unwrap());
    fs::remove_file(key).unwrap();
    fs::remove_file(der).unwrap();
    fs::remove_file(csr).unwrap();
    result
}

#[derive(Clone)]
struct Peer {
    listener: Arc<TcpListener>,
    tls: Arc<ServerConfig>,
    host: String,
    id: i64,
    leaf_pin: String,
}

#[derive(Clone, Copy)]
enum Fault {
    None,
    Eof,
    WrongCertificate,
    WrongHostname,
}

async fn serve_peer(
    peer: &Peer,
    tls: Arc<ServerConfig>,
    poller_pin: Fingerprint,
    value: u32,
    fault: Fault,
) {
    let (mut socket, _) = peer.listener.accept().await.unwrap();
    if matches!(fault, Fault::Eof) {
        drop(socket);
        return;
    }
    socket.write_all(b"16").await.unwrap();
    let connection = tokio_rustls::TlsAcceptor::from(tls).accept(socket).await;
    if matches!(fault, Fault::WrongCertificate) {
        assert!(connection.is_err(), "swapped certificate accepted");
        return;
    }
    let mut stream = connection.unwrap();
    let client = &stream.get_ref().1.peer_certificates().unwrap()[0];
    assert_eq!(digest(&SHA256, client.as_ref()).as_ref(), &poller_pin);
    let host = if matches!(fault, Fault::WrongHostname) {
        "wrong-fleet-host"
    } else {
        peer.host.as_str()
    };
    let body = format!(
        "<<<check_mk>>>\nHostname: {host}\n<<<local:sep(0)>>>\n0 \"Fleet metric\" value={value}% synthetic\n"
    );
    let mut frame = vec![0, 0, 1];
    frame.extend(miniz_oxide::deflate::compress_to_vec_zlib(
        body.as_bytes(),
        1,
    ));
    stream.write_all(&frame).await.unwrap();
    stream.shutdown().await.unwrap();
}

async fn poll_peer(
    peer: Peer,
    tls: Arc<ServerConfig>,
    poller_pin: Fingerprint,
    api: SocketAddr,
    value: u32,
    fault: Fault,
) {
    let network = serve_peer(&peer, tls, poller_pin, value, fault);
    let path = format!("/api/hosts/{}/poll", peer.id);
    let ((), response) = tokio::time::timeout(Duration::from_secs(15), async {
        tokio::join!(network, admin_api(api, &path, LAB_ADMIN, Some("{}")))
    })
    .await
    .expect("fleet mTLS poll deadline");
    let expected = if matches!(fault, Fault::None) {
        StatusCode::NO_CONTENT
    } else {
        StatusCode::BAD_GATEWAY
    };
    assert_eq!(response.0, expected, "unexpected result for {}", peer.host);
}

async fn wave(
    peers: &[Peer],
    indices: &[usize],
    api: SocketAddr,
    poller_pin: Fingerprint,
    base_value: u32,
    inject: bool,
) -> f64 {
    let started = Instant::now();
    for batch in indices.chunks(CONCURRENT) {
        let mut tasks = JoinSet::new();
        for &i in batch {
            let peer = peers[i].clone();
            let fault = if inject {
                match i {
                    0..=3 => Fault::Eof,
                    4..=6 => Fault::WrongCertificate,
                    7..=9 => Fault::WrongHostname,
                    _ => Fault::None,
                }
            } else {
                Fault::None
            };
            let tls = if matches!(fault, Fault::WrongCertificate) {
                peers[(i + 1) % HOSTS].tls.clone()
            } else {
                peer.tls.clone()
            };
            let value = base_value + (i % 50) as u32;
            tasks.spawn(poll_peer(peer, tls, poller_pin, api, value, fault));
        }
        while let Some(result) = tasks.join_next().await {
            result.unwrap();
        }
    }
    started.elapsed().as_secs_f64()
}

async fn audit(db: &Client, expected: &HashMap<String, Vec<f64>>) {
    let rows = db
        .query(
            "SELECT c.host,c.service,s.value,s.state,s.unit
             FROM samples s JOIN checks c ON c.id=s.check_id ORDER BY c.host,s.value",
            &[],
        )
        .await
        .unwrap();
    let mut actual: HashMap<String, Vec<f64>> = HashMap::new();
    for row in rows {
        let host: String = row.get(0);
        assert_eq!(row.get::<_, String>(1), "Fleet metric");
        assert_eq!(row.get::<_, Option<String>>(3).as_deref(), Some("OK"));
        assert_eq!(row.get::<_, String>(4), "%");
        actual.entry(host).or_default().push(row.get(2));
    }
    assert_eq!(&actual, expected);
    let unique: bool = db
        .query_one(
            "SELECT count(*)=count(DISTINCT (check_id,ts)) FROM samples",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    assert!(unique, "duplicate history timestamp");
    let rows = db
        .query(
            "SELECT host,value,state,unit FROM checks WHERE site='fleet-lab'",
            &[],
        )
        .await
        .unwrap();
    assert_eq!(rows.len(), HOSTS);
    for row in rows {
        let host: String = row.get(0);
        if let Some(values) = expected.get(&host) {
            assert_eq!(row.get::<_, f64>(1), *values.last().unwrap());
            assert_eq!(row.get::<_, String>(2), "OK");
            assert_eq!(row.get::<_, String>(3), "%");
        }
    }
}

async fn failed_host_snapshot(db: &Client) -> String {
    db.query_one(
        "SELECT jsonb_agg(jsonb_build_object('host',to_jsonb(h),'check',to_jsonb(c))
         ORDER BY h.host)::text FROM monitored_hosts h JOIN checks c USING(site,host)
         WHERE h.site='fleet-lab' AND h.host BETWEEN 'mtls-000' AND 'mtls-009'",
        &[],
    )
    .await
    .unwrap()
    .get(0)
}

const WORKER: &str = "fleet-mtls-worker";

async fn worker_counts(db: &Client, succeeded: i64, failed: i64) {
    tokio::time::timeout(Duration::from_secs(20), async {
        loop {
            if let Some(row) = db
                .query_opt(
                    "SELECT succeeded,failed FROM poll_workers WHERE name=$1",
                    &[&WORKER],
                )
                .await
                .unwrap()
            {
                let actual = (row.get::<_, i64>(0), row.get::<_, i64>(1));
                assert!(actual.0 <= succeeded && actual.1 <= failed, "{actual:?}");
                if actual == (succeeded, failed) {
                    return;
                }
            }
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
    })
    .await
    .expect("worker counters deadline");
}

async fn scheduled_peers(
    peers: &[Peer],
    indices: std::ops::Range<usize>,
    poller_pin: Fingerprint,
    inject: bool,
) {
    let mut tasks = JoinSet::new();
    for i in indices {
        let peer = peers[i].clone();
        let fault = if inject {
            match i {
                5..=8 => Fault::Eof,
                9..=11 => Fault::WrongCertificate,
                12..=14 => Fault::WrongHostname,
                _ => Fault::None,
            }
        } else {
            Fault::None
        };
        let tls = if matches!(fault, Fault::WrongCertificate) {
            peers[i + 1].tls.clone()
        } else {
            peer.tls.clone()
        };
        tasks.spawn(async move {
            serve_peer(&peer, tls, poller_pin, 50 + (i % 50) as u32, fault).await;
        });
    }
    tokio::time::timeout(Duration::from_secs(85), async {
        while let Some(result) = tasks.join_next().await {
            result.unwrap();
        }
    })
    .await
    .expect("scheduled peers deadline");
}

async fn scheduled_recovery(
    db: &Client,
    peers: &[Peer],
    copy: &Lab,
    config: &serde_json::Value,
    poller_pin: Fingerprint,
    binary_sha: &[u8],
    expected: &mut HashMap<String, Vec<f64>>,
) {
    assert_eq!(
        db.execute(
            "UPDATE monitored_hosts SET next_poll=now() WHERE site='fleet-lab'",
            &[],
        )
        .await
        .unwrap(),
        HOSTS as u64
    );
    let targets = peers
        .iter()
        .map(|peer| {
            format!(
                "{SITE}/{}=cmkagent-mtls:{}",
                peer.host,
                peer.listener.local_addr().unwrap()
            )
        })
        .collect::<Vec<_>>()
        .join(",");
    let rejected_query =
        "SELECT jsonb_agg(jsonb_build_object('last_seen',h.last_seen,'check',to_jsonb(c))
         ORDER BY h.host)::text FROM monitored_hosts h JOIN checks c USING(site,host)
         WHERE h.site='fleet-lab' AND h.host BETWEEN 'mtls-000' AND 'mtls-014'";
    let rejected_before: String = db.query_one(rejected_query, &[]).await.unwrap().get(0);
    let started = Instant::now();
    let mut worker = tokio::process::Command::new(env!("CARGO_BIN_EXE_server"))
        .env_clear()
        .env("POLL_ROLE", "worker")
        .env("WORKER_ID", WORKER)
        .env("HWMON_AGENT_PULL_LAB", config.to_string())
        .env("PULL_TARGETS", targets)
        .env(
            "DATABASE_URL",
            format!("host={} user=postgres dbname=postgres", copy.dir.display()),
        )
        .stdout(Stdio::null())
        .stderr(Stdio::inherit())
        .kill_on_drop(true)
        .spawn()
        .unwrap();
    let exe = format!("/proc/{}/exe", worker.id().unwrap());
    scheduled_peers(peers, 5..HOSTS, poller_pin, true).await;
    worker_counts(db, 85, 15).await;
    let first_seconds = started.elapsed().as_secs_f64();
    let worker_sha = digest(&SHA256, &fs::read(&exe).unwrap());
    assert_eq!(binary_sha, worker_sha.as_ref());
    for i in 15..HOSTS {
        expected
            .get_mut(&hostname(i))
            .unwrap()
            .push(f64::from(50 + (i % 50) as u32));
    }
    audit(db, expected).await;
    let rejected_after: String = db.query_one(rejected_query, &[]).await.unwrap().get(0);
    assert!(rejected_after == rejected_before, "rejected state changed");
    // Revocation must prevent network access even when the scheduler claims
    // the host. Its five failed claims are accounted for in the worker counters.
    for peer in peers.iter().take(5) {
        assert!(
            tokio::time::timeout(Duration::from_millis(200), peer.listener.accept())
                .await
                .is_err()
        );
    }

    let leases = db
        .query(
            "SELECT host,next_poll::text FROM monitored_hosts
             WHERE site='fleet-lab' AND host BETWEEN 'mtls-005' AND 'mtls-014'
             ORDER BY host",
            &[],
        )
        .await
        .unwrap();
    assert_eq!(leases.len(), 10);
    let remaining: f64 = db
        .query_one(
            "SELECT extract(epoch FROM min(next_poll)-clock_timestamp())::float8
             FROM monitored_hosts
             WHERE site='fleet-lab' AND host BETWEEN 'mtls-005' AND 'mtls-014'",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    assert!(remaining > 10.0, "not enough time left on original lease");
    // Exclude completed and revoked hosts from the next regular cycle in this
    // fixture only. Do not change the ten failed hosts' original claim times.
    assert_eq!(
        db.execute(
            "UPDATE monitored_hosts SET next_poll=next_poll+interval '1 day'
             WHERE site='fleet-lab' AND host NOT BETWEEN 'mtls-005' AND 'mtls-014'",
            &[],
        )
        .await
        .unwrap(),
        90
    );
    scheduled_peers(peers, 5..15, poller_pin, false).await;
    worker_counts(db, 95, 15).await;
    for row in leases {
        let host: String = row.get(0);
        let deadline: String = row.get(1);
        let count: i64 = db
            .query_one(
                "SELECT count(*) FROM samples s JOIN checks c ON c.id=s.check_id
                 WHERE c.site='fleet-lab' AND c.host=$1 AND s.ts >= $2::text::timestamptz",
                &[&host, &deadline],
            )
            .await
            .unwrap()
            .get(0);
        assert_eq!(count, 1, "retry before lease or missing report: {host}");
    }
    for i in 5..15 {
        expected
            .get_mut(&hostname(i))
            .unwrap()
            .push(f64::from(50 + (i % 50) as u32));
    }
    audit(db, expected).await;
    let worker_sha = digest(&SHA256, &fs::read(exe).unwrap());
    assert_eq!(binary_sha, worker_sha.as_ref());
    worker.kill().await.unwrap();
    println!(
        "{}",
        json!({
            "profile":"native-mtls-scheduled-100-after-restore",
            "hosts":HOSTS,"first_claims":100,"first_success":85,"first_failures":15,
            "transport_eof_rejected":4,"wrong_certificate_rejected":3,
            "wrong_hostname_rejected":3,"revoked_rejected_without_tcp":5,
            "retry_success":10,"total_success":95,"total_failures":15,
            "original_lease_seconds":60,"retry_after_original_lease":true,
            "first_wave_seconds":first_seconds,"recovery_seconds":started.elapsed().as_secs_f64(),
            "prior_samples":295,"final_samples":390,"exact_history_oracle":true,
            "worker_binary_sha256":data_encoding::HEXLOWER.encode(binary_sha),
            "synthetic_tls_peers":true,"endurance_24h":false
        })
    );
}

#[tokio::test]
#[ignore = "requires openssl and disposable private PostgreSQL; 100 real RSA lab identities"]
async fn m_tls_fleet_100_distinct_identities_and_faults() {
    let lab = Lab::new();
    let (db, db_task) = lab.connect().await;
    let ca = lab.dir.join("fleet-ca");
    let leaf = lab.dir.join("fleet-receiver");
    let poller = lab.dir.join("fleet-poller");
    let ca_pin = provision(&ca, SITE).unwrap();
    let receiver_pin =
        issue_local(&ca, &leaf, SITE, ca_pin, LocalRole::Receiver("127.0.0.1")).unwrap();
    let poller_pin = issue_local(&ca, &poller, SITE, ca_pin, LocalRole::Poller).unwrap();

    let mut listeners = Vec::with_capacity(HOSTS);
    let mut targets = Vec::with_capacity(HOSTS);
    for i in 0..HOSTS {
        let listener = Arc::new(TcpListener::bind("127.0.0.1:0").await.unwrap());
        targets.push(format!(
            "{SITE}/{}=cmkagent-mtls:{}",
            hostname(i),
            listener.local_addr().unwrap()
        ));
        listeners.push(listener);
    }
    let reserve = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let receiver = reserve.local_addr().unwrap();
    let pull_config = json!({
        "site":SITE, "ca":ca, "poller":poller,
        "ca_pin":data_encoding::HEXLOWER.encode(&ca_pin),
        "poller_pin":data_encoding::HEXLOWER.encode(&poller_pin)
    });
    let receiver_config = json!({
        "bind":receiver.to_string(), "site":SITE, "ca":ca, "leaf":leaf,
        "ca_pin":data_encoding::HEXLOWER.encode(&ca_pin),
        "leaf_pin":data_encoding::HEXLOWER.encode(&receiver_pin)
    });
    drop(reserve);
    let binary = env!("CARGO_BIN_EXE_server");
    let (mut server, api) = candidate_server_at(
        binary,
        &lab.dir,
        &targets.join(","),
        &pull_config,
        Some(&receiver_config),
        false,
    )
    .await;
    let mut stdout = server.stdout.take().unwrap();
    let drain =
        tokio::spawn(async move { tokio::io::copy(&mut stdout, &mut tokio::io::sink()).await });
    let exe = format!("/proc/{}/exe", server.id().unwrap());
    let binary_sha = digest(&SHA256, &fs::read(&exe).unwrap());
    assert_eq!(
        binary_sha.as_ref(),
        digest(&SHA256, &fs::read(binary).unwrap()).as_ref()
    );
    tokio::time::timeout(Duration::from_secs(5), async {
        while TcpStream::connect(receiver).await.is_err() {
            tokio::time::sleep(Duration::from_millis(30)).await;
        }
    })
    .await
    .unwrap();

    let key_started = Instant::now();
    let mut identities = Vec::with_capacity(HOSTS);
    let mut key_pins = HashSet::new();
    // Four bounded key-generation processes; no reused agent keys.
    for batch in (0..HOSTS).step_by(4) {
        let mut tasks = JoinSet::new();
        for i in batch..(batch + 4).min(HOSTS) {
            let dir = lab.dir.clone();
            tasks.spawn_blocking(move || (i, generate_identity(dir, i)));
        }
        while let Some(result) = tasks.join_next().await {
            let (i, (csr, key)) = result.unwrap();
            let key_pin = data_encoding::HEXLOWER.encode(digest(&SHA256, &key).as_ref());
            assert!(key_pins.insert(key_pin));
            identities.push((i, csr, key));
        }
    }
    identities.sort_by_key(|item| item.0);
    assert_eq!(key_pins.len(), HOSTS);
    let key_seconds = key_started.elapsed().as_secs_f64();

    let enrollment_started = Instant::now();
    let root = fs::read(ca.join("ca.der")).unwrap();
    let receiver_tls = client_tls(root.clone());
    let mut roots = RootCertStore::empty();
    roots.add(root.into()).unwrap();
    #[allow(deprecated)]
    let provider = Arc::new(rustls::crypto::ring::default_provider());
    let verifier = WebPkiClientVerifier::builder_with_provider(Arc::new(roots), provider.clone())
        .build()
        .unwrap();
    let mut peers = Vec::with_capacity(HOSTS);
    let mut certificates = HashSet::new();
    for (i, csr, key) in identities {
        // Keep this functional fleet test below the receiver's 32 accepts/s
        // limit. The existing receiver rate-limit test is a separate gate.
        tokio::time::sleep(Duration::from_millis(50)).await;
        let host = hostname(i);
        let input = json!({
            "site":SITE,"host":host,"mode":"pull","status":"enabled","alias":"Fleet lab"
        })
        .to_string();
        let (status, data, _) = admin_api(api, "/api/hosts", LAB_ADMIN, Some(&input)).await;
        assert_eq!(status, StatusCode::OK);
        let id = data["id"].as_i64().unwrap();
        let token = stage(&db, SITE, &host, ca_pin).await;
        let payload =
            serde_json::to_vec(&json!({"uuid":uuid(i),"host_name":host,"csr":csr})).unwrap();
        assert_eq!(
            request(
                receiver,
                receiver_tls.clone(),
                "/fleet-lab/agent-receiver/register_existing_token",
                &token,
                payload,
            )
            .await
            .0,
            StatusCode::OK,
            "enrollment failed for {host}"
        );
        let row = db
            .query_one(
                "SELECT agent_uuid::text,certificate_der,encode(leaf_pin,'hex')
                 FROM agent_registrations WHERE host_id=$1 AND revoked_at IS NULL",
                &[&id],
            )
            .await
            .unwrap();
        assert_eq!(row.get::<_, String>(0), uuid(i));
        let cert: Vec<u8> = row.get(1);
        let pin: String = row.get(2);
        assert_eq!(
            pin,
            data_encoding::HEXLOWER.encode(digest(&SHA256, &cert).as_ref())
        );
        assert!(certificates.insert(pin.clone()));
        let tls = Arc::new(
            ServerConfig::builder_with_provider(provider.clone())
                .with_safe_default_protocol_versions()
                .unwrap()
                .with_client_cert_verifier(verifier.clone())
                .with_single_cert(
                    vec![CertificateDer::from(cert)],
                    PrivatePkcs8KeyDer::from(key).into(),
                )
                .unwrap(),
        );
        peers.push(Peer {
            listener: listeners[i].clone(),
            tls,
            host,
            id,
            leaf_pin: pin,
        });
    }
    assert_eq!(certificates.len(), HOSTS);
    let enrollment_seconds = enrollment_started.elapsed().as_secs_f64();
    println!("100 synthetic enrollments complete");
    let indices: Vec<_> = (0..HOSTS).collect();
    let discovery_seconds = wave(&peers, &indices, api, poller_pin, 10, false).await;
    println!("100 discovery polls complete");
    audit(&db, &HashMap::new()).await;
    assert_eq!(
        db.execute(
            "UPDATE checks SET decision='active' WHERE site='fleet-lab' AND decision='new'",
            &[],
        )
        .await
        .unwrap(),
        HOSTS as u64
    );

    let failed_before = failed_host_snapshot(&db).await;
    let faults_seconds = wave(&peers, &indices, api, poller_pin, 20, true).await;
    let mut expected = HashMap::new();
    for i in 10..HOSTS {
        expected.insert(hostname(i), vec![f64::from(20 + (i % 50) as u32)]);
    }
    audit(&db, &expected).await;
    assert_eq!(failed_host_snapshot(&db).await, failed_before);
    let retry: Vec<_> = (0..10).collect();
    let retry_seconds = wave(&peers, &retry, api, poller_pin, 20, false).await;
    for i in retry {
        expected.insert(hostname(i), vec![f64::from(20 + (i % 50) as u32)]);
    }
    audit(&db, &expected).await;
    let second_seconds = wave(&peers, &indices, api, poller_pin, 30, false).await;
    for i in indices {
        expected
            .get_mut(&hostname(i))
            .unwrap()
            .push(f64::from(30 + (i % 50) as u32));
    }
    audit(&db, &expected).await;
    for peer in peers.iter().take(5) {
        let revoke = format!("/api/hosts/{}/agent-enrollment/revoke", peer.id);
        let body = json!({"revision":1,"leaf_pin":peer.leaf_pin}).to_string();
        assert_eq!(
            admin_api(api, &revoke, LAB_ADMIN, Some(&body)).await.0,
            StatusCode::NO_CONTENT
        );
        let path = format!("/api/hosts/{}/poll", peer.id);
        assert_eq!(
            admin_api(api, &path, LAB_ADMIN, Some("{}")).await.0,
            StatusCode::CONFLICT
        );
        assert!(
            tokio::time::timeout(Duration::from_millis(200), peer.listener.accept())
                .await
                .is_err()
        );
    }
    audit(&db, &expected).await;
    assert_eq!(
        binary_sha.as_ref(),
        digest(&SHA256, &fs::read(exe).unwrap()).as_ref()
    );
    server.kill().await.unwrap();
    drain.await.unwrap().unwrap();

    // v20: restore the entire registry, PKI and history into an independent
    // cluster; peers retain their original keys and never enroll again.
    let recovery_started = Instant::now();
    let source_inventory = recovery_inventory(&db).await;
    let dump = lab.dir.join("fleet.dump");
    assert!(Command::new("pg_dump")
        .args(["-Fc", "-U", "postgres", "-h"])
        .arg(&lab.dir)
        .args(["-p", "5432", "-f"])
        .arg(&dump)
        .arg("postgres")
        .status()
        .unwrap()
        .success());
    let backup_ca = lab.dir.join("backup-ca");
    let backup_leaf = lab.dir.join("backup-receiver");
    let backup_poller = lab.dir.join("backup-poller");
    rustmon::agent_pki::restore(&ca, &backup_ca, SITE, ca_pin).unwrap();
    copy_recovery_leaf(&leaf, &backup_leaf);
    copy_recovery_leaf(&poller, &backup_poller);
    let copy = Lab::new();
    let copy_ca = copy.dir.join("fleet-ca");
    let copy_leaf = copy.dir.join("fleet-receiver");
    let copy_poller = copy.dir.join("fleet-poller");
    rustmon::agent_pki::restore(&backup_ca, &copy_ca, SITE, ca_pin).unwrap();
    copy_recovery_leaf(&backup_leaf, &copy_leaf);
    copy_recovery_leaf(&backup_poller, &copy_poller);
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
    assert!(
        recovery_inventory(&restored).await == source_inventory,
        "restored registry, hosts, checks and samples differ"
    );
    let registry_query = "SELECT jsonb_agg(to_jsonb(r) ORDER BY host_id)::text
                          FROM agent_registrations r";
    let registry: String = restored
        .query_one(registry_query, &[])
        .await
        .unwrap()
        .get(0);
    let old_samples: String = restored
        .query_one(
            "SELECT jsonb_agg(to_jsonb(s) ORDER BY check_id,ts)::text FROM samples s",
            &[],
        )
        .await
        .unwrap()
        .get(0);
    let reserve = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
    let copy_receiver = reserve.local_addr().unwrap();
    let copy_pull_config = json!({
        "site":SITE, "ca":copy_ca, "poller":copy_poller,
        "ca_pin":data_encoding::HEXLOWER.encode(&ca_pin),
        "poller_pin":data_encoding::HEXLOWER.encode(&poller_pin)
    });
    let copy_receiver_config = json!({
        "bind":copy_receiver.to_string(), "site":SITE, "ca":copy_ca, "leaf":copy_leaf,
        "ca_pin":data_encoding::HEXLOWER.encode(&ca_pin),
        "leaf_pin":data_encoding::HEXLOWER.encode(&receiver_pin)
    });
    drop(reserve);
    let (mut copy_server, copy_api) = candidate_server_at(
        binary,
        &copy.dir,
        &targets.join(","),
        &copy_pull_config,
        Some(&copy_receiver_config),
        false,
    )
    .await;
    let mut copy_stdout = copy_server.stdout.take().unwrap();
    let copy_drain =
        tokio::spawn(
            async move { tokio::io::copy(&mut copy_stdout, &mut tokio::io::sink()).await },
        );
    let copy_exe = format!("/proc/{}/exe", copy_server.id().unwrap());
    assert_eq!(
        binary_sha.as_ref(),
        digest(&SHA256, &fs::read(&copy_exe).unwrap()).as_ref()
    );
    for (i, peer) in peers.iter().enumerate() {
        let path = format!("/api/hosts/{}/agent-enrollment", peer.id);
        let (status, data, _) = admin_api(copy_api, &path, LAB_ADMIN, None).await;
        assert_eq!(status, StatusCode::OK);
        assert_eq!(data["status"], if i < 5 { "revoked" } else { "registered" });
        if i < 5 {
            let path = format!("/api/hosts/{}/poll", peer.id);
            assert_eq!(
                admin_api(copy_api, &path, LAB_ADMIN, Some("{}")).await.0,
                StatusCode::CONFLICT
            );
            assert!(
                tokio::time::timeout(Duration::from_millis(200), peer.listener.accept())
                    .await
                    .is_err()
            );
        }
    }
    // Timestamp cutoff taken after restore, before any new successful pull.
    let cutoff: String = restored
        .query_one("SELECT clock_timestamp()::text", &[])
        .await
        .unwrap()
        .get(0);
    let active: Vec<_> = (5..HOSTS).collect();
    let restored_seconds = wave(&peers, &active, copy_api, poller_pin, 40, false).await;
    for i in active {
        expected
            .get_mut(&hostname(i))
            .unwrap()
            .push(f64::from(40 + (i % 50) as u32));
    }
    audit(&restored, &expected).await;
    let previous: String = restored
        .query_one(
            "SELECT jsonb_agg(to_jsonb(s) ORDER BY check_id,ts)::text
             FROM samples s WHERE ts < $1::text::timestamptz",
            &[&cutoff],
        )
        .await
        .unwrap()
        .get(0);
    assert!(previous == old_samples, "restore modified original history");
    let after_registry: String = restored
        .query_one(registry_query, &[])
        .await
        .unwrap()
        .get(0);
    assert!(after_registry == registry, "pull changed restored registry");
    assert!(
        recovery_inventory(&db).await == source_inventory,
        "source inventory changed during copy recovery"
    );
    assert_eq!(
        binary_sha.as_ref(),
        digest(&SHA256, &fs::read(copy_exe).unwrap()).as_ref()
    );
    copy_server.kill().await.unwrap();
    copy_drain.await.unwrap().unwrap();
    let recovery_seconds = recovery_started.elapsed().as_secs_f64();
    scheduled_recovery(
        &restored,
        &peers,
        &copy,
        &copy_pull_config,
        poller_pin,
        binary_sha.as_ref(),
        &mut expected,
    )
    .await;
    let final_registry: String = restored
        .query_one(registry_query, &[])
        .await
        .unwrap()
        .get(0);
    assert!(
        final_registry == registry,
        "worker changed restored registry"
    );
    assert!(
        recovery_inventory(&db).await == source_inventory,
        "source inventory changed during scheduled recovery"
    );
    let final_previous: String = restored
        .query_one(
            "SELECT jsonb_agg(to_jsonb(s) ORDER BY check_id,ts)::text
             FROM samples s WHERE ts < $1::text::timestamptz",
            &[&cutoff],
        )
        .await
        .unwrap()
        .get(0);
    assert!(
        final_previous == old_samples,
        "worker modified original history"
    );
    drop(restored);
    restored_task.await.unwrap().unwrap();
    drop(db);
    db_task.await.unwrap().unwrap();
    println!(
        "{}",
        json!({
            "profile":"native-mtls-manual-100", "hosts":HOSTS,
            "distinct_rsa4096_keys":key_pins.len(), "distinct_leaf_pins":certificates.len(),
            "max_parallel_polls":CONCURRENT, "discovery_polls":HOSTS,
            "transport_eof_rejected":4, "wrong_certificate_rejected":3,
            "wrong_hostname_rejected":3, "healthy_polls_during_fault":90,
            "retry_success":10, "second_success":HOSTS, "samples":200,
            "revoked_rejected_without_tcp":5, "exact_history_oracle":true,
            "key_generation_seconds":key_seconds, "enrollment_seconds":enrollment_seconds,
            "discovery_seconds":discovery_seconds, "fault_wave_seconds":faults_seconds,
            "retry_seconds":retry_seconds, "second_seconds":second_seconds,
            "server_binary_sha256":data_encoding::HEXLOWER.encode(binary_sha.as_ref()),
            "restore_registry_and_prior_history_exact":true,
            "restored_active_pulls":95, "restored_revoked_rejected_without_tcp":5,
            "restored_samples":295, "source_unchanged":true,
            "restore_no_reenrollment":true, "recovery_seconds":recovery_seconds,
            "restored_poll_seconds":restored_seconds,
            "synthetic_tls_peers":true, "manual_poll_not_scheduler":true,
            "endurance_24h":false
        })
    );
}
