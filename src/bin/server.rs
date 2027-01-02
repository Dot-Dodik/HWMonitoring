use axum::{
    extract::{DefaultBodyLimit, Path, Query, State},
    http::{HeaderMap, StatusCode},
    response::Html,
    routing::{get, post},
    Json, Router,
};
use rustmon::{
    protocol::{Snapshot, WireReport},
    secret,
};
use serde::Deserialize;
use serde_json::Value;
use std::{sync::Arc, time::Duration};
use tokio_postgres::{Client, NoTls};
type Code = StatusCode;
type Result<T> = std::result::Result<T, Code>;
#[path = "../cmkagent.rs"]
mod cmkagent;
#[cfg(unix)]
#[path = "../google_login.rs"]
mod google_login;
#[path = "../ingestion.rs"]
mod ingestion;
#[path = "../layouts.rs"]
mod layouts;
#[path = "../management.rs"]
mod management;
#[cfg(unix)]
#[path = "../receiver_lab.rs"]
mod receiver_lab;
#[path = "../rules.rs"]
mod rules;
#[path = "../snmp.rs"]
mod snmp;
#[cfg(unix)]
#[path = "../totp_login.rs"]
mod totp_login;
struct App {
    #[cfg(unix)]
    enrollment: Option<receiver_lab::EnrollmentSite>,
    directory: Option<identity::Directory>,
    #[cfg(unix)]
    google: Option<google_login::GoogleLogin>,
    #[cfg(unix)]
    totp: Option<rustmon::authentication::totp::TotpStorageKey>,
    pull: management::Pull,
    db: Client,
    writers: ingestion::Writers,
    push_slots: Arc<tokio::sync::Semaphore>,
    search: Option<Client>,
    views: [tokio::sync::OnceCell<tokio_postgres::Statement>; 4],
    agent: String,
    admin: String,
    viewer: Option<String>,
    operator: Option<String>,
}
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Role {
    Viewer,
    Operator,
    Admin,
}

#[path = "../delivery.rs"]
mod delivery;
#[path = "../export.rs"]
mod export;
#[path = "../host_history.rs"]
mod host_history;
#[path = "../identity.rs"]
mod identity;
#[path = "../scoped_export.rs"]
mod scoped_export;
#[path = "../xlsx.rs"]
mod xlsx;
use axum::Extension;
use identity::User;

type Shared = State<Arc<App>>;
fn authorize(h: &HeaderMap, key: &str) -> Result<()> {
    if h.get("authorization")
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.strip_prefix("Bearer "))
        == Some(key)
    {
        Ok(())
    } else {
        Err(Code::UNAUTHORIZED)
    }
}
fn db_err(e: tokio_postgres::Error) -> Code {
    // Database messages and constraint details may contain submitted values.
    let state = e.code().map_or("unavailable", |code| code.code());
    eprintln!("postgres: SQLSTATE {state}");
    Code::SERVICE_UNAVAILABLE
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct InventoryReport {
    site: String,
    host: String,
    model: Option<String>,
    cpu: Option<String>,
    memory_kib: Option<i64>,
    os: Option<String>,
    packages: Option<Vec<(String, String)>>,
}

async fn inventory_push(
    State(a): Shared,
    h: HeaderMap,
    Json(r): Json<InventoryReport>,
) -> Result<Code> {
    authorize(&h, &a.agent)?;
    let valid = |s: &str| !s.trim().is_empty() && s.len() <= 256 && !s.contains(char::is_control);
    let fields = [&r.model, &r.cpu, &r.os];
    let bad_field = |v: &Option<String>| v.as_deref().is_some_and(|s| !valid(s));
    let empty = fields.iter().all(|v| v.is_none());
    if !valid(&r.site)
        || !valid(&r.host)
        || fields.into_iter().any(bad_field)
        || r.memory_kib.is_some_and(|v| v <= 0)
        || r.packages.as_ref().is_some_and(|items| {
            items.len() > 4096 || items.iter().any(|(n, v)| !valid(n) || !valid(v))
        })
        || (empty && r.memory_kib.is_none() && r.packages.is_none())
    {
        return Err(Code::UNPROCESSABLE_ENTITY);
    }
    let data = serde_json::json!({
        "model": r.model, "cpu": r.cpu, "memory_kib": r.memory_kib,
        "os": r.os, "packages": r.packages
    });
    let sql = "INSERT INTO host_inventory(host_id, data)
        SELECT id, $3 FROM monitored_hosts WHERE site=$1 AND host=$2
        AND status='enabled' AND mode IN ('push','hybrid')
        ON CONFLICT(host_id) DO UPDATE SET data=excluded.data, received_at=now()";
    let db = &a.db;
    let saved = db
        .execute(sql, &[&r.site, &r.host, &data])
        .await
        .map_err(db_err)?;
    if saved == 0 {
        return Err(Code::NOT_FOUND);
    }
    Ok(Code::NO_CONTENT)
}

async fn ingest(State(a): Shared, h: HeaderMap, Json(r): Json<WireReport>) -> Result<Code> {
    store_push(a, h, r, false).await
}
async fn replay(State(a): Shared, h: HeaderMap, Json(r): Json<WireReport>) -> Result<Code> {
    store_push(a, h, r, true).await
}
async fn store_push(a: Arc<App>, h: HeaderMap, r: WireReport, replay: bool) -> Result<Code> {
    authorize(&h, &a.agent)?;
    let stamp = if let Some(v) = h.get("x-hw-sample-ms") {
        let ms = v
            .to_str()
            .ok()
            .and_then(|s| s.parse::<i64>().ok())
            .ok_or(Code::BAD_REQUEST)?;
        let now = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_err(|_| Code::SERVICE_UNAVAILABLE)?
            .as_millis() as i64;
        if ms < now - 86_400_000 || ms > now + 60_000 || (!replay && ms < now - 180_000) {
            return Err(Code::BAD_REQUEST);
        }
        Some(ms)
    } else if replay {
        return Err(Code::BAD_REQUEST);
    } else {
        None
    };
    let report = r.normalize().ok_or(Code::BAD_REQUEST)?;
    let permit = a
        .push_slots
        .clone()
        .try_acquire_owned()
        .map_err(|_| Code::TOO_MANY_REQUESTS)?;
    // A disconnected HTTP client must not free a slot while its SQL is still queued.
    tokio::spawn(async move {
        let _permit = permit;
        management::store(&a, report, None, stamp, replay).await
    })
    .await
    .map_err(|_| Code::INTERNAL_SERVER_ERROR)?
}
#[derive(Default, Deserialize)]
#[serde(default)]
struct Filter {
    noc: bool,
    site: String,
    status: String,
    q: String,
    page: u32,
}
async fn dashboard(
    State(a): Shared,
    Extension(user): Extension<User>,
    Query(f): Query<Filter>,
) -> Result<Json<Value>> {
    let role = user.require(Role::Viewer)?;
    let offset = i64::from(f.page) * 50;
    let sql = if f.noc {
        include_str!("../noc.sql")
    } else {
        include_str!("../dashboard.sql")
    };
    // Keep text searches off the overview connection. Each connection owns
    // separate dashboard and NOC statements, with no cached monitoring data.
    let search = !f.q.is_empty();
    let db = if search {
        a.search.as_ref().unwrap_or(&a.db)
    } else {
        &a.db
    };
    let slot = usize::from(f.noc) + 2 * usize::from(search);
    let query = a.views[slot]
        .get_or_try_init(|| db.prepare(sql))
        .await
        .map_err(db_err)?;
    let args: &[&(dyn tokio_postgres::types::ToSql + Sync)] = &[&f.site, &f.status, &f.q, &offset];
    let row = db.query_one(query, args).await.map_err(db_err)?;
    let mut data: Value = row.get(0);
    data["actor"] = Value::from(user.actor);
    data["role"] = Value::from(role);
    Ok(Json(data))
}
static READERS: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(2);

async fn comparison(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Query(period): Query<export::Period>,
) -> Result<Json<Value>> {
    user.require(Role::Viewer)?;
    let (span, seconds) = period.window()?;
    let _permit = READERS.try_acquire().map_err(|_| Code::TOO_MANY_REQUESTS)?;
    let sql = include_str!("../comparison.sql");
    let db = &a.db;
    let rows = db
        .query(sql, &[&id, &span, &seconds])
        .await
        .map_err(db_err)?;
    let unit: &str = rows.first().ok_or(Code::NOT_FOUND)?.get(0);
    let mut previous = Vec::with_capacity(rows.len() / 2);
    let mut current = Vec::with_capacity(rows.len() / 2);
    for row in &rows {
        let point = serde_json::json!({
            "ts": row.get::<_, &str>(2),
            "value": row.get::<_, Option<f64>>(3),
            "low": row.get::<_, Option<f64>>(4),
            "high": row.get::<_, Option<f64>>(5),
            "samples": row.get::<_, i64>(6)
        });
        if row.get::<_, bool>(1) {
            previous.push(point);
        } else {
            current.push(point);
        }
    }
    Ok(Json(serde_json::json!({
        "unit": unit, "seconds": seconds, "span": span,
        "current": current, "previous": previous
    })))
}

async fn series(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Query(period): Query<export::Period>,
) -> Result<Json<Value>> {
    user.require(Role::Viewer)?;
    let (span, seconds) = period.window()?;
    let _permit = READERS.try_acquire().map_err(|_| Code::TOO_MANY_REQUESTS)?;
    let sql = include_str!("../export.sql");
    let db = &a.db;
    let rows = db
        .query(sql, &[&id, &span, &seconds])
        .await
        .map_err(db_err)?;
    let first = rows.first().ok_or(Code::NOT_FOUND)?;
    let unit: &str = first.get(3);
    let mut points = Vec::with_capacity(rows.len());
    for row in &rows {
        let utc: &str = row.get(4);
        let mean: Option<f64> = row.get(5);
        let low: Option<f64> = row.get(6);
        let high: Option<f64> = row.get(7);
        points.push(serde_json::json!({
            "ts": format!("{}Z", utc.replace(' ', "T")),
            "value": mean, "low": low, "high": high
        }));
    }
    Ok(Json(serde_json::json!({
        "unit": unit, "seconds": seconds, "points": points
    })))
}

async fn detail(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
) -> Result<Json<Value>> {
    user.require(Role::Viewer)?;
    let row =
        a.db.query_opt(include_str!("../detail.sql"), &[&id])
            .await
            .map_err(db_err)?
            .ok_or(Code::NOT_FOUND)?;
    Ok(Json(row.get(0)))
}
#[derive(Deserialize)]
struct Ack {
    note: String,
    changed: String,
}
async fn ack(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Json(v): Json<Ack>,
) -> Result<Code> {
    user.require(Role::Operator)?;
    if v.note.len() > 500 || v.changed.len() > 64 {
        return Err(Code::BAD_REQUEST);
    }
    let count=a.db.execute("UPDATE checks SET ack=$2 WHERE id=$1 AND state<>'OK' AND changed=$3::text::timestamptz",&[&id,&v.note.trim(),&v.changed]).await.map_err(db_err)?;
    if count == 0 {
        return Err(Code::CONFLICT);
    }
    Ok(Code::NO_CONTENT)
}
#[derive(Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
struct BulkTarget {
    id: i64,
    changed: String,
    revision: i64,
}

#[derive(Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
struct BulkRequest {
    request_id: String,
    action: String,
    note: String,
    minutes: i32,
    start: i64,
    targets: Vec<BulkTarget>,
}

async fn bulk(
    State(a): Shared,
    Extension(user): Extension<User>,
    Json(mut payload): Json<BulkRequest>,
) -> Result<Json<Value>> {
    user.require(Role::Operator)?;
    let mut ids = std::collections::HashSet::new();
    let valid_time = if payload.action == "downtime" {
        (1..=10080).contains(&payload.minutes) && payload.start >= 0
    } else {
        payload.minutes == 0 && payload.start == 0
    };
    payload.note = payload.note.trim().to_owned();
    if !matches!(payload.action.as_str(), "ack" | "downtime" | "cancel")
        || !valid_time
        || !(1..=50).contains(&payload.targets.len())
        || !(16..=64).contains(&payload.request_id.len())
        || !payload.request_id.bytes().all(|b| b.is_ascii_hexdigit())
        || payload.note.is_empty()
        || payload.note.len() > 500
        || payload.note.contains(char::is_control)
    {
        return Err(Code::BAD_REQUEST);
    }
    for target in &payload.targets {
        if target.id <= 0 || target.changed.len() > 64 || !ids.insert(target.id) {
            return Err(Code::BAD_REQUEST);
        }
    }
    let body = serde_json::to_value(payload).map_err(|_| Code::BAD_REQUEST)?;
    let sql = "SELECT apply_bulk($1,$2)";
    let db = &a.db;
    let row = db
        .query_one(sql, &[&user.actor, &body])
        .await
        .map_err(db_err)?;
    let result: Option<Value> = row.get(0);
    result.map(Json).ok_or(Code::CONFLICT)
}

async fn bulk_history(State(a): Shared, Extension(user): Extension<User>) -> Result<Json<Value>> {
    user.require(Role::Admin)?;
    let sql = "SELECT coalesce(jsonb_agg(t ORDER BY created DESC),'[]') FROM
        (SELECT actor,created,payload->>'action' AS action,payload->>'note' AS note,outcome
        FROM bulk_actions ORDER BY created DESC LIMIT 100)t";
    let row = a.db.query_one(sql, &[]).await.map_err(db_err)?;
    Ok(Json(row.get(0)))
}

async fn health(State(a): Shared) -> Result<Code> {
    let writable: bool =
        a.db.query_one(
            "SELECT NOT pg_is_in_recovery() AND current_setting('transaction_read_only') = 'off'",
            &[],
        )
        .await
        .map_err(db_err)?
        .get(0);
    if !writable {
        return Err(Code::SERVICE_UNAVAILABLE);
    }
    Ok(Code::OK)
}
// A draft describes a single branch of the proposed folder tree.
// The path is structural: no arbitrary parent pointers or cross-site moves.
#[derive(Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
struct DraftLayer {
    name: String,
    tags: std::collections::BTreeMap<String, String>,
    attributes: std::collections::BTreeMap<String, String>,
}

#[derive(Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
struct DraftTarget {
    id: i64,
    revision: i64,
}

#[derive(Deserialize, serde::Serialize)]
#[serde(deny_unknown_fields)]
struct FolderDraft {
    site: String,
    targets: Vec<DraftTarget>,
    folders: Vec<DraftLayer>,
    overrides: DraftLayer,
}

fn folder_threshold(raw: &str, unit: &str) -> Result<[f64; 2]> {
    let (warn, crit) = raw.split_once('/').ok_or(Code::BAD_REQUEST)?;
    let warn: f64 = warn.trim().parse().map_err(|_| Code::BAD_REQUEST)?;
    let crit: f64 = crit.trim().parse().map_err(|_| Code::BAD_REQUEST)?;
    if !rules::valid_limits(unit, Some(warn), Some(crit)) {
        return Err(Code::BAD_REQUEST);
    }
    Ok([warn, crit])
}

// Local check names are display names. Keep comma and equals reserved for the
// folder editor's name=value list, and preserve exact case and inner spaces.
fn valid_local_folder_key(key: &str) -> bool {
    key.len() <= 100
        && key.strip_prefix("hw.local.").is_some_and(|name| {
            !name.is_empty()
                && name.trim() == name
                && !name
                    .chars()
                    .any(|c| c.is_control() || matches!(c, ',' | '='))
        })
}

fn metric_limits(value: &str) -> Result<Value> {
    let (unit, limits) = value.split_once('/').ok_or(Code::BAD_REQUEST)?;
    let [warn, crit] = folder_threshold(limits, unit)?;
    Ok(serde_json::json!([warn, crit, unit]))
}

fn schedule_minute(raw: &str) -> Result<u32> {
    let (hour, minute) = raw.split_once(':').ok_or(Code::BAD_REQUEST)?;
    let valid = |part: &str| part.len() == 2 && part.bytes().all(|b| b.is_ascii_digit());
    if !valid(hour) || !valid(minute) {
        return Err(Code::BAD_REQUEST);
    }
    let hour: u32 = hour.parse().map_err(|_| Code::BAD_REQUEST)?;
    let minute: u32 = minute.parse().map_err(|_| Code::BAD_REQUEST)?;
    if hour > 24 || minute > 59 || (hour == 24 && minute != 0) {
        return Err(Code::BAD_REQUEST);
    }
    Ok(hour * 60 + minute)
}

#[derive(serde::Serialize)]
struct ServiceWindow {
    first_day: u32,
    last_day: u32,
    opens: u32,
    closes: u32,
}

fn service_window(raw: &str) -> Result<(ServiceWindow, String)> {
    let parts: Vec<_> = raw.split('/').collect();
    let [days, opening, closing] = parts.as_slice() else {
        return Err(Code::BAD_REQUEST);
    };
    let (first, last) = days.split_once('-').ok_or(Code::BAD_REQUEST)?;
    if first.len() != 1 || last.len() != 1 {
        return Err(Code::BAD_REQUEST);
    }
    let first_day: u32 = first.parse().map_err(|_| Code::BAD_REQUEST)?;
    let last_day: u32 = last.parse().map_err(|_| Code::BAD_REQUEST)?;
    let opens = schedule_minute(opening)?;
    let closes = schedule_minute(closing)?;
    if first_day == 0 || last_day > 7 || first_day > last_day || opens >= closes {
        return Err(Code::BAD_REQUEST);
    }
    let window = ServiceWindow {
        first_day,
        last_day,
        opens,
        closes,
    };
    let label = format!("Hari ISO {first_day}–{last_day} {opening}–{closing}");
    Ok((window, label))
}

fn service_schedule(raw: &str, source: &str) -> Result<Value> {
    use serde_json::json;

    let shifts: Vec<_> = raw.split('+').collect();
    if shifts.len() > 4 {
        return Err(Code::BAD_REQUEST);
    }
    let (windows, labels): (Vec<_>, Vec<_>) = shifts
        .into_iter()
        .map(service_window)
        .collect::<Result<Vec<_>>>()?
        .into_iter()
        .unzip();
    for (i, window) in windows.iter().enumerate() {
        if windows[..i].iter().any(|other| {
            window.first_day <= other.last_day
                && other.first_day <= window.last_day
                && window.opens < other.closes
                && other.opens < window.closes
        }) {
            return Err(Code::BAD_REQUEST);
        }
    }
    let mut schedule = match windows.as_slice() {
        [window] => serde_json::to_value(window).map_err(|_| Code::BAD_REQUEST)?,
        _ => json!({"windows": windows}),
    };
    schedule["label"] = json!(labels.join(" + "));
    schedule["source"] = json!(source);
    Ok(schedule)
}

fn iso_date(raw: &str) -> Result<time::Date> {
    let mut parts = raw.split('-');
    let (Some(year), Some(month), Some(day), None) =
        (parts.next(), parts.next(), parts.next(), parts.next())
    else {
        return Err(Code::BAD_REQUEST);
    };
    let valid = |part: &str, len| part.len() == len && part.bytes().all(|b| b.is_ascii_digit());
    if !valid(year, 4) || !valid(month, 2) || !valid(day, 2) {
        return Err(Code::BAD_REQUEST);
    }
    let year: i32 = year.parse().map_err(|_| Code::BAD_REQUEST)?;
    let month: u8 = month.parse().map_err(|_| Code::BAD_REQUEST)?;
    let day: u8 = day.parse().map_err(|_| Code::BAD_REQUEST)?;
    let month = time::Month::try_from(month).map_err(|_| Code::BAD_REQUEST)?;
    if year == 0 {
        return Err(Code::BAD_REQUEST);
    }
    time::Date::from_calendar_date(year, month, day).map_err(|_| Code::BAD_REQUEST)
}

fn service_excluded_dates(raw: &str, source: &str) -> Result<Value> {
    let mut dates = std::collections::BTreeSet::new();
    if raw != "none" {
        for date in raw.split('+') {
            iso_date(date)?;
            if !dates.insert(date) || dates.len() > 12 {
                return Err(Code::BAD_REQUEST);
            }
        }
    }
    Ok(serde_json::json!({"dates": dates, "source": source}))
}

fn resolve_folder(draft: &FolderDraft) -> Result<Value> {
    use serde_json::json;

    if !rustmon::valid_id(&draft.site)
        || !(1..=50).contains(&draft.targets.len())
        || !(1..=8).contains(&draft.folders.len())
        || !draft.overrides.name.is_empty()
    {
        return Err(Code::BAD_REQUEST);
    }
    let mut path = String::new();
    let mut effective = json!({"tags": {}, "attributes": {}});
    let mut thresholds = json!({});
    let mut service_hours = None;
    let mut excluded_dates = None;
    let layers = draft.folders.iter().chain([&draft.overrides]);
    for (depth, layer) in layers.enumerate() {
        let source = if depth == draft.folders.len() {
            "host"
        } else {
            if !rustmon::valid_id(&layer.name) || matches!(layer.name.as_str(), "." | "..") {
                return Err(Code::BAD_REQUEST);
            }
            path.push('/');
            path.push_str(&layer.name);
            path.as_str()
        };
        for (kind, entries) in [("tags", &layer.tags), ("attributes", &layer.attributes)] {
            if entries.len() > 16 {
                return Err(Code::BAD_REQUEST);
            }
            for (key, value) in entries {
                let valid_key = if kind == "attributes" && key.starts_with("hw.local.") {
                    valid_local_folder_key(key)
                } else {
                    rustmon::valid_id(key)
                };
                if !valid_key
                    || value.trim().is_empty()
                    || value.len() > 160
                    || value.chars().any(char::is_control)
                {
                    return Err(Code::BAD_REQUEST);
                }
                if kind == "attributes" {
                    let service = match key.as_str() {
                        "hw.cpu_pct" => Some("CPU"),
                        "hw.memory_pct" => Some("Memory"),
                        "hw.disk_pct" => Some("Filesystem /"),
                        _ => None,
                    };
                    if key == "hw.service_hours" {
                        service_hours = Some(service_schedule(value, source)?);
                    } else if key == "hw.service_excluded_dates" {
                        excluded_dates = Some(service_excluded_dates(value, source)?);
                    }
                    if let Some(name) = service {
                        let [warn, crit] = folder_threshold(value, "%")?;
                        if warn >= crit {
                            return Err(Code::BAD_REQUEST);
                        }
                        thresholds[name] = json!([warn, crit]);
                    } else if let Some(name) = key.strip_prefix("hw.metric.") {
                        if !rustmon::valid_id(name) || matches!(name, "CPU" | "Memory") {
                            return Err(Code::BAD_REQUEST);
                        }
                        thresholds[name] = metric_limits(value)?;
                    } else if let Some(name) = key.strip_prefix("hw.local.") {
                        thresholds[format!("local:{name}")] = metric_limits(value)?;
                    }
                }
                effective[kind][key.as_str()] = json!({"value": value, "source": source});
            }
        }
    }
    let mut resolved = json!({
        "path": path,
        "effective": effective,
        "thresholds": thresholds
    });
    if let Some(hours) = service_hours {
        resolved["service_hours"] = hours;
    }
    if let Some(exclusions) = excluded_dates {
        resolved["service_excluded_dates"] = exclusions;
    }
    Ok(resolved)
}

async fn folder_preview(
    State(a): Shared,
    Extension(user): Extension<User>,
    Json(draft): Json<FolderDraft>,
) -> Result<Json<Value>> {
    user.require(Role::Admin)?;
    let mut preview = resolve_folder(&draft)?;
    let mut revisions = std::collections::BTreeMap::new();
    for target in draft.targets {
        if target.id <= 0 || target.revision <= 0 {
            return Err(Code::BAD_REQUEST);
        }
        if revisions.insert(target.id, target.revision).is_some() {
            return Err(Code::BAD_REQUEST);
        }
    }
    let ids: Vec<i64> = revisions.keys().copied().collect();
    let rows =
        a.db.query(
            "SELECT id,host,revision FROM monitored_hosts
             WHERE site=$1 AND id=ANY($2::bigint[]) ORDER BY host",
            &[&draft.site, &ids],
        )
        .await
        .map_err(db_err)?;
    if rows.len() != ids.len() {
        return Err(Code::CONFLICT);
    }
    let mut hosts = Vec::new();
    for row in rows {
        let id: i64 = row.get(0);
        let host: String = row.get(1);
        let revision: i64 = row.get(2);
        if revision != revisions[&id] {
            return Err(Code::CONFLICT);
        }
        hosts.push(serde_json::json!({"id":id,"host":host,"revision":revision}));
    }
    preview["site"] = Value::String(draft.site);
    preview["hosts"] = Value::Array(hosts);
    Ok(Json(preview))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct FolderStorage {
    site: String,
    targets: Vec<DraftTarget>,
    save: Option<FolderDraft>,
    #[serde(default)]
    activate: bool,
    revision: Option<i64>,
}

async fn folder_storage(
    State(a): Shared,
    Extension(user): Extension<User>,
    Json(request): Json<FolderStorage>,
) -> Result<Json<Value>> {
    user.require(Role::Admin)?;
    let site = request.site;
    if !rustmon::valid_id(&site) || !(1..=50).contains(&request.targets.len()) {
        return Err(Code::BAD_REQUEST);
    }
    let mut targets = std::collections::BTreeMap::new();
    for target in request.targets {
        if target.id <= 0 || target.revision <= 0 {
            return Err(Code::BAD_REQUEST);
        }
        if targets.insert(target.id, target.revision).is_some() {
            return Err(Code::BAD_REQUEST);
        }
    }
    let ids: Vec<i64> = targets.keys().copied().collect();
    let versions: Vec<i64> = targets.values().copied().collect();
    let revision = request.revision;
    let body = match request.save {
        Some(draft) => {
            let resolved = resolve_folder(&draft)?;
            if draft.site != site
                || revision.is_none_or(|v| v < 0)
                || draft.targets.len() != targets.len()
            {
                return Err(Code::BAD_REQUEST);
            }
            for item in &draft.targets {
                if targets.remove(&item.id) != Some(item.revision) {
                    return Err(Code::CONFLICT);
                }
            }
            let value = serde_json::to_value(draft).map_err(|_| Code::BAD_REQUEST)?;
            if request.activate {
                Some(serde_json::json!({"draft":value,"resolved":resolved}))
            } else {
                Some(value)
            }
        }
        None if revision.is_none() && !request.activate => None,
        None => return Err(Code::BAD_REQUEST),
    };
    let sql = if request.activate {
        "SELECT apply_folder_draft($1,$2,$3,$4,$5,$6)"
    } else {
        include_str!("../folder-storage.sql")
    };
    let params: &[&(dyn tokio_postgres::types::ToSql + Sync)] =
        &[&user.actor, &site, &ids, &versions, &body, &revision];
    let row = a.db.query_opt(sql, params).await.map_err(db_err)?;
    let result: Option<Value> = row.ok_or(Code::CONFLICT)?.get(0);
    Ok(Json(result.ok_or(Code::CONFLICT)?))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct TreeRequest {
    site: String,
    #[serde(default)]
    source: Vec<String>,
    #[serde(default)]
    destination: Vec<String>,
    expected: Option<Value>,
}

async fn folder_tree(
    State(a): Shared,
    Extension(user): Extension<User>,
    Json(request): Json<TreeRequest>,
) -> Result<Json<Value>> {
    user.require(Role::Admin)?;
    let TreeRequest {
        site,
        source,
        destination,
        expected,
    } = request;
    if !rustmon::valid_id(&site) {
        return Err(Code::BAD_REQUEST);
    }
    if expected.is_some() {
        let invalid = |s: &String| !rustmon::valid_id(s) || s == "." || s == "..";
        for path in [&source, &destination] {
            if !(1..=8).contains(&path.len()) || path.iter().any(invalid) {
                return Err(Code::BAD_REQUEST);
            }
        }
        if destination.starts_with(&source) {
            return Err(Code::CONFLICT);
        }
    } else if !source.is_empty() || !destination.is_empty() {
        return Err(Code::BAD_REQUEST);
    }
    let params: &[&(dyn tokio_postgres::types::ToSql + Sync)] =
        &[&user.actor, &site, &source, &destination, &expected];
    let sql = "SELECT edit_folder_tree($1,$2,$3,$4,$5)";
    let row = a.db.query_one(sql, params).await.map_err(db_err)?;
    let result: Option<Value> = row.get(0);
    Ok(Json(result.ok_or(Code::CONFLICT)?))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ActiveFolderFilter {
    site: String,
    #[serde(default)]
    after: String,
}

async fn active_folders(
    State(a): Shared,
    Extension(user): Extension<User>,
    Query(filter): Query<ActiveFolderFilter>,
) -> Result<Json<Value>> {
    user.require(Role::Admin)?;
    let valid_cursor = match filter.after.strip_prefix('/') {
        Some(path) => {
            let parts: Vec<_> = path.split('/').collect();
            (1..=8).contains(&parts.len())
                && parts
                    .iter()
                    .all(|name| rustmon::valid_id(name) && !matches!(*name, "." | ".."))
        }
        None => filter.after.is_empty(),
    };
    if !rustmon::valid_id(&filter.site) || !valid_cursor {
        return Err(Code::BAD_REQUEST);
    }
    let row =
        a.db.query_one(
            include_str!("../folder-active.sql"),
            &[&filter.site, &filter.after],
        )
        .await
        .map_err(db_err)?;
    Ok(Json(row.get(0)))
}

#[cfg(unix)]
fn provision_pull_lab_pki() -> std::io::Result<()> {
    use rustmon::agent_pki::{issue_local, provision, LocalRole};
    use std::{fs, io, net::Ipv4Addr, os::unix::fs::MetadataExt, path::PathBuf};

    let invalid = || io::Error::new(io::ErrorKind::InvalidInput, "invalid lab PKI arguments");
    let mut args = std::env::args_os().skip(2);
    let root = PathBuf::from(args.next().ok_or_else(invalid)?);
    let receiver = args.next().ok_or_else(invalid)?;
    let ip: Ipv4Addr = receiver
        .to_str()
        .ok_or_else(invalid)?
        .parse()
        .map_err(|_| invalid())?;
    let site = args.next().unwrap_or_else(|| "lab".into());
    let site = site.into_string().map_err(|_| invalid())?;
    if !rustmon::valid_id(&site) || matches!(site.as_str(), "." | "..") {
        return Err(invalid());
    }
    if args.next().is_some() || !root.is_absolute() || !ip.is_private() {
        return Err(invalid());
    }
    let meta = fs::symlink_metadata(&root)?;
    if !meta.is_dir() || meta.mode() & 0o7777 != 0o700 || fs::read_dir(&root)?.next().is_some() {
        return Err(invalid());
    }
    let ca = root.join("ca");
    let pin = provision(&ca, &site)?;
    let poller = issue_local(&ca, &root.join("poller"), &site, pin, LocalRole::Poller)?;
    let receiver = issue_local(
        &ca,
        &root.join("receiver"),
        &site,
        pin,
        LocalRole::Receiver(&ip.to_string()),
    )?;
    for (name, value) in [
        ("LAB_CA_PIN", pin),
        ("LAB_POLLER_PIN", poller),
        ("LAB_RECEIVER_PIN", receiver),
    ] {
        println!("{name}={}", data_encoding::HEXLOWER.encode(&value));
    }
    Ok(())
}

#[tokio::main]
async fn main() {
    if std::env::args_os().nth(1).as_deref() == Some(std::ffi::OsStr::new("provision-pull-lab-pki"))
    {
        #[cfg(unix)]
        if provision_pull_lab_pki().is_ok() {
            return;
        }
        eprintln!("Lab PKI: use an empty absolute directory (0700) and a private IPv4 receiver");
        std::process::exit(1);
    }
    let role = std::env::var("POLL_ROLE").unwrap_or("embedded".into());
    assert!(
        matches!(role.as_str(), "embedded" | "central" | "worker"),
        "invalid POLL_ROLE"
    );
    let name = std::env::var("WORKER_ID").unwrap_or_else(|_| {
        assert_ne!(role, "worker", "set WORKER_ID for standalone pollers");
        "embedded".into()
    });
    assert!(rustmon::valid_id(&name), "invalid WORKER_ID");
    let (admin, agent) = if role == "worker" {
        (String::new(), String::new())
    } else {
        let admin = secret("ADMIN_TOKEN");
        let agent = secret("AGENT_TOKEN");
        assert!(admin != agent, "separate keys required");
        (admin, agent)
    };
    #[cfg(unix)]
    let receiver = receiver_lab::LabConfig::load(&role);
    #[cfg(not(unix))]
    assert!(
        std::env::var_os("HWMON_AGENT_RECEIVER_LAB").is_none(),
        "agent receiver lab requires Unix"
    );
    let mut db = ingestion::connect().await;
    if role != "worker" {
        // Never repeat DDL while another replica is preparing queries.
        // Increment the revision when changing schema.sql.
        let tx = db.transaction().await.expect("migration transaction");
        tx.batch_execute(
            "SELECT pg_advisory_xact_lock(78462001);
            CREATE TABLE IF NOT EXISTS rustmon_migrations(revision integer PRIMARY KEY)",
        )
        .await
        .expect("migration lock");
        if tx
            .execute(
                "INSERT INTO rustmon_migrations VALUES (18) ON CONFLICT DO NOTHING",
                &[],
            )
            .await
            .expect("migration revision")
            == 1
        {
            tx.batch_execute(include_str!("../schema.sql"))
                .await
                .expect("schema");
        }
        tx.batch_execute(
            "CREATE TABLE IF NOT EXISTS host_inventory(
                host_id bigint PRIMARY KEY REFERENCES monitored_hosts(id) ON DELETE CASCADE,
                received_at timestamptz NOT NULL DEFAULT now(),
                data jsonb NOT NULL
            );
            INSERT INTO rustmon_migrations VALUES (19) ON CONFLICT DO NOTHING;",
        )
        .await
        .expect("inventory migration");
        let revision = "INSERT INTO rustmon_migrations VALUES (20) ON CONFLICT DO NOTHING";
        if tx.execute(revision, &[]).await.expect("bulk migration") == 1 {
            tx.batch_execute(include_str!("../bulk.sql"))
                .await
                .expect("bulk schema");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (21) ON CONFLICT DO NOTHING";
        if tx.execute(revision, &[]).await.expect("host migration") == 1 {
            tx.batch_execute(include_str!("../host-config.sql"))
                .await
                .expect("host revision history");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (22) ON CONFLICT DO NOTHING";
        if tx.execute(revision, &[]).await.expect("cmkagent migration") == 1 {
            tx.batch_execute(
                "ALTER TABLE checks ADD COLUMN IF NOT EXISTS agent_output text,
                 ADD COLUMN IF NOT EXISTS agent_perfdata text",
            )
            .await
            .expect("cmkagent service output");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (23) ON CONFLICT DO NOTHING";
        if tx.execute(revision, &[]).await.expect("admin migration") == 1 {
            tx.batch_execute(
                "CREATE TABLE local_admin (
                    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
                    salt bytea NOT NULL CHECK (octet_length(salt) = 16),
                    verifier bytea NOT NULL CHECK (octet_length(verifier) = 32)
                )",
            )
            .await
            .expect("local admin");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (24) ON CONFLICT DO NOTHING";
        if tx.execute(revision, &[]).await.expect("host migration") == 1 {
            tx.batch_execute(host_history::MIGRATION)
                .await
                .expect("host observation history");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (25) ON CONFLICT DO NOTHING";
        if tx.execute(revision, &[]).await.expect("rule migration") == 1 {
            tx.batch_execute(rules::MIGRATION)
                .await
                .expect("rule history");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (26) ON CONFLICT DO NOTHING";
        if tx.execute(revision, &[]).await.expect("layout migration") == 1 {
            tx.batch_execute(layouts::MIGRATION)
                .await
                .expect("dashboard layouts");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (27) ON CONFLICT DO NOTHING";
        if tx.execute(revision, &[]).await.expect("SLA migration") == 1 {
            tx.batch_execute(include_str!("../maintenance.sql"))
                .await
                .expect("service maintenance history");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (28) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("agent registry migration")
            == 1
        {
            tx.batch_execute(include_str!("../agent-enrollment.sql"))
                .await
                .expect("agent enrollment registry");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (29) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("agent rotation migration")
            == 1
        {
            tx.batch_execute(include_str!("../agent-rotation.sql"))
                .await
                .expect("agent leaf rotation");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (30) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("agent revocation migration")
            == 1
        {
            tx.batch_execute(include_str!("../agent-revocation.sql"))
                .await
                .expect("agent leaf revocation");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (31) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("agent recovery migration")
            == 1
        {
            tx.batch_execute(include_str!("../agent-recovery.sql"))
                .await
                .expect("agent identity recovery");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (32) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("authentication policy migration")
            == 1
        {
            tx.batch_execute(include_str!("../authentication-policy.sql"))
                .await
                .expect("authentication policy");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (33) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("OIDC attempt migration")
            == 1
        {
            tx.batch_execute(include_str!("../oidc-attempt.sql"))
                .await
                .expect("OIDC attempt state");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (34) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("Google identity migration")
            == 1
        {
            tx.batch_execute(include_str!("../google-identity.sql"))
                .await
                .expect("Google identity allowlist");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (35) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("Google session migration")
            == 1
        {
            tx.batch_execute(include_str!("../google-session.sql"))
                .await
                .expect("Google login grants and sessions");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (36) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("TOTP factor migration")
            == 1
        {
            tx.batch_execute(include_str!("../totp-factor.sql"))
                .await
                .expect("TOTP factor and recovery storage");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (37) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("TOTP enrollment migration")
            == 1
        {
            tx.batch_execute(include_str!("../totp-enrollment.sql"))
                .await
                .expect("TOTP enrollment requests");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (38) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("TOTP login migration")
            == 1
        {
            tx.batch_execute(include_str!("../totp-session.sql"))
                .await
                .expect("local and LDAP session policy");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (39) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("Google second-factor migration")
            == 1
        {
            tx.batch_execute(include_str!("../google-totp.sql"))
                .await
                .expect("Google TOTP session verification");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (40) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("authentication policy change migration")
            == 1
        {
            tx.batch_execute(include_str!("../auth-policy-change.sql"))
                .await
                .expect("reauthenticated authentication policy changes");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (41) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("Google identity management migration")
            == 1
        {
            tx.batch_execute(include_str!("../google-identity-management.sql"))
                .await
                .expect("Google identity revision and Admin allowlist");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (42) ON CONFLICT DO NOTHING";
        if tx.execute(revision, &[]).await.expect("folder migration") == 1 {
            tx.batch_execute(include_str!("../folder-drafts.sql"))
                .await
                .expect("folder drafts");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (43) ON CONFLICT DO NOTHING";
        if tx.execute(revision, &[]).await.expect("tree migration") == 1 {
            tx.batch_execute(include_str!("../folder-tree.sql"))
                .await
                .expect("folder tree");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (44) ON CONFLICT DO NOTHING";
        if tx.execute(revision, &[]).await.expect("folder history") == 1 {
            tx.batch_execute(include_str!("../folder-history.sql"))
                .await
                .expect("folder activation history");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (45) ON CONFLICT DO NOTHING";
        if tx.execute(revision, &[]).await.expect("folder rules") == 1 {
            tx.batch_execute("ALTER TABLE monitored_hosts ADD COLUMN folder_thresholds jsonb")
                .await
                .expect("materialize active folder thresholds");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (46) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("layout sharing migration")
            == 1
        {
            tx.batch_execute(layouts::SHARING_MIGRATION)
                .await
                .expect("layout readers");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (47) ON CONFLICT DO NOTHING";
        if tx.execute(revision, &[]).await.expect("folder conflicts") == 1 {
            tx.batch_execute(include_str!("../folder-activate.sql"))
                .await
                .expect("folder activation guard");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (48) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("pull endpoint migration")
            == 1
        {
            tx.batch_execute(include_str!("../pull-endpoint.sql"))
                .await
                .expect("validated pull endpoint storage");
        }
        let revision = "INSERT INTO rustmon_migrations VALUES (49) ON CONFLICT DO NOTHING";
        if tx
            .execute(revision, &[])
            .await
            .expect("dynamic pull migration")
            == 1
        {
            tx.batch_execute(include_str!("../dynamic-pull.sql"))
                .await
                .expect("authorized dynamic lab pull");
        }
        tx.commit().await.expect("commit migration");
    }
    let pull = management::Pull::load();
    if role != "worker" {
        pull.verify_separation(&agent, &admin);
    } else {
        assert!(
            !std::env::var("PULL_TARGETS")
                .unwrap_or_default()
                .trim()
                .is_empty()
                || !pull.dynamic_policy().2.is_empty(),
            "worker requires targets"
        );
    }
    let optional = |name: &str| {
        if role == "worker" || std::env::var_os(name).is_none_or(|v| v.is_empty()) {
            return None;
        }
        let key = secret(name);
        assert!(key != admin && key != agent, "duplicate role key");
        pull.verify_separation(&agent, &key);
        Some(key)
    };
    let viewer = optional("VIEWER_TOKEN");
    let operator = optional("OPERATOR_TOKEN");
    assert!(viewer.is_none() || viewer != operator, "duplicate role key");
    let limit = std::env::var("MAX_PENDING_PUSH")
        .unwrap_or_else(|_| "64".into())
        .parse::<usize>()
        .expect("MAX_PENDING_PUSH must be numeric");
    assert!((1..=1024).contains(&limit), "invalid MAX_PENDING_PUSH");
    let a = Arc::new(App {
        #[cfg(unix)]
        enrollment: receiver
            .as_ref()
            .map(receiver_lab::LabConfig::enrollment_site),
        push_slots: Arc::new(tokio::sync::Semaphore::new(limit)),
        search: if role == "worker" {
            None
        } else {
            Some(ingestion::connect().await)
        },
        views: Default::default(),
        directory: identity::Directory::load(),
        #[cfg(unix)]
        google: (role != "worker")
            .then(google_login::GoogleLogin::load)
            .flatten(),
        viewer,
        operator,
        #[cfg(unix)]
        totp: (role != "worker").then(totp_login::load_key).flatten(),
        writers: ingestion::Writers::open().await,
        db,
        agent,
        admin,
        pull,
    });
    if role == "worker" {
        return management::schedule(a, name).await;
    }
    delivery::start(a.clone()).await;
    tokio::spawn(export::schedule());
    if role == "embedded" {
        tokio::spawn(management::schedule(a.clone(), name));
    }
    tokio::spawn(async move {
        // This session owns the lock until disconnect. Other replicas retry.
        let maintenance = ingestion::connect().await;
        loop {
            match maintenance
                .query_one("SELECT pg_try_advisory_lock(78462002)", &[])
                .await
            {
                Ok(row) if row.get::<_, bool>(0) => break,
                Ok(_) => {}
                Err(e) => {
                    db_err(e);
                }
            }
            tokio::time::sleep(Duration::from_secs(5)).await;
        }
        let mut ticks = 0;
        loop {
            if let Err(e)=maintenance.execute("UPDATE checks SET state='UNKNOWN',changed=now(),ack='' WHERE decision='active' AND EXISTS(SELECT 1 FROM monitored_hosts h WHERE h.site=checks.site AND h.host=checks.host AND h.status='enabled') AND seen<now()-interval '180 seconds' AND state<>'UNKNOWN'",&[]).await{db_err(e);}
            if let Err(e) = maintenance.batch_execute("SELECT compact_samples()").await {
                db_err(e);
            }
            let prune = "DELETE FROM host_observations WHERE id IN (
                SELECT id FROM host_observations
                WHERE observed_at < now()-interval '25 hours' LIMIT 25000)";
            if let Err(e) = maintenance.execute(prune, &[]).await {
                db_err(e);
            }
            if ticks == 0 {
                if let Err(e)=maintenance.batch_execute("DELETE FROM directory_sessions WHERE expires<=now(); DELETE FROM oidc_login_attempts WHERE expires_at<=now(); DELETE FROM google_oidc_grants WHERE expires_at<=now(); DELETE FROM google_oidc_sessions WHERE expires_at<=now(); DELETE FROM totp_enrollment_requests WHERE expires_at<=now(); DELETE FROM totp_login_limits WHERE window_start<=now()-interval '5 minutes'; DELETE FROM access_audit WHERE ts<now()-interval '90 days'; DELETE FROM events WHERE ts<now()-interval '30 days'; DELETE FROM notifications WHERE ts<now()-interval '30 days'").await{db_err(e);}
            }
            ticks = (ticks + 1) % 240;
            tokio::time::sleep(Duration::from_secs(15)).await;
        }
    });
    let router = Router::new();
    #[cfg(not(unix))]
    let router = router.route("/api/auth-policy", get(identity::authentication_policy));
    #[cfg(unix)]
    let router = router
        .route(
            "/api/auth-policy",
            get(identity::authentication_policy).post(identity::change_authentication_policy),
        )
        .route(
            "/api/auth/totp/enroll",
            get(totp_login::status).post(totp_login::enroll),
        )
        .route("/api/auth/totp/confirm", post(totp_login::confirm))
        .route(
            "/api/auth/google/identities",
            get(google_login::identity_entry).post(google_login::save_identity),
        )
        .route(
            "/api/hosts/{id}/agent-enrollment",
            get(receiver_lab::enrollment_status).post(receiver_lab::issue_enrollment),
        )
        .route(
            "/api/hosts/{id}/agent-enrollment/revoke",
            post(receiver_lab::revoke_enrollment),
        )
        .route(
            "/api/hosts/{id}/agent-enrollment/recover",
            post(receiver_lab::recover_enrollment),
        );
    let router = router
        .route("/api/hosts", get(management::list).post(management::save))
        .route("/api/folder-preview", post(folder_preview))
        .route("/api/folder-drafts", post(folder_storage))
        .route("/api/folder-tree", post(folder_tree))
        .route("/api/folder-active", get(active_folders))
        .route("/api/host-changes", post(management::apply_group))
        .route("/api/hosts/{id}/history", get(management::history))
        .route("/api/hosts/{id}/observations", post(host_history::record))
        .route("/api/hosts/{id}", get(management::inventory))
        .route(
            "/api/hosts/{id}/contacts",
            get(management::contacts).post(management::save_contacts),
        )
        .route("/api/hosts/{id}/profile", post(management::bake))
        .route("/api/hosts/{id}/poll", post(management::poll))
        .route(
            "/api/hosts/{id}/accept-all",
            post(cmkagent::accept_all).layer(DefaultBodyLimit::max(65536)),
        )
        .route("/api/hosts/{id}/services/{check}", post(management::decide))
        .route("/api/workers", get(management::workers))
        .route("/api/pull-policy", get(management::pull_policy))
        .route("/api/reports", get(management::reporting))
        .route("/api/reports/metrics", get(scoped_export::metrics))
        .route("/api/reports/xlsx", get(scoped_export::download))
        .route("/api/dashboard", get(dashboard))
        .route("/api/layouts", get(layouts::list).post(layouts::save))
        .route("/api/bulk", get(bulk_history).post(bulk))
        .route("/api/checks/{id}", get(detail))
        .route("/api/checks/{id}/series", get(series))
        .route("/api/checks/{id}/comparison", get(comparison))
        .route("/api/checks/{id}/xlsx", get(export::download))
        .route("/api/checks/{id}/scheduled", get(export::latest))
        .route("/api/checks/{id}/ack", post(ack))
        .route(
            "/api/checks/{id}/rule",
            get(rules::history).post(rules::save),
        )
        .route("/api/notifications", get(rules::list))
        .route("/api/notifications/{id}/read", post(rules::read))
        .route("/api/delivery", get(delivery::summary))
        .route("/api/audit", get(identity::audit))
        .route("/api/logout", post(identity::logout))
        .route_layer(axum::middleware::from_fn_with_state(
            a.clone(),
            identity::guard,
        ))
        .route("/api/login", post(identity::login))
        .route("/api/auth/options", get(identity::authentication_options));
    #[cfg(unix)]
    let router = router
        .route("/api/auth/google", get(google_login::status))
        .route("/api/auth/google/start", get(google_login::start))
        .route("/api/auth/google/callback", get(google_login::callback))
        .route("/api/auth/google/finish", post(google_login::finish));
    let router = router
        .route(
            "/api/local-admin",
            get(identity::local_status).post(identity::local_login),
        )
        .route(
            "/",
            get(|| async { Html(include_str!("../../web/index.html")) }),
        )
        .route("/healthz", get(health))
        .route(
            "/api/inventory",
            post(inventory_push).layer(DefaultBodyLimit::max(262144)),
        )
        .route("/api/ingest", post(ingest))
        .route("/api/replay", post(replay))
        .layer(DefaultBodyLimit::max(16384))
        .with_state(a);
    let addr = std::env::var("BIND_ADDR").unwrap_or("127.0.0.1:8080".into());
    let listener = tokio::net::TcpListener::bind(&addr).await.unwrap();
    println!("RustMon listening on {addr}");
    #[cfg(unix)]
    if let Some(receiver) = receiver {
        tokio::select! {
            result = receiver.run() => result.expect("agent receiver lab failed"),
            result = axum::serve(listener, router) => result.expect("API server failed"),
        }
        return;
    }
    axum::serve(listener, router).await.unwrap();
}
