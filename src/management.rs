use super::*;
use http_body_util::{BodyExt, Empty, Limited};
use hyper::{body::Bytes, Request};
use hyper_util::rt::TokioIo;
use rustmon::valid_id;
use std::collections::HashMap;
use tokio::{net::TcpStream, time::timeout};

const POLL_CAPACITY: usize = 32;
const CLAIM_SIZE: usize = POLL_CAPACITY / 2;

pub struct Pull {
    targets: HashMap<String, String>,
    token: String,
    #[cfg(unix)]
    mtls: Option<cmkagent::PullLab>,
    slots: Arc<tokio::sync::Semaphore>,
}

impl Pull {
    pub fn load() -> Self {
        let mut targets = HashMap::<String, String>::new();
        for pair in std::env::var("PULL_TARGETS")
            .unwrap_or_default()
            .split(',')
            .filter(|s| !s.is_empty())
        {
            let (name, addr) = pair
                .split_once('=')
                .expect("expected site/host=address:port");
            let (site, host) = name.split_once('/').expect("expected site/host");
            if let Some(endpoint) = addr.strip_prefix("snmpv3:") {
                assert!(
                    valid_id(site)
                        && valid_id(host)
                        && !matches!(site, "." | "..")
                        && !matches!(host, "." | "..")
                        && snmp::allowed(endpoint),
                    "invalid lab device"
                );
                assert!(
                    targets.insert(name.into(), addr.into()).is_none(),
                    "duplicate pull target"
                );
                continue;
            }
            if let Some(endpoint) = addr.strip_prefix("cmkagent-mtls:") {
                assert!(cfg!(unix), "agent pull mTLS lab requires Unix");
                assert!(
                    valid_id(site)
                        && valid_id(host)
                        && endpoint
                            .parse::<std::net::SocketAddr>()
                            .is_ok_and(|socket| {
                                socket.ip().is_loopback() && socket.port() != 0
                            }),
                    "invalid mTLS lab target"
                );
                assert!(
                    targets.insert(name.into(), addr.into()).is_none(),
                    "duplicate pull target"
                );
                continue;
            }
            let socket = addr.strip_prefix("cmkagent:").unwrap_or(addr);
            let (node, port) = socket.split_once(':').expect("expected address:port");
            assert!(
                valid_id(site)
                    && valid_id(host)
                    && valid_id(node)
                    && port.parse::<u16>().is_ok_and(|n| n > 0),
                "invalid pull configuration"
            );
            assert!(
                targets.insert(name.into(), addr.into()).is_none(),
                "duplicate pull target"
            );
        }
        let native = |v: &String| v.starts_with("snmpv3:") || cmkagent_target(v);
        let token = if targets.values().all(native) {
            String::new()
        } else {
            secret("PULL_TOKEN")
        };
        #[cfg(unix)]
        let mtls = cmkagent::PullLab::load();
        #[cfg(unix)]
        for (key, address) in &targets {
            if address.starts_with("cmkagent-mtls:") {
                let site = key.split_once('/').expect("validated target").0;
                assert!(
                    mtls.as_ref().is_some_and(|config| config.site == site),
                    "mTLS target requires matching lab site configuration"
                );
            }
        }
        Self {
            #[cfg(unix)]
            mtls,
            targets,
            token,
            slots: Arc::new(tokio::sync::Semaphore::new(POLL_CAPACITY)),
        }
    }
    pub fn verify_separation(&self, agent: &str, admin: &str) {
        assert!(
            self.token != agent && self.token != admin,
            "use a separate pull token"
        );
    }
    pub fn dynamic_policy(&self) -> (String, Vec<String>, Vec<String>) {
        #[cfg(unix)]
        if let Some(config) = &self.mtls {
            let policy = config.network_policy();
            return (config.site.clone(), policy.cidrs(), policy.ports());
        }
        (String::new(), Vec::new(), Vec::new())
    }
    fn dynamic_allowed(&self, site: &str, endpoint: &str) -> bool {
        #[cfg(unix)]
        if let Some(config) = &self.mtls {
            return site == config.site
                && endpoint
                    .parse()
                    .is_ok_and(|address| config.network_policy().allows(address));
        }
        let _ = (site, endpoint);
        false
    }
    fn target(&self, site: &str, host: &str) -> Option<&String> {
        self.targets.get(&format!("{site}/{host}"))
    }
}

fn cmkagent_target(address: &str) -> bool {
    address.starts_with("cmkagent:") || address.starts_with("cmkagent-mtls:")
}

async fn fetch(addr: &str, key: &str) -> Option<Snapshot> {
    let io = TokioIo::new(TcpStream::connect(addr).await.ok()?);
    let (mut client, connection) = hyper::client::conn::http1::handshake(io).await.ok()?;
    tokio::spawn(async move {
        let _ = timeout(Duration::from_secs(10), connection).await;
    });
    let req = Request::get("/v1/report")
        .header("host", addr)
        .header("connection", "close")
        .header("authorization", format!("Bearer {key}"))
        .body(Empty::<Bytes>::new())
        .ok()?;
    let res = client.send_request(req).await.ok()?;
    if res.status() != Code::OK {
        return None;
    }
    let bytes = Limited::new(res.into_body(), 16384)
        .collect()
        .await
        .ok()?
        .to_bytes();
    serde_json::from_slice::<WireReport>(&bytes)
        .ok()?
        .normalize()
}
pub async fn store(
    a: &App,
    r: Snapshot,
    rev: Option<i64>,
    stamp: Option<i64>,
    replay: bool,
) -> Result<Code> {
    if !r.valid() {
        return Err(Code::BAD_REQUEST);
    }
    let complete = r.complete;
    let names: Vec<_> = r.metrics.iter().map(|m| m.id.as_str()).collect();
    let vals: Vec<_> = r.metrics.iter().map(|m| m.value).collect();
    let states: Vec<_> = r.metrics.iter().map(|m| m.state()).collect();
    let units: Vec<_> = r.metrics.iter().map(|m| m.unit.symbol()).collect();
    let mode = if rev.is_some() { "pull" } else { "push" };
    let writer = a.writers.next();
    if replay {
        let ok: bool = writer
            .db
            .query_one(
                &writer.replay,
                &[&r.site, &r.host, &names, &vals, &units, &stamp],
            )
            .await
            .map_err(db_err)?
            .get(0);
        return if ok {
            Ok(Code::NO_CONTENT)
        } else {
            Err(Code::CONFLICT)
        };
    }
    let ok: bool = writer
        .db
        .query_one(
            &writer.report,
            &[
                &r.site, &r.host, &names, &vals, &states, &mode, &rev, &complete, &units, &stamp,
            ],
        )
        .await
        .map_err(db_err)?
        .get(0);
    if ok {
        Ok(Code::NO_CONTENT)
    } else {
        Err(Code::CONFLICT)
    }
}
async fn collect(
    a: &App,
    site: &str,
    host: &str,
    revision: i64,
    dynamic: Option<&str>,
) -> Result<Code> {
    if let Some(endpoint) = dynamic {
        if a.pull.target(site, host).is_some() || !a.pull.dynamic_allowed(site, endpoint) {
            return Err(Code::UNPROCESSABLE_ENTITY);
        }
        #[cfg(unix)]
        {
            let config = a.pull.mtls.as_ref().ok_or(Code::UNPROCESSABLE_ENTITY)?;
            return config
                .collect(a, endpoint, site, host, revision, true)
                .await;
        }
        #[cfg(not(unix))]
        return Err(Code::UNPROCESSABLE_ENTITY);
    }
    let addr = a
        .pull
        .target(site, host)
        .ok_or(Code::UNPROCESSABLE_ENTITY)?;
    #[cfg(unix)]
    if let Some(endpoint) = addr.strip_prefix("cmkagent-mtls:") {
        let config = a.pull.mtls.as_ref().ok_or(Code::UNPROCESSABLE_ENTITY)?;
        return config
            .collect(a, endpoint, site, host, revision, false)
            .await;
    }
    if let Some(endpoint) = addr.strip_prefix("cmkagent:") {
        return cmkagent::collect(a, endpoint, site, host, revision).await;
    }
    let report = timeout(Duration::from_secs(8), async {
        if let Some(endpoint) = addr.strip_prefix("snmpv3:") {
            snmp::snapshot(site, host, endpoint).await
        } else {
            fetch(addr, &a.pull.token).await
        }
    })
    .await
    .map_err(|_| Code::GATEWAY_TIMEOUT)?
    .ok_or(Code::BAD_GATEWAY)?;
    if report.site != site || report.host != host || !report.valid() {
        return Err(Code::BAD_GATEWAY);
    }
    store(a, report, Some(revision), None, false).await
}
// Refill a half-empty window without waiting for its slowest host.
async fn drain_to(tasks: &mut tokio::task::JoinSet<bool>, remaining: usize) -> (i64, i64) {
    let (mut good, mut bad) = (0, 0);
    while tasks.len() > remaining {
        if matches!(tasks.join_next().await, Some(Ok(true))) {
            good += 1;
        } else {
            bad += 1;
        }
    }
    (good, bad)
}

#[tokio::test]
async fn slow_host_does_not_block_refill() {
    let limit = format!("LIMIT {CLAIM_SIZE} FOR UPDATE SKIP LOCKED");
    assert!(include_str!("claim.sql").contains(&limit));
    let mut tasks = tokio::task::JoinSet::new();
    let (release, held) = tokio::sync::oneshot::channel();
    tasks.spawn(async move { held.await.is_ok() });
    for _ in 1..POLL_CAPACITY {
        tasks.spawn(async { true });
    }
    let refill = drain_to(&mut tasks, POLL_CAPACITY - CLAIM_SIZE);
    let counts = timeout(Duration::from_secs(2), refill).await.unwrap();
    assert_eq!(counts, (CLAIM_SIZE as i64, 0));
    for _ in 0..CLAIM_SIZE {
        tasks.spawn(async { false });
    }
    assert_eq!(tasks.len(), POLL_CAPACITY);
    release.send(()).unwrap();
    let counts = drain_to(&mut tasks, 0).await;
    let successes = (POLL_CAPACITY - CLAIM_SIZE) as i64;
    assert_eq!(counts, (successes, CLAIM_SIZE as i64));
}

pub async fn schedule(a: Arc<App>, name: String) {
    let targets: Vec<_> = a.pull.targets.keys().cloned().collect();
    let mut sites: Vec<_> = targets
        .iter()
        .filter_map(|k| k.split_once('/').map(|v| v.0))
        .collect();
    let (dynamic_site, dynamic_cidrs, dynamic_ports) = a.pull.dynamic_policy();
    if !dynamic_ports.is_empty() {
        sites.push(dynamic_site.as_str());
    }
    sites.sort_unstable();
    sites.dedup();
    let mut tasks = tokio::task::JoinSet::new();
    let (mut good, mut bad) = (0i64, 0i64);
    loop {
        if let Err(e)=a.db.execute("INSERT INTO poll_workers(name,sites,heartbeat,succeeded,failed)
          VALUES($1,$2,now(),$3,$4) ON CONFLICT(name) DO UPDATE SET sites=excluded.sites,heartbeat=now(),
          succeeded=poll_workers.succeeded+excluded.succeeded,failed=poll_workers.failed+excluded.failed",
          &[&name,&sites,&good,&bad]).await{
            db_err(e);
            tokio::time::sleep(Duration::from_secs(5)).await;
            continue
        }
        (good, bad) = (0, 0);
        let rows = match a
            .db
            .query(
                include_str!("claim.sql"),
                &[&targets, &dynamic_site, &dynamic_cidrs, &dynamic_ports],
            )
            .await
        {
            Ok(rows) => rows,
            Err(e) => {
                db_err(e);
                tokio::time::sleep(Duration::from_secs(5)).await;
                continue;
            }
        };
        let full = rows.len() == CLAIM_SIZE;
        for row in rows {
            let a = a.clone();
            tasks.spawn(async move {
                let _permit = a.pull.slots.clone().acquire_owned().await.unwrap();
                let site: String = row.get(0);
                let host: String = row.get(1);
                let dynamic: Option<String> = row.get(3);
                if let Err(e) = collect(&a, &site, &host, row.get(2), dynamic.as_deref()).await {
                    eprintln!("pull {site}/{host}: {e}");
                    return false;
                }
                true
            });
        }
        let remaining = if full { POLL_CAPACITY - CLAIM_SIZE } else { 0 };
        (good, bad) = drain_to(&mut tasks, remaining).await;
        if !full && good + bad == 0 {
            tokio::time::sleep(Duration::from_secs(5)).await;
        }
    }
}
pub async fn pull_policy(
    State(a): Shared,
    Extension(user): Extension<User>,
) -> Result<impl axum::response::IntoResponse> {
    user.require(Role::Admin)?;
    let (site, cidrs, ports) = a.pull.dynamic_policy();
    let data = serde_json::json!({"site": site, "cidrs": cidrs, "ports": ports});
    Ok(([("cache-control", "no-store")], Json(data)))
}

pub async fn workers(State(a): Shared, Extension(user): Extension<User>) -> Result<Json<Value>> {
    user.require(Role::Viewer)?;
    let row=a.db.query_one("SELECT coalesce(jsonb_agg(to_jsonb(w)||jsonb_build_object('online',heartbeat>now()-interval '45 seconds') ORDER BY name),'[]') FROM poll_workers w",&[]).await.map_err(db_err)?;
    Ok(Json(row.get(0)))
}

#[derive(Deserialize, serde::Serialize)]
pub struct Config {
    site: String,
    host: String,
    alias: String,
    mode: String,
    status: String,
    id: Option<i64>,
    revision: Option<i64>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pull_endpoint: Option<String>,
}
async fn validate_config(a: &App, c: &Config) -> Result<Option<String>> {
    if !valid_id(&c.site)
        || !valid_id(&c.host)
        || c.alias.len() > 200
        || !matches!(c.mode.as_str(), "pull" | "push" | "hybrid")
        || !matches!(c.status.as_str(), "enabled" | "paused" | "archived")
    {
        return Err(Code::BAD_REQUEST);
    }
    let stored: Option<String> = if let Some(id) = c.id {
        a.db.query_opt(
            "SELECT dynamic_pull_endpoint FROM monitored_hosts
             WHERE id=$1 AND site=$2 AND host=$3 AND revision=$4",
            &[&id, &c.site, &c.host, &c.revision],
        )
        .await
        .map_err(db_err)?
        .ok_or(Code::CONFLICT)?
        .get(0)
    } else {
        None
    };
    let target = a.pull.target(&c.site, &c.host);
    if let Some(endpoint) = &c.pull_endpoint {
        let socket = endpoint
            .parse::<std::net::SocketAddrV4>()
            .map_err(|_| Code::BAD_REQUEST)?;
        if c.mode != "pull" || socket.port() == 0 {
            return Err(Code::BAD_REQUEST);
        }
        if socket.to_string() != *endpoint {
            return Err(Code::BAD_REQUEST);
        }
        if let Some(address) = target {
            let expected = address
                .strip_prefix("cmkagent-mtls:")
                .or_else(|| address.strip_prefix("cmkagent:"))
                .unwrap_or(address);
            if expected != endpoint.as_str() || stored.is_some() {
                return Err(Code::UNPROCESSABLE_ENTITY);
            }
        } else if a.pull.dynamic_allowed(&c.site, endpoint) {
            return Ok(Some(endpoint.clone()));
        } else {
            return Err(Code::UNPROCESSABLE_ENTITY);
        }
    }
    if c.mode == "push" {
        return Ok(None);
    }
    if let Some(endpoint) = stored {
        if c.mode != "pull"
            || (c.status == "enabled"
                && (target.is_some() || !a.pull.dynamic_allowed(&c.site, &endpoint)))
        {
            return Err(Code::UNPROCESSABLE_ENTITY);
        }
        return Ok(Some(endpoint));
    }
    if c.mode == "hybrid" && target.is_some_and(|v| cmkagent_target(v)) {
        return Err(Code::UNPROCESSABLE_ENTITY);
    }
    if c.status == "enabled" && target.is_none() {
        return Err(Code::UNPROCESSABLE_ENTITY);
    }
    Ok(None)
}

pub async fn history(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
) -> Result<Json<Value>> {
    user.require(Role::Admin)?;
    let sql = "SELECT coalesce(jsonb_agg(h ORDER BY revision DESC),'[]')
        FROM host_config_history h WHERE host_id=$1";
    let row = a.db.query_one(sql, &[&id]).await.map_err(db_err)?;
    Ok(Json(row.get(0)))
}

pub async fn apply_group(
    State(a): Shared,
    Extension(user): Extension<User>,
    Json(changes): Json<Vec<Config>>,
) -> Result<Json<Value>> {
    user.require(Role::Admin)?;
    if !(1..=50).contains(&changes.len()) {
        return Err(Code::BAD_REQUEST);
    }
    let mut ids = std::collections::HashSet::new();
    for c in &changes {
        let id = c.id.ok_or(Code::BAD_REQUEST)?;
        if id <= 0 || c.revision.unwrap_or_default() <= 0 || !ids.insert(id) {
            return Err(Code::BAD_REQUEST);
        }
        if c.pull_endpoint.is_some() {
            return Err(Code::BAD_REQUEST);
        }
        let _ = validate_config(&a, c).await?;
    }
    let payload = serde_json::to_value(changes).map_err(|_| Code::BAD_REQUEST)?;
    let sql = "SELECT apply_host_configs($1)";
    let row = a.db.query_one(sql, &[&payload]).await.map_err(db_err)?;
    let updated: Option<Value> = row.get(0);
    updated.map(Json).ok_or(Code::CONFLICT)
}

pub async fn save(
    State(a): Shared,
    Extension(user): Extension<User>,
    Json(c): Json<Config>,
) -> Result<Json<Value>> {
    user.require(Role::Admin)?;
    let dynamic = validate_config(&a, &c).await?;
    let row = if let Some(id) = c.id {
        a.db.query_opt(
            include_str!("host-save.sql"),
            &[
                &c.site,
                &c.host,
                &c.alias,
                &c.mode,
                &c.status,
                &id,
                &c.revision,
                &c.pull_endpoint,
                &dynamic,
            ],
        )
        .await
    } else {
        a.db.query_opt(
            "INSERT INTO monitored_hosts(site,host,alias,mode,status,pull_endpoint,dynamic_pull_endpoint) VALUES($1,$2,$3,$4,$5,$6,$7)
          ON CONFLICT DO NOTHING RETURNING to_jsonb(monitored_hosts)",
            &[
                &c.site,
                &c.host,
                &c.alias,
                &c.mode,
                &c.status,
                &c.pull_endpoint,
                &dynamic,
            ],
        )
        .await
    }
    .map_err(db_err)?
    .ok_or(Code::CONFLICT)?;
    Ok(Json(row.get(0)))
}
pub async fn list(
    State(a): Shared,
    Extension(user): Extension<User>,
    Query(f): Query<Filter>,
) -> Result<Json<Value>> {
    user.require(Role::Viewer)?;
    Ok(Json(
        a.db.query_one(
            include_str!("hosts.sql"),
            &[&f.site, &f.status, &f.q, &(i64::from(f.page) * 50)],
        )
        .await
        .map_err(db_err)?
        .get(0),
    ))
}
// HostContactProfile roles from Dot-Dodik/AddOn-cmk-Rust (MIT, bff7573).
pub async fn contacts(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
) -> Result<impl axum::response::IntoResponse> {
    user.require(Role::Operator)?;
    let sql = "SELECT jsonb_build_object('revision',coalesce(c.revision,0),
        'contacts',coalesce(c.contacts,'{}'::jsonb))
        FROM monitored_hosts h LEFT JOIN host_cardbook c ON c.host_id=h.id WHERE h.id=$1";
    let row = a.db.query_opt(sql, &[&id]).await.map_err(db_err)?;
    let book: Value = row.ok_or(Code::NOT_FOUND)?.get(0);
    Ok(([("cache-control", "private, no-store")], Json(book)))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Cardbook {
    revision: i64,
    contacts: Value,
}

fn valid_person(person: &Value) -> bool {
    let Some(fields) = person.as_object() else {
        return false;
    };
    fields.iter().all(|(key, value)| {
        let Some(s) = value.as_str() else {
            return false;
        };
        if s.trim() != s || s.chars().any(char::is_control) {
            return false;
        }
        match key.as_str() {
            "name" => s.len() <= 120,
            "email" => {
                s.is_empty()
                    || (s.len() <= 254
                        && s.split_once('@').is_some_and(|(local, domain)| {
                            !local.is_empty()
                                && local
                                    .bytes()
                                    .all(|b| b.is_ascii_alphanumeric() || b"._+-".contains(&b))
                                && domain.split('.').count() >= 2
                                && domain.split('.').all(|part| {
                                    !part.is_empty()
                                        && part
                                            .bytes()
                                            .all(|b| b.is_ascii_alphanumeric() || b == b'-')
                                })
                        }))
            }
            "telegram_chat_id" => {
                s.is_empty()
                    || s.parse::<i64>()
                        .is_ok_and(|id| id != 0 && id.to_string() == s)
            }
            "whatsapp" => {
                let digits = s.strip_prefix('+').unwrap_or(s);
                s.is_empty()
                    || ((8..=15).contains(&digits.len())
                        && !digits.starts_with('0')
                        && digits.bytes().all(|b| b.is_ascii_digit()))
            }
            _ => false,
        }
    })
}

pub async fn save_contacts(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Json(book): Json<Cardbook>,
) -> Result<Code> {
    user.require(Role::Admin)?;
    let valid = book.contacts.as_object().is_some_and(|roles| {
        roles.iter().all(|(role, person)| {
            matches!(role.as_str(), "pic" | "it_ops" | "supervisor") && valid_person(person)
        })
    });
    if !valid || book.revision < 0 {
        return Err(Code::UNPROCESSABLE_ENTITY);
    }
    let sql = if book.revision == 0 {
        "INSERT INTO host_cardbook(host_id,contacts)
         SELECT id,$2 FROM monitored_hosts WHERE id=$1 AND $3::bigint=0
         ON CONFLICT DO NOTHING"
    } else {
        "UPDATE host_cardbook SET contacts=$2,revision=revision+1 WHERE host_id=$1 AND revision=$3"
    };
    let changed =
        a.db.execute(sql, &[&id, &book.contacts, &book.revision])
            .await
            .map_err(db_err)?;
    if changed == 0 {
        return Err(Code::CONFLICT);
    }
    Ok(Code::NO_CONTENT)
}

pub async fn inventory(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
) -> Result<Json<Value>> {
    user.require(Role::Viewer)?;
    let mut data: Value =
        a.db.query_opt(include_str!("inventory.sql"), &[&id])
            .await
            .map_err(db_err)?
            .ok_or(Code::NOT_FOUND)?
            .get(0);
    let h = &data["host"];
    if let (Some(site), Some(host)) = (h["site"].as_str(), h["host"].as_str()) {
        let target = a.pull.target(site, host);
        data["cmkagent"] = Value::Bool(
            h["dynamic_pull_endpoint"].is_string() || target.is_some_and(|v| cmkagent_target(v)),
        );
    }
    Ok(Json(data))
}
pub async fn poll(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
) -> Result<Code> {
    user.require(Role::Operator)?;
    let row=a.db.query_opt("SELECT site,host,revision,dynamic_pull_endpoint FROM monitored_hosts WHERE id=$1 AND mode IN ('pull','hybrid') AND status='enabled'",&[&id]).await.map_err(db_err)?.ok_or(Code::CONFLICT)?;
    let _slot = a
        .pull
        .slots
        .try_acquire()
        .map_err(|_| Code::TOO_MANY_REQUESTS)?;
    collect(
        &a,
        row.get::<_, &str>(0),
        row.get::<_, &str>(1),
        row.get(2),
        row.get(3),
    )
    .await
}
#[derive(Deserialize)]
pub struct Decision {
    decision: String,
    seen: String,
    misses: i32,
    previous: String,
}
pub async fn decide(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path((id, check)): Path<(i64, i64)>,
    Json(d): Json<Decision>,
) -> Result<Code> {
    user.require(Role::Admin)?;
    if d.previous == d.decision || !matches!(d.decision.as_str(), "active" | "ignored") {
        return Err(Code::BAD_REQUEST);
    }
    let n =
        a.db.execute(
            "UPDATE checks c SET decision=$3,ack='' FROM monitored_hosts h
        WHERE h.id=$1 AND c.id=$2 AND h.site=c.site AND h.host=c.host AND h.status='enabled'
        AND c.seen=$4::text::timestamptz AND c.misses=$5 AND c.decision=$6
        AND ($3='ignored' OR c.misses=0)",
            &[&id, &check, &d.decision, &d.seen, &d.misses, &d.previous],
        )
        .await
        .map_err(db_err)?;
    if n == 0 {
        return Err(Code::CONFLICT);
    }
    Ok(Code::NO_CONTENT)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Recipe {
    interval: u64,
    revision: i64,
    plugins: Vec<String>,
}
pub async fn bake(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Json(recipe): Json<Recipe>,
) -> Result<Json<rustmon::bakery::Profile>> {
    user.require(Role::Admin)?;
    let row=a.db.query_opt("SELECT site,host,mode FROM monitored_hosts WHERE id=$1 AND revision=$2 AND status='enabled'",&[&id,&recipe.revision]).await.map_err(db_err)?.ok_or(Code::CONFLICT)?;
    let profile = rustmon::bakery::Profile {
        version: 1,
        site: row.get(0),
        host: row.get(1),
        mode: row.get(2),
        revision: recipe.revision,
        interval: recipe.interval,
        plugins: recipe.plugins,
    };
    if !profile.valid() {
        return Err(Code::BAD_REQUEST);
    }
    Ok(Json(profile))
}

pub async fn reporting(
    State(a): Shared,
    Extension(user): Extension<User>,
    Query(f): Query<Filter>,
) -> Result<Json<Value>> {
    user.require(Role::Viewer)?;
    if !f.site.is_empty() && !valid_id(&f.site) {
        return Err(Code::BAD_REQUEST);
    }
    let row =
        a.db.query_one(
            include_str!("reporting.sql"),
            &[&f.site, &(100 * i64::from(f.page))],
        )
        .await
        .map_err(db_err)?;
    Ok(Json(row.get(0)))
}
