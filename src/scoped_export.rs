use super::*;
use xlsx::{CellVal::*, Worksheet};

#[derive(Deserialize)]
#[serde(rename_all = "snake_case")]
enum Scope {
    LiveServices,
    Alerts,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Selection {
    scope: Scope,
    site: String,
    host: Option<String>,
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

pub async fn download(
    State(a): Shared,
    Extension(user): Extension<User>,
    Query(selection): Query<Selection>,
) -> Result<axum::response::Response> {
    user.require(Role::Viewer)?;
    let Selection { scope, site, host } = selection;
    if !rustmon::valid_id(&site) || host.as_deref().is_some_and(|v| !rustmon::valid_id(v)) {
        return Err(Code::BAD_REQUEST);
    }
    let permit = export::EXPORTS
        .try_acquire()
        .map_err(|_| Code::TOO_MANY_REQUESTS)?;
    let (sql, name, extra) = match scope {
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
