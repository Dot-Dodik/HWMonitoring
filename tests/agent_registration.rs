#![cfg(all(feature = "runtime", target_os = "linux"))]
//! Disposable PostgreSQL cluster; only a private Unix socket is enabled.
use ring::{
    digest::{digest, SHA256},
    rand::{SecureRandom, SystemRandom},
};
use rustmon::{
    agent_pki::{provision, Fingerprint},
    agent_registration::{EnrollmentAuthority, RegisterError},
};
use serde_json::json;
use std::{
    fs::{self, DirBuilder},
    os::unix::fs::DirBuilderExt,
    path::PathBuf,
    process::Command,
};
use tokio_postgres::{Client, Config, NoTls};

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
