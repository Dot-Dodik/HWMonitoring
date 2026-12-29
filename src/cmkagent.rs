//! Reader for Dot-Dodik/cmkagent-rust local checks. No commands or credentials
//! are sent on this transport. Targets must be configured by the server owner.
use super::*;
use std::collections::HashSet;
use tokio::{io::AsyncReadExt, net::TcpStream, time::timeout};

const MAX_BYTES: u64 = 2 * 1024 * 1024;
const MAX_CHECKS: usize = 512;

fn reading(perf: &str) -> Option<(f64, &str)> {
    perf.split('|').find_map(component)
}

fn component(metric: &str) -> Option<(f64, &str)> {
    let (name, raw) = metric.split_once('=')?;
    if name.is_empty() {
        return None;
    }
    let first = raw.split(';').next()?;
    let index = first.find(|c: char| !c.is_ascii_digit() && !".+-".contains(c));
    let (number, unit) = first.split_at(index.unwrap_or(first.len()));
    let value: f64 = number.parse().ok()?;
    if !value.is_finite() || value.abs() > 1e18 {
        return None;
    }
    let symbol = match unit {
        "" => "count",
        "%" | "ms" | "s" | "B" | "KB" | "MB" | "GB" | "TB" | "dBm" | "°C" => unit,
        "C" => "°C",
        _ => return None,
    };
    Some((value, symbol))
}

fn parse(data: &str, host: &str, now: u64) -> Option<Value> {
    if !data.ends_with('\n') || data.contains('\0') {
        return None;
    }
    let mut lines = data.lines();
    if lines.next()? != "<<<check_mk>>>" {
        return None;
    }
    let mut header = true;
    let mut matched = false;
    let mut local = false;
    let mut expired = false;
    let mut names = HashSet::new();
    let mut rows = Vec::new();
    for line in lines {
        if line.starts_with("<<<") {
            if !line.ends_with(">>>") || !matched {
                return None;
            }
            header = false;
            local = line == "<<<local:sep(0)>>>";
            expired = false;
            if let Some(cache) = line.strip_prefix("<<<local:cached(") {
                let (stamp, ttl) = cache.strip_suffix("):sep(0)>>>")?.split_once(',')?;
                let stamp: u64 = stamp.parse().ok()?;
                let ttl: u64 = ttl.parse().ok()?;
                expired = stamp > now + 60 || stamp.checked_add(ttl)? < now;
                local = true;
            } else if line.starts_with("<<<local") && !local {
                return None;
            }
            continue;
        }
        if header {
            if let Some(name) = line.strip_prefix("Hostname:") {
                if matched || !name.trim().eq_ignore_ascii_case(host) {
                    return None;
                }
                matched = true;
            }
        }
        if !local || line.trim().is_empty() {
            continue;
        }
        let (code, rest) = line.split_once(" \"")?;
        let (name, fields) = rest.split_once("\" ")?;
        let (perf, summary) = fields.split_once(' ')?;
        if name.is_empty()
            || name.len() > 255
            || name.chars().any(char::is_control)
            || !names.insert(name)
            || names.len() > MAX_CHECKS
            || perf.is_empty()
            || perf.len() > 4096
        {
            return None;
        }
        let number = match code {
            "0" => 0,
            "1" => 1,
            "2" => 2,
            "3" => 3,
            _ => return None,
        };
        let status = if expired { 3 } else { number };
        let (value, unit) = if expired {
            (3.0, "state")
        } else {
            reading(perf).unwrap_or((status as f64, "state"))
        };
        let state = ["OK", "WARN", "CRIT", "UNKNOWN"][status];
        rows.push(serde_json::json!({
            "name": name, "state": state,
            "reading": value, "unit": unit, "perf": perf,
            "summary": summary.chars().take(2048).collect::<String>()
        }));
    }
    (!rows.is_empty()).then_some(Value::Array(rows))
}

async fn read_plain(mut stream: impl tokio::io::AsyncRead + Unpin) -> Option<Vec<u8>> {
    let mut prefix = [0; 2];
    stream.read_exact(&mut prefix).await.ok()?;
    // Registered agents send "16" and wait for a TLS ClientHello. The plain
    // reader must reject that handshake immediately, without sending anything.
    if &prefix != b"<<" {
        return None;
    }
    let mut bytes = prefix.to_vec();
    stream
        .take(MAX_BYTES + 1 - prefix.len() as u64)
        .read_to_end(&mut bytes)
        .await
        .ok()?;
    (bytes.len() as u64 <= MAX_BYTES).then_some(bytes)
}

async fn read(endpoint: &str, host: &str) -> Option<Value> {
    let stream = TcpStream::connect(endpoint).await.ok()?;
    let bytes = read_plain(stream).await?;
    let now = std::time::UNIX_EPOCH.elapsed().ok()?.as_secs();
    parse(std::str::from_utf8(&bytes).ok()?, host, now)
}

pub async fn collect(a: &App, endpoint: &str, site: &str, host: &str, rev: i64) -> Result<Code> {
    let rows = timeout(Duration::from_secs(8), read(endpoint, host))
        .await
        .map_err(|_| Code::GATEWAY_TIMEOUT)?
        .ok_or(Code::BAD_GATEWAY)?;
    store(a, site, host, rev, &rows, None).await
}

async fn store(
    a: &App,
    site: &str,
    host: &str,
    rev: i64,
    rows: &Value,
    binding: Option<&[u8]>,
) -> Result<Code> {
    let writer = a.writers.next();
    let row = writer
        .db
        .query_one(
            include_str!("cmkagent.sql"),
            &[&site, &host, &rev, rows, &binding],
        )
        .await
        .map_err(db_err)?;
    if row.get::<_, bool>(0) {
        Ok(Code::NO_CONTENT)
    } else {
        Err(Code::CONFLICT)
    }
}

#[cfg(unix)]
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PullLab {
    pub site: String,
    ca: std::path::PathBuf,
    ca_pin: String,
    poller: std::path::PathBuf,
    poller_pin: String,
    #[serde(default)]
    pub dynamic_ports: Vec<u16>,
    #[serde(default)]
    dynamic_cidrs: Vec<String>,
    #[serde(skip)]
    network_policy: Option<rustmon::agent_pull::PullNetworkPolicy>,
}

#[cfg(unix)]
impl PullLab {
    pub fn load() -> Option<Self> {
        let value = std::env::var_os("HWMON_AGENT_PULL_LAB")?;
        let value = value
            .to_str()
            .filter(|text| text.len() <= 4096)
            .expect("invalid HWMON_AGENT_PULL_LAB");
        let mut config: Self = serde_json::from_str(value).expect("invalid pull lab configuration");
        assert!(
            rustmon::valid_id(&config.site)
                && config.ca.is_absolute()
                && config.poller.is_absolute()
                && super::receiver_lab::pin(&config.ca_pin).is_some()
                && super::receiver_lab::pin(&config.poller_pin).is_some()
                && config.dynamic_ports.len() <= 32
                && config.dynamic_ports.iter().all(|port| *port != 0),
            "invalid pull lab identity configuration"
        );
        config.network_policy = Some(
            rustmon::agent_pull::PullNetworkPolicy::parse(
                &config.dynamic_cidrs,
                &config.dynamic_ports,
            )
            .expect("invalid dynamic IPv4 pull policy"),
        );
        Some(config)
    }

    pub fn network_policy(&self) -> &rustmon::agent_pull::PullNetworkPolicy {
        self.network_policy
            .as_ref()
            .expect("validated network policy")
    }

    pub async fn collect(
        &self,
        a: &App,
        endpoint: &str,
        site: &str,
        host: &str,
        rev: i64,
        dynamic: bool,
    ) -> Result<Code> {
        use rustmon::agent_pull::{AgentPull, PullConfig};

        if self.site != site {
            return Err(Code::CONFLICT);
        }
        let ca_pin = super::receiver_lab::pin(&self.ca_pin).expect("validated CA pin");
        let row =
            a.db.query_opt(
                "SELECT r.agent_uuid::text,r.leaf_pin FROM agent_registrations r
                 JOIN monitored_hosts h ON h.id=r.host_id
                 WHERE h.site=$1 AND h.host=$2 AND h.revision=$3
                   AND h.status='enabled' AND h.mode='pull'
                   AND (r.site,r.host,r.host_revision)=(h.site,h.host,h.revision)
                   AND r.ca_pin=$4 AND r.revoked_at IS NULL",
                &[&site, &host, &rev, &ca_pin.as_slice()],
            )
            .await
            .map_err(db_err)?
            .ok_or(Code::CONFLICT)?;
        let uuid: &str = row.get(0);
        let pin: &[u8] = row.get(1);
        let pull = AgentPull::new(PullConfig {
            site,
            ca: &self.ca,
            ca_pin,
            poller: &self.poller,
            poller_pin: super::receiver_lab::pin(&self.poller_pin).expect("validated poller pin"),
            uuid,
            host,
            agent_pin: pin.try_into().map_err(|_| Code::CONFLICT)?,
        })
        .map_err(|_| Code::BAD_GATEWAY)?;
        let address = endpoint.parse().map_err(|_| Code::UNPROCESSABLE_ENTITY)?;
        let result = if dynamic {
            pull.fetch_dynamic(address, self.network_policy()).await
        } else {
            pull.fetch(address).await
        };
        let body = result.map_err(|error| {
            if error.kind() == std::io::ErrorKind::TimedOut {
                Code::GATEWAY_TIMEOUT
            } else {
                Code::BAD_GATEWAY
            }
        })?;
        let now = std::time::UNIX_EPOCH
            .elapsed()
            .map_err(|_| Code::INTERNAL_SERVER_ERROR)?
            .as_secs();
        let rows = parse(&body, host, now).ok_or(Code::BAD_GATEWAY)?;
        store(a, site, host, rev, &rows, Some(pin)).await
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Selection {
    revision: i64,
    ids: Vec<i64>,
    seen: Vec<String>,
}

pub async fn accept_all(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Json(request): Json<Selection>,
) -> Result<Code> {
    user.require(Role::Admin)?;
    let ids = request.ids;
    let seen = request.seen;
    if ids.is_empty()
        || ids.len() > MAX_CHECKS
        || ids.len() != seen.len()
        || ids.iter().collect::<HashSet<_>>().len() != ids.len()
    {
        return Err(Code::BAD_REQUEST);
    }
    let sql = "WITH target AS MATERIALIZED (
        SELECT site,host FROM monitored_hosts
        WHERE id=$1 AND revision=$2 AND status='enabled' FOR UPDATE
    ), pending AS MATERIALIZED (
        SELECT c.id,c.seen FROM checks c JOIN target USING(site,host)
        WHERE c.decision='new' AND c.misses=0 ORDER BY c.id FOR UPDATE OF c
    ), eligible AS MATERIALIZED (
        SELECT p.id FROM pending p JOIN unnest($3::bigint[],$4::text[]) AS v(check_id,stamp)
        ON p.id=v.check_id AND to_jsonb(p.seen)#>>'{}'=v.stamp
    )
    UPDATE checks SET decision='active' WHERE id IN (SELECT id FROM eligible)
    AND (SELECT count(*) FROM pending)=cardinality($3)
    AND (SELECT count(*) FROM eligible)=cardinality($3)";
    let n =
        a.db.execute(sql, &[&id, &request.revision, &ids, &seen])
            .await
            .map_err(db_err)?;
    if n == 0 {
        return Err(Code::CONFLICT);
    }
    Ok(Code::NO_CONTENT)
}

#[test]
fn local_check_fixture() {
    let body = concat!(
        "<<<check_mk>>>\nHostname: PC-01\n<<<uptime>>>\n1234\n",
        "<<<local:sep(0)>>>\n0 \"Info_CPU\" cpu=5%;80;90|temp=38 OK\n",
        "<<<local:cached(1000,120):sep(0)>>>\n2 \"Health_Storage (SSD)\" - alert\n",
    );
    let result = parse(body, "pc-01", 1050).unwrap();
    assert_eq!(result.as_array().unwrap().len(), 2);
    assert_eq!(result[0]["reading"], 5.0);
    assert_eq!(result[1]["state"], "CRIT");
    assert_eq!(parse(body, "PC-01", 1200).unwrap()[1]["state"], "UNKNOWN");
    assert!(parse(body, "other", 1000).is_none());
    assert!(parse(body.trim_end(), "PC-01", 1000).is_none());
    let duplicate = body.replace("Info_CPU", "Health_Storage (SSD)");
    assert!(parse(&duplicate, "PC-01", 1000).is_none());
    assert!(parse("<<<check_mk>>>\nHostname: PC-01\n", "PC-01", 0).is_none());
}

#[test]
fn first_supported_local_metric() {
    assert_eq!(reading("a=U|b=2rpm|c=78%;80;90|d=4ms"), Some((78.0, "%")));
    assert_eq!(reading("a=-7C|b=20%"), Some((-7.0, "°C")));
    assert_eq!(reading("=88%|bad|x=1ms"), Some((1.0, "ms")));
    assert_eq!(reading("a=NaN|b=1rpm|-"), None);
}

#[tokio::test]
async fn registered_agent_is_rejected_without_waiting_for_eof() {
    use tokio::io::AsyncWriteExt;
    let (reader, mut agent) = tokio::io::duplex(64);
    agent.write_all(b"16").await.unwrap();
    // Keep the agent open, as it would be while waiting for ClientHello.
    assert!(timeout(Duration::from_secs(1), read_plain(reader))
        .await
        .unwrap()
        .is_none());
    let mut request = [0; 1];
    assert_eq!(agent.read(&mut request).await.unwrap(), 0);
}

#[tokio::test]
async fn plain_prefix_is_preserved_and_size_is_bounded() {
    use tokio::io::AsyncWriteExt;
    let body = b"<<<check_mk>>>\nHostname: lab-node\n<<<local:sep(0)>>>\n0 \"CPU\" - OK\n";
    let (reader, mut agent) = tokio::io::duplex(128);
    agent.write_all(&body[..1]).await.unwrap();
    agent.write_all(&body[1..]).await.unwrap();
    agent.shutdown().await.unwrap();
    let bytes = read_plain(reader).await.unwrap();
    assert_eq!(bytes.as_slice(), body);
    assert!(parse(std::str::from_utf8(&bytes).unwrap(), "lab-node", 0).is_some());

    let mut oversized = vec![b'x'; MAX_BYTES as usize + 1];
    oversized[..2].copy_from_slice(b"<<");
    let (reader, mut agent) = tokio::io::duplex(4096);
    let send = tokio::spawn(async move {
        agent.write_all(&oversized).await.unwrap();
        agent.shutdown().await.unwrap();
    });
    assert!(read_plain(reader).await.is_none());
    send.await.unwrap();
}
