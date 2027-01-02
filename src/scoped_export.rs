use super::*;
use xlsx::{CellVal::*, Worksheet};

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum Scope {
    LiveServices,
    Alerts,
    ServiceSla,
    HostSla,
    RrdMatrix,
    Rrd,
    Full,
}

#[derive(Clone, Copy, Default, Deserialize)]
enum ReportRange {
    #[serde(rename = "5m")]
    FiveMinutes,
    #[serde(rename = "15m")]
    FifteenMinutes,
    #[serde(rename = "30m")]
    ThirtyMinutes,
    #[serde(rename = "1h")]
    OneHour,
    #[serde(rename = "5h")]
    FiveHours,
    #[serde(rename = "12h")]
    TwelveHours,
    #[default]
    #[serde(rename = "24h")]
    OneDay,
    #[serde(rename = "7d")]
    SevenDays,
    #[serde(rename = "30d")]
    ThirtyDays,
    #[serde(rename = "90d")]
    NinetyDays,
    #[serde(rename = "180d")]
    OneHundredEightyDays,
    #[serde(rename = "365d")]
    OneYear,
    #[serde(rename = "730d")]
    TwoYears,
    #[serde(rename = "1460d")]
    FourYears,
}

impl ReportRange {
    fn window(self) -> (i32, &'static str) {
        match self {
            Self::FiveMinutes => (300, "5 menit"),
            Self::FifteenMinutes => (900, "15 menit"),
            Self::ThirtyMinutes => (1_800, "30 menit"),
            Self::OneHour => (3_600, "1 jam"),
            Self::FiveHours => (18_000, "5 jam"),
            Self::TwelveHours => (43_200, "12 jam"),
            Self::OneDay => (86_400, "24 jam"),
            Self::SevenDays => (604_800, "7 hari"),
            Self::ThirtyDays => (2_592_000, "30 hari"),
            Self::NinetyDays => (7_776_000, "90 hari"),
            Self::OneHundredEightyDays => (15_552_000, "180 hari"),
            Self::OneYear => (31_536_000, "365 hari"),
            Self::TwoYears => (63_072_000, "730 hari"),
            Self::FourYears => (126_144_000, "1460 hari"),
        }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Selection {
    scope: Scope,
    site: String,
    host: Option<String>,
    hosts: Option<String>,
    host_regex: Option<String>,
    metric: Option<String>,
    services: Option<String>,
    from: Option<String>,
    through: Option<String>,
    range: Option<ReportRange>,
}

// The extra row detects overflow. Never silently truncate a workbook.
const LIVE: &str = "SELECT c.site,c.host,c.service,c.state,
    to_char(c.seen AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS'),
    CASE WHEN c.unit='state' THEN NULL ELSE c.value END,c.unit,
    CASE WHEN c.misses>=2 THEN 'VANISHED'
         WHEN c.seen<now()-interval '180 seconds' THEN 'STALE' ELSE 'CURRENT' END
    FROM checks c JOIN monitored_hosts h USING(site,host)
    WHERE c.site=$1 AND ($2::text IS NULL OR c.host=ANY(string_to_array($2,',')))
      AND h.status='enabled' AND c.decision='active'
    ORDER BY c.host,c.service,c.id LIMIT 10001";

// Include historical events even if a service is no longer monitored.
// Never export free-form acknowledgement text or contact data.
const ALERTS: &str = "SELECT c.site,c.host,c.service,e.state,
    to_char(e.ts AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS'),
    CASE e.note WHEN 'Discovered' THEN 'Discovery'
      WHEN 'State changed' THEN 'Status' WHEN 'ACK removed' THEN 'ACK removed'
      ELSE 'Other' END
    FROM checks c JOIN events e ON c.id=e.check_id
    WHERE c.site=$1 AND ($2::text IS NULL OR c.host=ANY(string_to_array($2,',')))
      AND (CASE WHEN $3::text IS NULL THEN e.ts>now()-make_interval(secs=>$5::int)
             ELSE e.ts>=($3::text::date::timestamp AT TIME ZONE 'UTC') END)
      AND ($4::text IS NULL OR e.ts<(($4::text::date+1)::timestamp AT TIME ZONE 'UTC'))
      AND e.ts<=now()
    ORDER BY e.ts DESC,e.id DESC LIMIT 10001";

// Historical service durations use the same state validity as detail.sql.
// Bound the target list before reading samples. Overflow is never a partial report.
const SLA: &str = "WITH bounds AS (
    SELECT coalesce((($4::text::date+1)::timestamp AT TIME ZONE 'UTC'),now()) AS ends
), targets AS MATERIALIZED (
    SELECT c.id,c.site,c.host,c.service FROM checks c JOIN monitored_hosts h USING(site,host)
    WHERE c.site=$1 AND ($2::text IS NULL OR c.host=ANY(string_to_array($2,',')))
      AND h.status='enabled' AND c.decision='active' LIMIT 501
)
SELECT t.site,t.host,t.service,to_char(b.ends AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS'),
    up::float8,down::float8,unknown_time::float8,
    ($3::int-up-down-unknown_time)::float8,((up+down)*100/$3::int)::float8,
    (up*100/nullif(up+down,0))::float8,maintenance::float8,muted_down::float8,
    (up+down-muted_up-muted_down)::float8,
    ((up-muted_up)*100/nullif(up+down-muted_up-muted_down,0))::float8
FROM targets t CROSS JOIN bounds b CROSS JOIN LATERAL (
    WITH intervals AS MATERIALIZED (
        SELECT lower(win) AS started,upper(win) AS stopped FROM (
            SELECT range_agg(tstzrange(greatest(starts,b.ends-make_interval(secs=>$3::int)),
                       least(ends,b.ends),'[)')) AS windows
            FROM service_maintenance WHERE check_id=t.id AND starts<b.ends
              AND ends>b.ends-make_interval(secs=>$3::int) AND ends>starts
              AND (SELECT count(*) FROM targets)<=500
        ) m CROSS JOIN LATERAL unnest(m.windows) AS merged(win)
    ), spans AS (
        SELECT state,greatest(ts,b.ends-make_interval(secs=>$3::int)) AS started,
               least(lead(ts,1,b.ends) OVER (ORDER BY ts),ts+interval '180 seconds') AS stopped
        FROM samples WHERE check_id=t.id AND state IS NOT NULL
          AND ts BETWEEN b.ends-make_interval(secs=>$3::int+180) AND b.ends
          AND (SELECT count(*) FROM targets)<=500
    ), amounts AS (
        SELECT state,extract(epoch FROM s.stopped-s.started) AS duration,
               (SELECT sum(extract(epoch FROM least(s.stopped,m.stopped)
                     - greatest(s.started,m.started)))
                FROM intervals m WHERE s.started<m.stopped AND s.stopped>m.started) AS muted
        FROM spans s WHERE s.stopped>s.started
    )
    SELECT coalesce(sum(duration) FILTER (WHERE state IN ('OK','WARN')),0) AS up,
           coalesce(sum(duration) FILTER (WHERE state='CRIT'),0) AS down,
           coalesce(sum(duration) FILTER (WHERE state='UNKNOWN'),0) AS unknown_time,
           coalesce(sum(muted) FILTER (WHERE state IN ('OK','WARN')),0) AS muted_up,
           coalesce(sum(muted) FILTER (WHERE state='CRIT'),0) AS muted_down,
           coalesce((SELECT sum(extract(epoch FROM stopped-started)) FROM intervals),0) AS maintenance
    FROM amounts
) totals ORDER BY t.host,t.service";

fn sla_sheet(data: Rows, hosts: bool, duration: &str) -> Worksheet {
    let service_headers = [
        "Site",
        "Host",
        "Layanan",
        "Akhir (UTC)",
        "Tersedia (dtk)",
        "Gangguan (dtk)",
        "UNKNOWN (dtk)",
        "Jeda (dtk)",
        "Cakupan (%)",
        "Ketersediaan (%)",
        "Maintenance (dtk)",
        "CRIT saat maintenance (dtk)",
        "Terukur di luar maintenance (dtk)",
        "Ketersediaan di luar maintenance (%)",
    ];
    let host_headers = [
        "Site",
        "Host",
        "Akhir (UTC)",
        "UP (dtk)",
        "DOWN (dtk)",
        "UNREACHABLE (dtk)",
        "Tidak terukur (dtk)",
        "Cakupan (%)",
        "Ketersediaan (%)",
    ];
    let (headers, start, title) = if hosts {
        (&host_headers[..], 3usize, "SLA host")
    } else {
        (&service_headers[..], 4usize, "SLA layanan")
    };
    let mut rows = vec![headers.iter().map(|v| StyledText((*v).into(), 1)).collect()];
    for row in data {
        let mut cells: Vec<_> = (0usize..start).map(|i| Text(row.get(i))).collect();
        for i in start..headers.len() {
            cells.push(row.get::<_, Option<f64>>(i).map_or(Empty, Num));
        }
        rows.push(cells);
    }
    Worksheet {
        name: format!("{title} {duration}"),
        rows,
    }
}

// Inclusive UTC calendar dates; callers check that the end date is complete.
fn calendar_seconds(from: &str, through: &str) -> Result<i32> {
    let span = (iso_date(through)? - iso_date(from)?).whole_days();
    if !(0..31).contains(&span) {
        return Err(Code::BAD_REQUEST);
    }
    Ok((span as i32 + 1) * 86_400)
}

async fn require_completed_date(tx: &tokio_postgres::Transaction<'_>, through: &str) -> Result<()> {
    let row = tx
        .query_one(
            "SELECT $1::text::date < (now() AT TIME ZONE 'UTC')::date",
            &[&through],
        )
        .await
        .map_err(db_err)?;
    if !row.get::<_, bool>(0) {
        return Err(Code::BAD_REQUEST);
    }
    Ok(())
}

// Every selected series uses the same time grid, including its missing intervals.
#[derive(Clone, Copy)]
struct MatrixWindow {
    seconds: i32,
    step: i32,
}

const DEFAULT_MATRIX: MatrixWindow = MatrixWindow {
    seconds: 86_400,
    step: 300,
};

impl MatrixWindow {
    fn for_range(range: ReportRange) -> Result<Self> {
        let (seconds, _) = range.window();
        let (seconds, step) = export::Period::from_seconds(seconds).window()?;
        Ok(Self { seconds, step })
    }

    fn for_dates(dates: &(String, String)) -> Result<Self> {
        Ok(Self {
            seconds: calendar_seconds(&dates.0, &dates.1)?,
            step: 86_400,
        })
    }

    fn bucket_count(self) -> usize {
        (self.seconds / self.step) as usize
    }

    fn bucket_label(self) -> &'static str {
        match self.step {
            60 => "1 menit",
            300 => "5 menit",
            3600 => "1 jam",
            _ => "1 hari",
        }
    }
}

// Short ranges retain their rolling origin. Archive ranges end at the last
// complete UTC output bucket so no finer archive bucket has to be split.
const MATRIX: &str = "WITH settings AS (
    SELECT make_interval(secs=>$4::int) AS span,make_interval(secs=>$5::int) AS step
), bounds AS (
    SELECT span,step,CASE WHEN $6::text IS NOT NULL
        THEN ($6::text::date::timestamp AT TIME ZONE 'UTC')+span
        WHEN $4::int>86400 THEN date_bin(step,now(),timestamptz 'epoch')
        ELSE now() END AS ends
    FROM settings
), targets AS (
    SELECT c.id,c.unit,r.pos FROM unnest($2::text[],$3::text[]) WITH ORDINALITY r(target,name,pos)
    JOIN checks c ON c.service=r.name AND c.site=$1 AND c.host=r.target
    JOIN monitored_hosts h ON h.site=c.site AND h.host=c.host
    WHERE c.decision='active' AND h.status='enabled' AND c.unit<>'state'
), observations AS (
    SELECT t.pos,s.ts,s.value::numeric AS total,1::bigint AS n
    FROM targets t JOIN samples s ON s.check_id=t.id AND s.unit=t.unit CROSS JOIN bounds b
    WHERE s.ts>=b.ends-b.span AND s.ts<b.ends
    UNION ALL
    SELECT t.pos,r.bucket,r.total,r.observations
    FROM targets t JOIN sample_rollups r ON r.check_id=t.id AND r.unit=t.unit CROSS JOIN bounds b
    WHERE ($4::int>86400 OR $6::text IS NOT NULL)
      AND r.resolution<=$5::int AND r.bucket>=b.ends-b.span
      AND r.bucket<=b.ends-make_interval(secs=>r.resolution)
      AND ($6::text IS NULL OR
           r.bucket+make_interval(secs=>r.resolution)<=date_bin(b.step,r.bucket,b.ends)+b.step)
), points AS (
    SELECT o.pos,date_bin(b.step,o.ts,b.ends) AS stamp,(sum(o.total)/sum(o.n))::float8 AS mean
    FROM observations o CROSS JOIN bounds b GROUP BY 1,2
)
SELECT to_char(series.stamp AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS'),t.unit,p.mean
FROM bounds b CROSS JOIN LATERAL generate_series(b.ends-b.span,b.ends-b.step,b.step) series(stamp)
CROSS JOIN targets t LEFT JOIN points p ON p.pos=t.pos AND p.stamp=series.stamp
ORDER BY series.stamp,t.pos";

fn matrix(
    data: Vec<tokio_postgres::Row>,
    names: Vec<String>,
    site: String,
    host: String,
    mut sheets: Vec<Worksheet>,
    window: MatrixWindow,
    dates: Option<(String, String)>,
) -> Vec<u8> {
    let unit: String = data[0].get(1);
    let mut header = vec![StyledText("Mulai (UTC)".into(), 1)];
    header.extend(names.iter().map(|s| StyledText(s.clone(), 1)));
    let mut rows = vec![header];
    for bucket in data.chunks_exact(names.len()) {
        let mut cells = vec![Text(bucket[0].get(0))];
        for point in bucket {
            cells.push(point.get::<_, Option<f64>>(2).map_or(Empty, Num));
        }
        rows.push(cells);
    }
    let sheet = Worksheet {
        name: "Matriks".into(),
        rows,
    };
    let colors = [
        "147D92", "649B63", "C65F32", "8254AD", "D59718", "2385D0", "AD475C", "65727A",
    ];
    let row_end = window.bucket_count() + 1;
    let chart = xlsx::NativeLineChartSpec {
        chart_title: format!("Rata-rata {} ({unit})", window.bucket_label()),
        category_sheet: sheet.name.clone(),
        category_col: "A".into(),
        row_start: 2,
        row_end,
        series: names
            .into_iter()
            .enumerate()
            .map(|(i, title)| xlsx::ChartSeriesRef {
                title,
                sheet_name: sheet.name.clone(),
                col_letter: xlsx::col_index_to_letter(i + 1),
                row_start: 2,
                row_end,
                color_hex: colors[i].into(),
            })
            .collect(),
    };
    let meta = Worksheet {
        name: "Grafik".into(),
        rows: vec![vec![Text(site), Text(host), Text(unit)]],
    };
    sheets.push(sheet);
    if let Some((from, through)) = dates {
        sheets.push(Worksheet {
            name: "Cakupan grafik".into(),
            rows: vec![
                vec![Text("Tanggal mulai (UTC)".into()), Text(from)],
                vec![Text("Tanggal akhir (UTC, inklusif)".into()), Text(through)],
                vec![
                    Text("Resolusi UTC".into()),
                    Text(window.bucket_label().into()),
                ],
                vec![
                    Text("Sampel arsip".into()),
                    Text("Hanya bucket yang utuh di dalam satu hari.".into()),
                ],
            ],
        });
    }
    xlsx::build_xlsx_bytes(&sheets, Some((&meta, &[chart])))
}

type Rows = Vec<tokio_postgres::Row>;

struct Snapshot {
    hosts: Rows,
    services: Rows,
    live: Rows,
    alerts: Rows,
    points: Rows,
    window: MatrixWindow,
}

fn host_set(raw: &str, chart: bool) -> Result<Vec<String>> {
    let mut targets = Vec::new();
    let limit = if chart { 8 } else { 50 };
    for host in raw.split(',') {
        if !rustmon::valid_id(host) || targets.len() >= limit {
            return Err(Code::BAD_REQUEST);
        }
        if targets.iter().any(|v| v == host) {
            return Err(Code::BAD_REQUEST);
        }
        targets.push(host.to_owned());
    }
    if targets.len() < 2 {
        return Err(Code::BAD_REQUEST);
    }
    Ok(targets)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Group {
    site: String,
    hosts: String,
}

pub async fn metrics(
    State(a): Shared,
    Extension(user): Extension<User>,
    Query(group): Query<Group>,
) -> Result<Json<Vec<Value>>> {
    user.require(Role::Viewer)?;
    if !rustmon::valid_id(&group.site) {
        return Err(Code::BAD_REQUEST);
    }
    let hosts = host_set(&group.hosts, true)?;
    // Match the chart query and never combine names across units or sites.
    let sql = "SELECT jsonb_build_object('name',c.service,'unit',c.unit)
        FROM checks c JOIN monitored_hosts h USING(site,host)
        WHERE c.site=$1 AND c.host=ANY($2::text[]) AND h.status='enabled'
          AND c.decision='active' AND c.unit<>'state' AND octet_length(c.service)<=256
          AND c.service !~ '[[:cntrl:]]'
        GROUP BY c.service,c.unit HAVING count(DISTINCT c.host)=cardinality($2::text[])
        ORDER BY c.service,c.unit LIMIT 501";
    let db = &a.db;
    let args: &[&(dyn tokio_postgres::types::ToSql + Sync)] = &[&group.site, &hosts];
    let rows = db.query(sql, args).await.map_err(db_err)?;
    if rows.len() > 500 {
        return Err(Code::PAYLOAD_TOO_LARGE);
    }
    Ok(Json(rows.iter().map(|row| row.get(0)).collect()))
}

fn selected_names(raw: &str, minimum: usize) -> Result<Vec<String>> {
    let mut names = Vec::new();
    for name in raw.split("||") {
        if name.is_empty() || name.len() > 256 || names.len() >= 8 {
            return Err(Code::BAD_REQUEST);
        }
        if names.iter().any(|v| v == name) {
            return Err(Code::BAD_REQUEST);
        }
        names.push(name.to_owned());
    }
    if names.len() < minimum {
        return Err(Code::BAD_REQUEST);
    }
    Ok(names)
}

fn validate_points(data: &[tokio_postgres::Row], count: usize, window: MatrixWindow) -> Result<()> {
    if count == 0 || data.len() != count * window.bucket_count() {
        return Err(Code::NOT_FOUND);
    }
    let unit: &str = data[0].get(1);
    if data.iter().any(|r| r.get::<_, &str>(1) != unit) {
        return Err(Code::BAD_REQUEST);
    }
    Ok(())
}

// Do not start a transaction on the shared client. All sheets use the
// same MVCC snapshot and now(), with one connection per export permit.
async fn report_connection() -> Result<Client> {
    let url = std::env::var("DATABASE_URL").map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
    let config = ingestion::writable_config(&url);
    let (db, connection) = config.connect(NoTls).await.map_err(db_err)?;
    tokio::spawn(async move {
        let _ = connection.await;
    });
    Ok(db)
}

enum ReportTarget<'a> {
    Exact(&'a str),
    Pattern(&'a str),
}

fn pattern_error(error: tokio_postgres::Error) -> Code {
    if error.code() == Some(&tokio_postgres::error::SqlState::INVALID_REGULAR_EXPRESSION) {
        Code::BAD_REQUEST
    } else if error.code() == Some(&tokio_postgres::error::SqlState::QUERY_CANCELED) {
        Code::REQUEST_TIMEOUT
    } else {
        db_err(error)
    }
}

async fn snapshot(
    site: &str,
    target: ReportTarget<'_>,
    names: &[String],
    metric: Option<&str>,
    window: MatrixWindow,
) -> Result<(Snapshot, String, Vec<String>)> {
    let mut db = report_connection().await?;
    let tx = db
        .build_transaction()
        .isolation_level(tokio_postgres::IsolationLevel::RepeatableRead)
        .read_only(true)
        .start()
        .await
        .map_err(db_err)?;
    tx.batch_execute("SET LOCAL statement_timeout = '12s'")
        .await
        .map_err(db_err)?;
    let host = match target {
        ReportTarget::Exact(host) => host.to_owned(),
        ReportTarget::Pattern(pattern) => {
            let limit = if metric.is_some() { 8 } else { 50 };
            let scan = (limit + 1) as i64;
            // Validate even on an empty site. Match within the same snapshot
            // as the workbook so concurrent host changes cannot widen it.
            tx.query_one("SELECT '' COLLATE \"C\" ~ $1", &[&pattern])
                .await
                .map_err(pattern_error)?;
            let rows = tx
                .query(
                    "SELECT host FROM monitored_hosts
                     WHERE site=$1 AND status='enabled' AND host COLLATE \"C\" ~ $2
                     ORDER BY host COLLATE \"C\" LIMIT $3",
                    &[&site, &pattern, &scan],
                )
                .await
                .map_err(pattern_error)?;
            if rows.is_empty() {
                return Err(Code::NOT_FOUND);
            }
            if rows.len() > limit {
                return Err(Code::PAYLOAD_TOO_LARGE);
            }
            let selected: Vec<&str> = rows.iter().map(|row| row.get(0)).collect();
            selected.join(",")
        }
    };
    let selected: Vec<_> = host.split(',').collect();
    if metric.is_some() && selected.len() < 2 {
        return Err(Code::BAD_REQUEST);
    }
    let args: &[&(dyn tokio_postgres::types::ToSql + Sync)] = &[&site, &host];
    let dates: Option<&str> = None;
    let sla_args: &[&(dyn tokio_postgres::types::ToSql + Sync)] =
        &[&site, &host, &86_400_i32, &dates];
    let hosts = tx
        .query(host_history::SUMMARY, sla_args)
        .await
        .map_err(db_err)?;
    if hosts.len() != selected.len() {
        return Err(Code::NOT_FOUND);
    }
    let services = tx.query(SLA, sla_args).await.map_err(db_err)?;
    if services.len() > 500 {
        return Err(Code::PAYLOAD_TOO_LARGE);
    }
    let live = tx.query(LIVE, args).await.map_err(db_err)?;
    let alerts = tx
        .query(ALERTS, &[&site, &host, &dates, &dates, &86_400_i32])
        .await
        .map_err(db_err)?;
    if live.len() > 10000 || alerts.len() > 10000 {
        return Err(Code::PAYLOAD_TOO_LARGE);
    }
    let (names, labels) = if let Some(name) = metric {
        (
            vec![name.to_owned(); selected.len()],
            selected
                .iter()
                .map(|target| format!("{target} / {name}"))
                .collect(),
        )
    } else {
        (names.to_vec(), names.to_vec())
    };
    let points = if names.is_empty() {
        Vec::new()
    } else {
        let targets = if selected.len() == 1 {
            vec![host.as_str(); names.len()]
        } else {
            selected
        };
        let query = tx
            .query(
                MATRIX,
                &[
                    &site,
                    &targets,
                    &names,
                    &window.seconds,
                    &window.step,
                    &dates,
                ],
            )
            .await;
        let data = query.map_err(db_err)?;
        validate_points(&data, names.len(), window)?;
        data
    };
    tx.commit().await.map_err(db_err)?;
    Ok((
        Snapshot {
            hosts,
            services,
            live,
            alerts,
            points,
            window,
        },
        host,
        labels,
    ))
}

fn combined(
    data: Snapshot,
    site: String,
    host: String,
    names: Vec<String>,
    pattern: Option<String>,
    range: Option<ReportRange>,
) -> Vec<u8> {
    let end: String = data.hosts[0].get(2);
    let label = |name: &str| StyledText(name.into(), 1);
    let mut summary = Worksheet {
        name: "Ringkasan".into(),
        rows: vec![
            vec![label("Site"), Text(site.clone())],
            vec![label("Host"), Text(host.clone())],
            vec![label("Akhir (UTC)"), Text(end)],
            vec![label("Jendela (jam)"), Num(24.0)],
            vec![label("Layanan aktif"), Num(data.live.len() as f64)],
            vec![label("Kejadian"), Num(data.alerts.len() as f64)],
            vec![label("Seri grafik"), Num(names.len() as f64)],
            vec![label("Ketersediaan kosong bila waktu terukur nol")],
            vec![label("Jumlah host"), Num(data.hosts.len() as f64)],
        ],
    };
    if let Some(pattern) = pattern {
        summary.rows.push(vec![label("Pola host"), Text(pattern)]);
    }
    if let Some(range) = range {
        let (_, duration) = range.window();
        summary
            .rows
            .push(vec![label("Rentang grafik"), Text(duration.into())]);
        summary.rows.push(vec![
            label("Resolusi grafik"),
            Text(data.window.bucket_label().into()),
        ]);
        if let (Some(first), Some(last)) = (data.points.first(), data.points.last()) {
            summary
                .rows
                .push(vec![label("Awal grafik (UTC)"), Text(first.get(0))]);
            summary.rows.push(vec![
                label("Awal bucket grafik terakhir (UTC)"),
                Text(last.get(0)),
            ]);
        }
    }
    let sheets = vec![
        summary,
        listing(data.live, true),
        sla_sheet(data.hosts, true, "24 jam"),
        sla_sheet(data.services, false, "24 jam"),
        listing(data.alerts, false),
    ];
    if names.is_empty() {
        xlsx::build_xlsx_bytes(&sheets, None)
    } else {
        matrix(data.points, names, site, host, sheets, data.window, None)
    }
}

fn listing(data: Rows, live: bool) -> Worksheet {
    let (name, extra) = if live {
        ("Status layanan", &["Nilai", "Satuan", "Data"][..])
    } else {
        ("Kejadian 24 jam", &["Jenis"][..])
    };
    let header = ["Site", "Host", "Layanan", "Status", "Waktu (UTC)"];
    let mut rows = Vec::with_capacity(data.len() + 1);
    rows.push(
        header
            .iter()
            .chain(extra)
            .map(|s| StyledText((*s).into(), 1))
            .collect(),
    );
    for row in data {
        let mut cells: Vec<_> = (0usize..5).map(|i| Text(row.get(i))).collect();
        if live {
            cells.push(row.get::<_, Option<f64>>(5).map_or(Empty, Num));
            cells.push(Text(row.get(6)));
            cells.push(Text(row.get(7)));
        } else {
            cells.push(Text(row.get(5)));
        }
        rows.push(cells);
    }
    Worksheet {
        name: name.into(),
        rows,
    }
}

// Compaction moves observations between tiers transactionally. Full archive
// buckets can be added to raw observations without counting points twice.
const METRIC_STATISTICS: &str = "WITH bounds AS (
    SELECT CASE WHEN $4::text IS NULL THEN now()-make_interval(secs => $3::int)
                ELSE ($4::text::date::timestamp AT TIME ZONE 'UTC') END AS since,
           CASE WHEN $5::text IS NULL THEN now()
                ELSE least(now(),(($5::text::date+1)::timestamp AT TIME ZONE 'UTC')) END AS until,
           ($4::text IS NOT NULL) AS calendar
), targets AS MATERIALIZED (
    SELECT c.id,c.service,c.unit FROM checks c JOIN monitored_hosts h USING(site,host)
    WHERE c.site=$1 AND c.host=$2 AND h.status='enabled'
      AND c.decision='active' AND c.unit<>'state'
    ORDER BY c.service,c.id LIMIT 501
)
SELECT t.service,t.unit,stats.points,stats.minimum,stats.mean,stats.maximum,latest.value,
    to_char(latest.ts AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS.MS'),stats.archived,
    to_char(b.since AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS.MS'),
    to_char(b.until AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS.MS')
FROM targets t CROSS JOIN bounds b
CROSS JOIN LATERAL (
    SELECT coalesce(sum(p.n),0)::float8 AS points,min(p.low) AS minimum,
        (sum(p.total)/nullif(sum(p.n),0))::float8 AS mean,max(p.high) AS maximum,
        coalesce(sum(p.n) FILTER (WHERE p.archived),0)::float8 AS archived
    FROM (
        SELECT 1::bigint AS n,s.value::numeric AS total,s.value AS low,s.value AS high,false AS archived
        FROM samples s
        WHERE s.check_id=t.id AND s.unit=t.unit AND s.ts>=b.since
          AND s.ts<=b.until AND (NOT b.calendar OR s.ts<b.until)
        UNION ALL
        SELECT r.observations,r.total,r.low,r.high,true
        FROM sample_rollups r
        WHERE ($3::int>86400 OR b.calendar) AND r.check_id=t.id AND r.unit=t.unit
          AND r.bucket>=b.since
          AND r.bucket<=b.until-make_interval(secs=>r.resolution)
    ) p
) stats
LEFT JOIN LATERAL (
    SELECT s.value,s.ts FROM samples s
    WHERE s.check_id=t.id AND s.unit=t.unit AND s.ts>=b.since
          AND s.ts<=b.until AND (NOT b.calendar OR s.ts<b.until)
    ORDER BY s.ts DESC,s.value DESC LIMIT 1
) latest ON true
WHERE b.since<=b.until
ORDER BY t.service,t.id";

async fn metric_statistics(
    site: &str,
    host: &str,
    seconds: i32,
    dates: Option<&(String, String)>,
) -> Result<Rows> {
    let from = dates.map(|(from, _)| from.as_str());
    let through = dates.map(|(_, through)| through.as_str());
    let mut db = report_connection().await?;
    let tx = db
        .build_transaction()
        .read_only(true)
        .start()
        .await
        .map_err(db_err)?;
    tx.batch_execute("SET LOCAL statement_timeout = '12s'")
        .await
        .map_err(db_err)?;
    let rows = tx
        .query(
            METRIC_STATISTICS,
            &[&site, &host, &seconds, &from, &through],
        )
        .await
        .map_err(db_err)?;
    tx.commit().await.map_err(db_err)?;
    if rows.len() > 500 {
        return Err(Code::PAYLOAD_TOO_LARGE);
    }
    if rows.is_empty() {
        return Err(Code::NOT_FOUND);
    }
    Ok(rows)
}

fn statistics_workbook(
    data: Rows,
    site: String,
    host: String,
    label: &str,
    archive: bool,
    dates: Option<(String, String)>,
) -> Vec<u8> {
    let headings = [
        "Site",
        "Host",
        "Layanan",
        "Satuan",
        "Sampel",
        "Min",
        "Avg",
        "Peak",
        if archive { "Last mentah" } else { "Last" },
        if archive {
            "Last mentah (UTC)"
        } else {
            "Last (UTC)"
        },
    ];
    let mut header: Vec<_> = headings
        .into_iter()
        .map(|heading| StyledText(heading.into(), 1))
        .collect();
    if archive {
        header.push(StyledText("Sampel arsip".into(), 1));
    }
    let mut sheets = Vec::with_capacity(2);
    if archive {
        let end_label = if dates.is_some() {
            "Akhir (UTC, eksklusif)"
        } else {
            "Akhir (UTC)"
        };
        let mut coverage = vec![
            vec![Text("Mulai (UTC)".into()), Text(data[0].get(9))],
            vec![Text(end_label.into()), Text(data[0].get(10))],
            vec![
                Text("Sampel arsip".into()),
                Text("Hanya bucket yang sepenuhnya berada dalam rentang.".into()),
            ],
            vec![
                Text("Last mentah".into()),
                Text("Kosong jika tidak ada sampel mentah dalam rentang.".into()),
            ],
        ];
        if let Some((from, through)) = dates {
            coverage.push(vec![Text("Tanggal mulai (UTC)".into()), Text(from)]);
            coverage.push(vec![
                Text("Tanggal akhir (UTC, inklusif)".into()),
                Text(through),
            ]);
        }
        sheets.push(Worksheet {
            name: "Cakupan statistik".into(),
            rows: coverage,
        });
    }
    let mut rows = vec![header];
    for row in data {
        let mut cells = vec![
            Text(site.clone()),
            Text(host.clone()),
            Text(row.get(0)),
            Text(row.get(1)),
            Num(row.get(2)),
        ];
        for index in 3usize..7 {
            cells.push(row.get::<_, Option<f64>>(index).map_or(Empty, Num));
        }
        cells.push(row.get::<_, Option<String>>(7).map_or(Empty, Text));
        if archive {
            cells.push(Num(row.get(8)));
        }
        rows.push(cells);
    }
    sheets.insert(
        0,
        Worksheet {
            name: format!("Statistik metrik {label}"),
            rows,
        },
    );
    xlsx::build_xlsx_bytes(&sheets, None)
}

async fn custom_alerts(
    site: &str,
    host: Option<&str>,
    dates: Option<&(String, String)>,
    seconds: i32,
) -> Result<Rows> {
    let from = dates.map(|(from, _)| from.as_str());
    let through = dates.map(|(_, through)| through.as_str());
    let mut db = report_connection().await?;
    let tx = db
        .build_transaction()
        .read_only(true)
        .start()
        .await
        .map_err(db_err)?;
    tx.batch_execute("SET LOCAL statement_timeout = '12s'")
        .await
        .map_err(db_err)?;
    let rows = tx
        .query(ALERTS, &[&site, &host, &from, &through, &seconds])
        .await
        .map_err(db_err)?;
    tx.commit().await.map_err(db_err)?;
    Ok(rows)
}

pub async fn download(
    State(a): Shared,
    Extension(user): Extension<User>,
    Query(selection): Query<Selection>,
) -> Result<axum::response::Response> {
    user.require(Role::Viewer)?;
    let Selection {
        scope,
        site,
        host,
        hosts,
        host_regex,
        metric,
        services,
        from,
        through,
        range,
    } = selection;
    if range.is_some()
        && !matches!(
            scope,
            Scope::Rrd
                | Scope::RrdMatrix
                | Scope::Alerts
                | Scope::Full
                | Scope::ServiceSla
                | Scope::HostSla
        )
    {
        return Err(Code::BAD_REQUEST);
    }
    let dates = match (from, through) {
        (None, None) => None,
        (Some(from), Some(through))
            if matches!(
                scope,
                Scope::Alerts | Scope::Rrd | Scope::RrdMatrix | Scope::HostSla | Scope::ServiceSla
            ) =>
        {
            calendar_seconds(&from, &through)?;
            Some((from, through))
        }
        _ => return Err(Code::BAD_REQUEST),
    };
    if dates.is_some() && range.is_some() {
        return Err(Code::BAD_REQUEST);
    }
    let alert_range = range
        .filter(|_| matches!(scope, Scope::Alerts))
        .map(ReportRange::window);
    if alert_range.is_some_and(|(seconds, _)| seconds > 2_592_000) {
        return Err(Code::BAD_REQUEST);
    }
    let group_allowed = matches!(scope, Scope::Full) && host.is_none() && services.is_none();
    if hosts.is_some() && !group_allowed {
        return Err(Code::BAD_REQUEST);
    }
    if host_regex.as_deref().is_some_and(|pattern| {
        !group_allowed
            || hosts.is_some()
            || pattern.trim().is_empty()
            || pattern.len() > 96
            || pattern.chars().any(char::is_control)
    }) {
        return Err(Code::BAD_REQUEST);
    }
    if metric.as_deref().is_some_and(|name| {
        (hosts.is_none() && host_regex.is_none())
            || name.is_empty()
            || name.len() > 256
            || name.chars().any(char::is_control)
    }) {
        return Err(Code::BAD_REQUEST);
    }
    if services.is_some() && !matches!(scope, Scope::RrdMatrix | Scope::Full) {
        return Err(Code::BAD_REQUEST);
    }
    if !rustmon::valid_id(&site) || host.as_deref().is_some_and(|v| !rustmon::valid_id(v)) {
        return Err(Code::BAD_REQUEST);
    }
    let permit = export::EXPORTS
        .try_acquire()
        .map_err(|_| Code::TOO_MANY_REQUESTS)?;
    let (data, live) = match scope {
        Scope::Full => {
            let (target, names) = if let Some(pattern) = host_regex.as_deref() {
                (ReportTarget::Pattern(pattern), Vec::new())
            } else if let Some(group) = hosts.as_deref() {
                host_set(group, metric.is_some())?;
                (ReportTarget::Exact(group), Vec::new())
            } else {
                let host = host.as_deref().ok_or(Code::BAD_REQUEST)?;
                let names = services
                    .as_deref()
                    .map(|services| selected_names(services, 2))
                    .transpose()?
                    .unwrap_or_default();
                (ReportTarget::Exact(host), names)
            };
            if range.is_some() && names.is_empty() && metric.is_none() {
                return Err(Code::BAD_REQUEST);
            }
            let window = range
                .map(MatrixWindow::for_range)
                .transpose()?
                .unwrap_or(DEFAULT_MATRIX);
            let (data, host, labels) =
                snapshot(&site, target, &names, metric.as_deref(), window).await?;
            let bytes = tokio::task::spawn_blocking(move || {
                let _permit = permit;
                combined(data, site, host, labels, host_regex, range)
            })
            .await
            .map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
            return Ok(export::attachment(bytes));
        }
        Scope::ServiceSla | Scope::HostSla => {
            let hosts = matches!(scope, Scope::HostSla);
            let query = if hosts { host_history::SUMMARY } else { SLA };
            let (seconds, duration) = if let Some((from, through)) = dates.as_ref() {
                (calendar_seconds(from, through)?, "tanggal UTC")
            } else {
                let window = range.unwrap_or_default().window();
                if window.0 > 86_400 {
                    return Err(Code::BAD_REQUEST);
                }
                window
            };
            let mut db = report_connection().await?;
            let tx = db
                .build_transaction()
                .read_only(true)
                .start()
                .await
                .map_err(db_err)?;
            tx.batch_execute("SET LOCAL statement_timeout = '12s'")
                .await
                .map_err(db_err)?;
            if let Some((_, through)) = dates.as_ref() {
                require_completed_date(&tx, through).await?;
            }
            let through = dates.as_ref().map(|(_, through)| through.as_str());
            let data = tx
                .query(query, &[&site, &host, &seconds, &through])
                .await
                .map_err(db_err)?;
            tx.commit().await.map_err(db_err)?;
            if data.len() > 500 {
                return Err(Code::PAYLOAD_TOO_LARGE);
            }
            if data.is_empty() {
                return Err(Code::NOT_FOUND);
            }
            let bytes = tokio::task::spawn_blocking(move || {
                let _permit = permit;
                let mut sheets = vec![sla_sheet(data, hosts, duration)];
                if let Some((from, through)) = dates {
                    sheets.push(Worksheet {
                        name: "Periode SLA".into(),
                        rows: vec![
                            vec![Text("Mulai (UTC, inklusif)".into()), Text(from)],
                            vec![Text("Sampai (UTC, inklusif)".into()), Text(through)],
                            vec![Text("Durasi (dtk)".into()), Num(f64::from(seconds))],
                            vec![
                                Text("Cakupan data".into()),
                                Text("Observasi mentah saja, tanpa inferensi arsip.".into()),
                            ],
                        ],
                    });
                }
                xlsx::build_xlsx_bytes(&sheets, None)
            })
            .await
            .map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
            return Ok(export::attachment(bytes));
        }
        Scope::Rrd => {
            let host = host.ok_or(Code::BAD_REQUEST)?;
            let (seconds, label) = range.unwrap_or_default().window();
            let label = dates.as_ref().map_or(label, |_| "tanggal UTC");
            let archive = dates.is_some() || seconds > 86_400;
            let data = metric_statistics(&site, &host, seconds, dates.as_ref()).await?;
            let bytes = tokio::task::spawn_blocking(move || {
                let _permit = permit;
                statistics_workbook(data, site, host, label, archive, dates)
            })
            .await
            .map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
            return Ok(export::attachment(bytes));
        }
        Scope::RrdMatrix => {
            let host = host.ok_or(Code::BAD_REQUEST)?;
            let names = selected_names(services.as_deref().unwrap_or_default(), 1)?;
            let targets = vec![host.as_str(); names.len()];
            let window = if let Some(dates) = dates.as_ref() {
                MatrixWindow::for_dates(dates)?
            } else {
                MatrixWindow::for_range(range.unwrap_or_default())?
            };
            let mut db = report_connection().await?;
            let tx = db
                .build_transaction()
                .read_only(true)
                .start()
                .await
                .map_err(db_err)?;
            tx.batch_execute("SET LOCAL statement_timeout = '12s'")
                .await
                .map_err(db_err)?;
            if let Some((_, through)) = dates.as_ref() {
                require_completed_date(&tx, through).await?;
            }
            let from = dates.as_ref().map(|(from, _)| from.as_str());
            let data = tx
                .query(
                    MATRIX,
                    &[
                        &site,
                        &targets,
                        &names,
                        &window.seconds,
                        &window.step,
                        &from,
                    ],
                )
                .await
                .map_err(db_err)?;
            tx.commit().await.map_err(db_err)?;
            validate_points(&data, names.len(), window)?;
            let bytes = tokio::task::spawn_blocking(move || {
                let _permit = permit;
                matrix(data, names, site, host, Vec::new(), window, dates)
            })
            .await
            .map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
            return Ok(export::attachment(bytes));
        }
        Scope::LiveServices => (
            a.db.query(LIVE, &[&site, &host]).await.map_err(db_err)?,
            true,
        ),
        Scope::Alerts => {
            let rows = if dates.is_some() || alert_range.is_some() {
                let seconds = alert_range.map_or(86_400, |(seconds, _)| seconds);
                custom_alerts(&site, host.as_deref(), dates.as_ref(), seconds).await?
            } else {
                let absent: Option<&str> = None;
                a.db.query(ALERTS, &[&site, &host, &absent, &absent, &86_400_i32])
                    .await
                    .map_err(db_err)?
            };
            (rows, false)
        }
    };
    if data.len() > 10000 {
        return Err(Code::PAYLOAD_TOO_LARGE);
    }
    if data.is_empty() {
        return Err(Code::NOT_FOUND);
    }
    let bytes = tokio::task::spawn_blocking(move || {
        let _permit = permit;
        let mut sheet = listing(data, live);
        let mut sheets = Vec::with_capacity(2);
        if let Some((from, through)) = dates {
            sheet.name = "Kejadian".into();
            sheets.push(sheet);
            sheets.push(Worksheet {
                name: "Periode".into(),
                rows: vec![
                    vec![Text("Mulai (UTC, inklusif)".into()), Text(from)],
                    vec![Text("Sampai (UTC, inklusif)".into()), Text(through)],
                ],
            });
        } else if let Some((_, label)) = alert_range {
            sheet.name = "Kejadian".into();
            sheets.push(sheet);
            sheets.push(Worksheet {
                name: "Periode".into(),
                rows: vec![vec![Text("Rentang bergulir".into()), Text(label.into())]],
            });
        } else {
            sheets.push(sheet);
        }
        xlsx::build_xlsx_bytes(&sheets, None)
    })
    .await
    .map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
    Ok(export::attachment(bytes))
}
