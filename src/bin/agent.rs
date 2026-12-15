// Shared agent transport. No shell expansion or remote commands.
use rustmon::{
    protocol::{Metric, Snapshot, Unit},
    secret, Report,
};
use std::{
    env,
    io::{Read, Write},
    net::TcpStream,
    thread,
    time::Duration,
};
type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
#[cfg(target_os = "linux")]
#[path = "agent_linux.rs"]
mod platform;
#[cfg(windows)]
#[path = "agent_windows.rs"]
mod platform;
use platform::collect;
mod buffer;
mod plugins;

fn encode(r: Report) -> Result<serde_json::Value> {
    if !r.valid() {
        return Err("invalid report".into());
    }
    match env::var("AGENT_PROTOCOL").as_deref().unwrap_or("2") {
        "1" => Ok(serde_json::to_value(r)?),
        "2" => {
            let mut s = Snapshot::from(r);
            platform::enrich(&mut s)?;
            plugins::enrich(&mut s);
            if !s.valid() {
                return Err("invalid snapshot".into());
            }
            Ok(serde_json::to_value(s)?)
        }
        _ => Err("expected AGENT_PROTOCOL 1 or 2".into()),
    }
}
fn send(addr: &str, key: &str, body: &str, stamp: Option<i64>, replay: bool) -> Result<()> {
    let route = if replay { "replay" } else { "ingest" };
    post(addr, key, body, stamp, route)
}
fn post(addr: &str, key: &str, body: &str, stamp: Option<i64>, route: &str) -> Result<()> {
    let mut extra = String::new();
    if let Some(ms) = stamp {
        extra = format!("X-HW-Sample-Ms: {ms}\r\n");
    }
    use std::net::ToSocketAddrs;
    let mut stream = None;
    for dest in addr.to_socket_addrs()?.take(2) {
        if let Ok(s) = TcpStream::connect_timeout(&dest, Duration::from_secs(4)) {
            stream = Some(s);
            break;
        }
    }
    let mut s = stream.ok_or("server unreachable")?;
    s.set_read_timeout(Some(Duration::from_secs(8)))?;
    s.set_write_timeout(Some(Duration::from_secs(8)))?;
    write!(s,"POST /api/{route} HTTP/1.1\r\nHost: {addr}\r\nAuthorization: Bearer {key}\r\nContent-Type: application/json\r\n{extra}Content-Length: {}\r\nConnection: close\r\n\r\n{body}",body.len())?;
    let mut response = String::new();
    s.take(4096).read_to_string(&mut response)?;
    if !matches!(
        response
            .lines()
            .next()
            .and_then(|line| line.split_whitespace().nth(1)),
        Some("204")
    ) {
        return Err("ingest failed".into());
    }
    Ok(())
}
async fn serve_pull() -> Result<()> {
    use axum::{
        http::{HeaderMap, StatusCode},
        routing::get,
        Json, Router,
    };
    use std::sync::Arc;
    let key = Arc::new(format!("Bearer {}", secret("PULL_TOKEN")));
    let busy = Arc::new(tokio::sync::Semaphore::new(1));
    let router = Router::new().route(
        "/v1/report",
        get(move |h: HeaderMap| {
            let key = key.clone();
            let busy = busy.clone();
            async move {
                if h.get("authorization").and_then(|v| v.to_str().ok()) != Some(key.as_str()) {
                    return Err(StatusCode::UNAUTHORIZED);
                }
                let permit = busy
                    .try_acquire_owned()
                    .map_err(|_| StatusCode::TOO_MANY_REQUESTS)?;
                let r = tokio::task::spawn_blocking(move || {
                    let _permit = permit;
                    collect().and_then(encode).ok()
                })
                .await
                .ok()
                .flatten();
                r.map(Json).ok_or(StatusCode::SERVICE_UNAVAILABLE)
            }
        }),
    );
    let addr = env::var("PULL_BIND").unwrap_or("127.0.0.1:9876".into());
    axum::serve(tokio::net::TcpListener::bind(addr).await?, router).await?;
    Ok(())
}
#[cfg(target_os = "linux")]
fn packages(status: &str) -> Option<Vec<(&str, &str)>> {
    let mut items = Vec::new();
    for record in status.split("\n\n") {
        let field = |key: &str| record.lines().find_map(|line| line.strip_prefix(key));
        if matches!(
            field("Status: "),
            Some("install ok installed" | "hold ok installed")
        ) {
            items.push((field("Package: ")?, field("Version: ")?));
            if items.len() > 4096 {
                return None;
            }
        }
    }
    Some(items)
}

#[cfg(target_os = "linux")]
fn inventory(addr: &str, key: &str) -> Result<()> {
    use std::fs::read_to_string;
    let model = read_to_string("/sys/class/dmi/id/product_name").ok();
    let cpu = read_to_string("/proc/cpuinfo").unwrap_or_default();
    let os = read_to_string("/etc/os-release").unwrap_or_default();
    let mem = read_to_string("/proc/meminfo").unwrap_or_default();
    let memory = mem
        .lines()
        .find_map(|s| s.strip_prefix("MemTotal:"))
        .and_then(|s| s.split_whitespace().next())
        .and_then(|s| s.parse::<i64>().ok());
    let dpkg = read_to_string("/var/lib/dpkg/status").ok();
    let mut data = serde_json::json!({
        "site": env::var("SITE")?, "host": env::var("MONITOR_HOST")?,
        "model": model.as_deref().map(str::trim).filter(|s| !s.is_empty()),
        "cpu": cpu.lines().filter_map(|s| s.split_once(':'))
            .find(|(k, _)| k.trim() == "model name").map(|(_, v)| v.trim()),
        "memory_kib": memory,
        "os": os.lines().find_map(|s| s.strip_prefix("PRETTY_NAME="))
            .map(|s| s.trim_matches('"')),
        "packages": dpkg.as_deref().and_then(packages)
    });
    let mut body = data.to_string();
    if body.len() > 262144 {
        data["packages"] = serde_json::Value::Null;
        body = data.to_string();
    }
    post(addr, key, &body, None, "inventory")
}

#[cfg(all(test, target_os = "linux"))]
#[test]
fn inventory_keeps_installed_packages_only() {
    let sample = "Package: a\nStatus: install ok installed\nVersion: 2\n\nPackage: b\nStatus: deinstall ok config-files";
    assert_eq!(packages(sample), Some(vec![("a", "2")]));
}

fn check_profile(input: impl Read, site: &str, host: &str, revision: i64) -> Result<()> {
    let mut bytes = Vec::new();
    input.take(8193).read_to_end(&mut bytes)?;
    if bytes.len() > 8192 {
        return Err("profile exceeds 8 KiB".into());
    }
    let p: rustmon::bakery::Profile = serde_json::from_slice(&bytes)?;
    if !p.valid() || p.site != site || p.host != host || p.revision != revision {
        return Err("invalid profile or unexpected site, host or revision".into());
    }
    Ok(())
}

#[test]
fn offline_profile_validation() {
    let data = br#"{"version":1,"site":"lab","host":"node","revision":2,
        "interval":30,"mode":"push","plugins":["queue"]}"#;
    assert!(check_profile(&data[..], "lab", "node", 2).is_ok());
    assert!(check_profile(&data[..], "lab", "node", 3).is_err());
    assert!(check_profile(&data[..], "lab", "other", 2).is_err());
    assert!(check_profile(&data[..], "other", "node", 2).is_err());
    let mut padded = data.to_vec();
    padded.resize(8193, b' ');
    assert!(check_profile(&padded[..], "lab", "node", 2).is_err());
}

fn main() -> Result<()> {
    if env::args().any(|arg| arg == "--check-profile") {
        let args: Vec<_> = env::args().collect();
        if args.len() != 5 || args[1] != "--check-profile" {
            return Err("usage: agent --check-profile SITE HOST REVISION < profile.json".into());
        }
        let revision = args[4].parse()?;
        check_profile(std::io::stdin().lock(), &args[2], &args[3], revision)?;
        println!("profile valid");
        return Ok(());
    }
    plugins::init()?;
    platform::validate()?;
    if env::args().any(|arg| arg == "--print-report") {
        println!("{}", serde_json::to_string_pretty(&encode(collect()?)?)?);
        return Ok(());
    }
    let mode = env::var("AGENT_MODE").unwrap_or("push".into());
    match mode.as_str() {
        "pull" => return tokio::runtime::Runtime::new()?.block_on(serve_pull()),
        "push" => {}
        "hybrid" => {
            if env::args().any(|arg| arg == "--once") {
                return Err("hybrid requires continuous operation".into());
            }
            if secret("PULL_TOKEN") == secret("AGENT_TOKEN") {
                return Err("use separate tokens".into());
            }
        }
        _ => return Err("expected AGENT_MODE push, pull or hybrid".into()),
    }
    let addr = env::var("SERVER_ADDR")?;
    if addr.contains(char::is_whitespace) {
        return Err("invalid server".into());
    }
    let key = secret("AGENT_TOKEN");
    let interval = env::var("INTERVAL")
        .unwrap_or("60".into())
        .parse::<u64>()?
        .clamp(5, 120);
    let buffer = buffer::Buffer::load()?;
    if mode == "hybrid" {
        thread::spawn(move || {
            if let Err(e) = push_loop(addr, key, interval, buffer) {
                eprintln!("push: {e}")
            }
        });
        return tokio::runtime::Runtime::new()?.block_on(serve_pull());
    }
    push_loop(addr, key, interval, buffer)
}
fn push_loop(
    addr: String,
    key: String,
    interval: u64,
    buffer: Option<buffer::Buffer>,
) -> Result<()> {
    #[cfg(target_os = "linux")]
    let mut next = std::time::Instant::now();
    #[cfg(target_os = "linux")]
    let enabled = env::var("HW_INVENTORY").as_deref() == Ok("1");
    loop {
        let res = (|| -> Result<()> {
            let body = serde_json::to_string(&encode(collect()?)?)?;
            let Some(q) = &buffer else {
                return send(&addr, &key, &body, None, false);
            };
            let ms = buffer::now()?;
            if let Err(e) = send(&addr, &key, &body, Some(ms), false) {
                q.save(ms, &body)?;
                return Err(e);
            }
            q.drain(|stamp, data| send(&addr, &key, data, Some(stamp), true))
        })();
        #[cfg(target_os = "linux")]
        if res.is_ok() && enabled && std::time::Instant::now() >= next {
            let delay = match inventory(&addr, &key) {
                Ok(()) => 86400,
                Err(_) => {
                    eprintln!("inventory unavailable, retry in one hour");
                    3600
                }
            };
            next = std::time::Instant::now() + Duration::from_secs(delay);
        }
        if env::args().any(|v| v == "--once") {
            return res;
        }
        if let Err(e) = res {
            eprintln!("collector: {e}")
        }
        thread::sleep(Duration::from_secs(interval - 1))
    }
}
