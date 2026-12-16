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
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Selection {
    scope: Scope,
    site: String,
    host: Option<String>,
    services: Option<String>,
}

// The extra row detects overflow. Never silently truncate a workbook.
const LIVE: &str = "SELECT c.site,c.host,c.service,c.state,
    to_char(c.seen AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS'),
    CASE WHEN c.unit='state' THEN NULL ELSE c.value END,c.unit,
    CASE WHEN c.misses>=2 THEN 'VANISHED'
         WHEN c.seen<now()-interval '180 seconds' THEN 'STALE' ELSE 'CURRENT' END
    FROM checks c JOIN monitored_hosts h USING(site,host)
    WHERE c.site=$1 AND ($2::text IS NULL OR c.host=$2)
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
    WHERE c.site=$1 AND ($2::text IS NULL OR c.host=$2)
      AND e.ts>now()-interval '24 hours' AND e.ts<=now()
    ORDER BY e.ts DESC,e.id DESC LIMIT 10001";

// Historical service durations use the same state validity as detail.sql.
// Bound the target list before reading samples. Overflow is never a partial report.
const SLA: &str = "WITH targets AS MATERIALIZED (
    SELECT c.id,c.site,c.host,c.service FROM checks c JOIN monitored_hosts h USING(site,host)
    WHERE c.site=$1 AND ($2::text IS NULL OR c.host=$2)
      AND h.status='enabled' AND c.decision='active' LIMIT 501
)
SELECT t.site,t.host,t.service,to_char(now() AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS'),
    up::float8,down::float8,unknown_time::float8,
    (86400-up-down-unknown_time)::float8,((up+down)*100/86400)::float8,
    (up*100/nullif(up+down,0))::float8
FROM targets t CROSS JOIN LATERAL (
    SELECT coalesce(sum(duration) FILTER (WHERE state IN ('OK','WARN')),0) AS up,
           coalesce(sum(duration) FILTER (WHERE state='CRIT'),0) AS down,
           coalesce(sum(duration) FILTER (WHERE state='UNKNOWN'),0) AS unknown_time
    FROM (
        SELECT state,greatest(0,extract(epoch FROM
          least(lead(ts,1,now()) OVER (ORDER BY ts),ts+interval '180 seconds')
          - greatest(ts,now()-interval '24 hours'))) AS duration
        FROM samples WHERE check_id=t.id AND state IS NOT NULL
          AND ts BETWEEN now()-interval '24 hours 180 seconds' AND now()
          AND (SELECT count(*) FROM targets)<=500
    ) spans
) totals ORDER BY t.host,t.service";

fn sla_book(data: Vec<tokio_postgres::Row>, hosts: bool) -> Vec<u8> {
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
        (&host_headers[..], 3usize, "SLA host 24 jam")
    } else {
        (&service_headers[..], 4usize, "SLA layanan 24 jam")
    };
    let mut rows = vec![headers.iter().map(|v| StyledText((*v).into(), 1)).collect()];
    for row in data {
        let mut cells: Vec<_> = (0usize..start).map(|i| Text(row.get(i))).collect();
        for i in start..headers.len() {
            cells.push(row.get::<_, Option<f64>>(i).map_or(Empty, Num));
        }
        rows.push(cells);
    }
    let sheet = Worksheet {
        name: title.into(),
        rows,
    };
    xlsx::build_xlsx_bytes(&[sheet], None)
}

// Align all targets to the same 288 five-minute intervals. Missing values
// stay blank, including targets that have no observations in this window.
const MATRIX: &str = "WITH targets AS (
    SELECT c.id,c.unit,r.pos FROM unnest($3::text[]) WITH ORDINALITY r(name,pos)
    JOIN checks c ON c.service=r.name AND c.site=$1 AND c.host=$2
    JOIN monitored_hosts h ON h.site=c.site AND h.host=c.host
    WHERE c.decision='active' AND h.status='enabled' AND c.unit<>'state'
), points AS (
    SELECT t.pos,date_bin(interval '5 minutes',s.ts,now()) AS stamp,avg(s.value)::float8 AS mean
    FROM targets t JOIN samples s ON s.check_id=t.id AND s.unit=t.unit
    WHERE s.ts>=now()-interval '24 hours' AND s.ts<now()
    GROUP BY 1,2
)
SELECT to_char(b.stamp AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS'),t.unit,p.mean
FROM generate_series(now()-interval '24 hours',now()-interval '5 minutes',
    interval '5 minutes') b(stamp) CROSS JOIN targets t
LEFT JOIN points p ON p.pos=t.pos AND p.stamp=b.stamp
ORDER BY b.stamp,t.pos";

fn matrix(
    data: Vec<tokio_postgres::Row>,
    names: Vec<String>,
    site: String,
    host: String,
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
    let chart = xlsx::NativeLineChartSpec {
        chart_title: format!("Rata-rata 5 menit ({unit})"),
        category_sheet: sheet.name.clone(),
        category_col: "A".into(),
        row_start: 2,
        row_end: 289,
        series: names
            .into_iter()
            .enumerate()
            .map(|(i, title)| xlsx::ChartSeriesRef {
                title,
                sheet_name: sheet.name.clone(),
                col_letter: xlsx::col_index_to_letter(i + 1),
                row_start: 2,
                row_end: 289,
                color_hex: colors[i].into(),
            })
            .collect(),
    };
    let meta = Worksheet {
        name: "Grafik".into(),
        rows: vec![vec![Text(site), Text(host), Text(unit)]],
    };
    xlsx::build_xlsx_bytes(&[sheet], Some((&meta, &[chart])))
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
        services,
    } = selection;
    if services.is_some() != matches!(scope, Scope::RrdMatrix) {
        return Err(Code::BAD_REQUEST);
    }
    if !rustmon::valid_id(&site) || host.as_deref().is_some_and(|v| !rustmon::valid_id(v)) {
        return Err(Code::BAD_REQUEST);
    }
    let permit = export::EXPORTS
        .try_acquire()
        .map_err(|_| Code::TOO_MANY_REQUESTS)?;
    let (sql, name, extra) = match scope {
        Scope::ServiceSla | Scope::HostSla => {
            let hosts = matches!(scope, Scope::HostSla);
            let query = if hosts { host_history::SUMMARY } else { SLA };
            let data = a.db.query(query, &[&site, &host]).await.map_err(db_err)?;
            if data.len() > 500 {
                return Err(Code::PAYLOAD_TOO_LARGE);
            }
            if data.is_empty() {
                return Err(Code::NOT_FOUND);
            }
            let bytes = tokio::task::spawn_blocking(move || {
                let _permit = permit;
                sla_book(data, hosts)
            })
            .await
            .map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
            return Ok(export::attachment(bytes));
        }
        Scope::RrdMatrix => {
            let host = host.ok_or(Code::BAD_REQUEST)?;
            let mut names = Vec::new();
            for name in services.as_deref().unwrap_or_default().split("||") {
                if name.is_empty() || name.len() > 256 || names.len() >= 8 {
                    return Err(Code::BAD_REQUEST);
                }
                if names.iter().any(|v| v == name) {
                    return Err(Code::BAD_REQUEST);
                }
                names.push(name.to_owned());
            }
            if names.len() < 2 {
                return Err(Code::BAD_REQUEST);
            }
            let query = a.db.query(MATRIX, &[&site, &host, &names]).await;
            let data = query.map_err(db_err)?;
            if data.len() != names.len() * 288 {
                return Err(Code::NOT_FOUND);
            }
            let unit: &str = data[0].get(1);
            if data.iter().any(|r| r.get::<_, &str>(1) != unit) {
                return Err(Code::BAD_REQUEST);
            }
            let bytes = tokio::task::spawn_blocking(move || {
                let _permit = permit;
                matrix(data, names, site, host)
            })
            .await
            .map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
            return Ok(export::attachment(bytes));
        }
        Scope::LiveServices => (LIVE, "Status layanan", &["Nilai", "Satuan", "Data"][..]),
        Scope::Alerts => (ALERTS, "Kejadian 24 jam", &["Jenis"][..]),
    };
    let data = a.db.query(sql, &[&site, &host]).await.map_err(db_err)?;
    if data.len() > 10000 {
        return Err(Code::PAYLOAD_TOO_LARGE);
    }
    if data.is_empty() {
        return Err(Code::NOT_FOUND);
    }
    let bytes = tokio::task::spawn_blocking(move || {
        let _permit = permit;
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
            match scope {
                Scope::LiveServices => {
                    cells.push(row.get::<_, Option<f64>>(5).map_or(Empty, Num));
                    cells.push(Text(row.get(6)));
                    cells.push(Text(row.get(7)));
                }
                Scope::Alerts => cells.push(Text(row.get(5))),
                Scope::ServiceSla | Scope::HostSla | Scope::RrdMatrix => unreachable!(),
            }
            rows.push(cells);
        }
        let sheet = Worksheet {
            name: name.into(),
            rows,
        };
        xlsx::build_xlsx_bytes(&[sheet], None)
    })
    .await
    .map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
    Ok(export::attachment(bytes))
}
