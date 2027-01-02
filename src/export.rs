use super::*;
use axum::response::{IntoResponse, Response};
use tokio::sync::Semaphore;
use xlsx::{CellVal::*, ChartSeriesRef, NativeLineChartSpec, Worksheet};

pub(super) static EXPORTS: Semaphore = Semaphore::const_new(2);

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Period {
    days: Option<i32>,
    seconds: Option<i32>,
}

impl Period {
    pub(super) fn from_seconds(seconds: i32) -> Self {
        Self {
            days: None,
            seconds: Some(seconds),
        }
    }

    // The API accepts one duration. SQL always receives elapsed seconds.
    pub fn window(&self) -> Result<(i32, i32)> {
        let span = match (self.days, self.seconds) {
            (Some(days), None) => days.checked_mul(86400).ok_or(Code::BAD_REQUEST)?,
            (None, Some(seconds)) => seconds,
            _ => return Err(Code::BAD_REQUEST),
        };
        let bucket = match span {
            300 | 900 | 1800 | 3600 => 60,
            18000 | 43200 | 86400 => 300,
            604800 | 2592000 => 3600,
            7776000 | 15552000 | 31536000 | 63072000 | 126144000 | 157680000 => 86400,
            _ => return Err(Code::BAD_REQUEST),
        };
        Ok((span, bucket))
    }
}

#[test]
fn preset_windows_are_bounded() {
    let seconds = |n| Period {
        days: None,
        seconds: Some(n),
    };
    let short = [300, 900, 1800, 3600, 18000, 43200, 86400, 604800, 2592000];
    let long = [7776000, 15552000, 31536000, 63072000, 126144000, 157680000];
    for n in short.into_iter().chain(long) {
        let (span, bucket) = seconds(n).window().unwrap();
        assert_eq!(span, n);
        assert!(span / bucket <= 1825);
    }
    assert!(seconds(301).window().is_err());
    let mut ambiguous = seconds(300);
    ambiguous.days = Some(1);
    assert!(ambiguous.window().is_err());
    ambiguous.seconds = None;
    ambiguous.days = Some(i32::MAX);
    assert!(ambiguous.window().is_err());
}

pub async fn download(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Query(period): Query<Period>,
) -> Result<Response> {
    user.require(Role::Viewer)?;
    Ok(attachment(generate(&a.db, id, period).await?))
}

async fn generate(db: &Client, id: i64, period: Period) -> Result<Vec<u8>> {
    let (span, seconds) = period.window()?;
    let permit = EXPORTS.try_acquire().map_err(|_| Code::TOO_MANY_REQUESTS)?;
    let sql = include_str!("export.sql");
    let rows = db
        .query(sql, &[&id, &span, &seconds])
        .await
        .map_err(db_err)?;
    if rows.is_empty() && span != 86400 {
        return Err(Code::NOT_FOUND);
    }
    let detail = if span == 86400 {
        let row = db
            .query_opt(include_str!("detail.sql"), &[&id])
            .await
            .map_err(db_err)?
            .ok_or(Code::NOT_FOUND)?;
        Some(row.get::<_, Value>(0))
    } else {
        None
    };
    let bytes = tokio::task::spawn_blocking(move || {
        let _permit = permit;
        workbook(rows, detail)
    })
    .await
    .map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
    Ok(bytes)
}

pub(super) fn attachment(bytes: Vec<u8>) -> Response {
    let mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
    let headers = [
        ("content-type", mime),
        ("content-disposition", "attachment; filename=rustmon.xlsx"),
        ("cache-control", "private, no-store"),
    ];
    (headers, bytes).into_response()
}

fn measured(span: &Value) -> xlsx::CellVal {
    match (span["up_seconds"].as_f64(), span["down_seconds"].as_f64()) {
        (Some(up), Some(down)) => Num(up + down),
        _ => Empty,
    }
}

fn summary_sheet(detail: &Value) -> Worksheet {
    let sla = &detail["sla"];
    let check = &detail["check"];
    let number = |key: &str| sla[key].as_f64().map_or(Empty, Num);
    let label = |name: &str| StyledText(name.into(), 1);
    let end = sla["end"].as_str().unwrap_or_default();
    let field = |key: &str| Text(check[key].as_str().unwrap_or_default().into());
    let mut sheet = Worksheet {
        name: "Ringkasan SLA".into(),
        rows: vec![
            vec![label("Site"), field("site")],
            vec![label("Host"), field("host")],
            vec![label("Layanan"), field("service")],
            vec![label("Akhir (ISO 8601)"), Text(end.into())],
            vec![label("Jendela (detik)"), number("window_seconds")],
            vec![label("Tersedia (detik)"), number("up_seconds")],
            vec![label("Gangguan (detik)"), number("down_seconds")],
            vec![label("UNKNOWN (detik)"), number("unknown_state_seconds")],
            vec![label("Jeda data (detik)"), number("gap_seconds")],
            vec![label("Terukur (detik)"), measured(sla)],
            vec![label("Cakupan (%)"), number("coverage_pct")],
            vec![label("Ketersediaan (%)"), number("availability_pct")],
            vec![label("Tanpa data = UNKNOWN + jeda")],
            vec![label("Ketersediaan kosong bila waktu terukur nol")],
            vec![label("Maintenance (dtk)"), number("maintenance_seconds")],
            vec![
                label("CRIT saat maintenance (dtk)"),
                number("maintenance_down_seconds"),
            ],
            vec![
                label("Terukur di luar maintenance (dtk)"),
                number("outside_measured_seconds"),
            ],
            vec![
                label("Ketersediaan di luar maintenance (%)"),
                number("outside_availability_pct"),
            ],
            vec![label("SLA utama tetap mencakup maintenance")],
            vec![
                label(
                    sla["office_schedule"]["label"]
                        .as_str()
                        .unwrap_or("Sen–Jum 08:00–17:00"),
                ),
                label("Jendela (dtk)"),
                label("Tersedia (dtk)"),
                label("Gangguan (dtk)"),
                label("UNKNOWN (dtk)"),
                label("Jeda (dtk)"),
                label("Maintenance (dtk)"),
                label("Terukur (dtk)"),
                label("Ketersediaan (%)"),
            ],
        ],
    };
    for zone in ["WIB", "WITA", "WIT"] {
        let period = &sla["office_hours"][zone];
        let value = |key: &str| period[key].as_f64().map_or(Empty, Num);
        sheet.rows.push(vec![
            label(zone),
            value("window_seconds"),
            value("up_seconds"),
            value("down_seconds"),
            value("unknown_state_seconds"),
            value("gap_seconds"),
            value("maintenance_seconds"),
            value("measured_seconds"),
            value("availability_pct"),
        ]);
    }
    sheet
}

fn hourly_sheet(detail: &Value) -> Worksheet {
    let headings = [
        "Mulai (ISO 8601)",
        "Tersedia (detik)",
        "Gangguan (detik)",
        "Tanpa data (detik)",
        "Cakupan (%)",
        "Ketersediaan (%)",
        "UNKNOWN (detik)",
        "Jeda data (detik)",
        "Terukur (detik)",
        "Maintenance (detik)",
        "CRIT saat maintenance (detik)",
        "Terukur di luar maintenance (detik)",
        "Ketersediaan di luar maintenance (%)",
    ];
    let mut rows = vec![headings.map(|s| StyledText(s.into(), 1)).to_vec()];
    if let Some(hours) = detail["sla"]["hours"].as_array() {
        for hour in hours {
            let number = |key: &str| hour[key].as_f64().map_or(Empty, Num);
            rows.push(vec![
                Text(hour["start"].as_str().unwrap_or_default().into()),
                number("up_seconds"),
                number("down_seconds"),
                number("unknown_seconds"),
                number("coverage_pct"),
                number("availability_pct"),
                number("unknown_state_seconds"),
                number("gap_seconds"),
                measured(hour),
                number("maintenance_seconds"),
                number("maintenance_down_seconds"),
                number("outside_measured_seconds"),
                number("outside_availability_pct"),
            ]);
        }
    }
    Worksheet {
        name: "SLA 24 jam".into(),
        rows,
    }
}

fn workbook(data: Vec<tokio_postgres::Row>, detail: Option<Value>) -> Vec<u8> {
    if let ([], Some(snapshot)) = (data.as_slice(), detail.as_ref()) {
        let sheets = [hourly_sheet(snapshot), summary_sheet(snapshot)];
        return xlsx::build_xlsx_bytes(&sheets, None);
    }
    let first = &data[0];
    let meta = Worksheet {
        name: "Grafik".into(),
        rows: vec![
            ["Site", "Host", "Layanan", "Satuan"]
                .map(|s| StyledText(s.into(), 1))
                .to_vec(),
            (0usize..4).map(|i| Text(first.get(i))).collect(),
        ],
    };
    let mut rows = vec![["UTC", "Rata-rata", "Min", "Maks", "Sampel", "CRIT"]
        .map(|s| StyledText(s.into(), 1))
        .to_vec()];
    for row in data {
        let stamp: String = row.get(4);
        let Some(critical) = row.get::<_, Option<f64>>(9) else {
            rows.push(vec![Text(stamp), Empty, Empty, Empty, Empty, Empty]);
            continue;
        };
        rows.push(vec![
            Text(stamp),
            Num(row.get(5)),
            Num(row.get(6)),
            Num(row.get(7)),
            Num(row.get(8)),
            if critical > 0.0 {
                StyledNum(critical, 4)
            } else {
                Num(0.0)
            },
        ]);
    }
    let end = rows.len();
    let sheet = Worksheet {
        name: "Data".into(),
        rows,
    };
    let chart = NativeLineChartSpec {
        chart_title: "Riwayat pengukuran (UTC)".into(),
        category_sheet: sheet.name.clone(),
        category_col: "A".into(),
        row_start: 2,
        row_end: end,
        series: [
            ("Rata-rata", "B", "147D92"),
            ("Min", "C", "649B63"),
            ("Maks", "D", "C65F32"),
        ]
        .map(|(label, col, color)| ChartSeriesRef {
            title: label.into(),
            sheet_name: sheet.name.clone(),
            col_letter: col.into(),
            row_start: 2,
            row_end: end,
            color_hex: color.into(),
        })
        .to_vec(),
    };
    let mut sheets = vec![sheet];
    if let Some(detail) = detail {
        sheets.push(hourly_sheet(&detail));
        sheets.push(summary_sheet(&detail));
    }
    xlsx::build_xlsx_bytes(&sheets, Some((&meta, &[chart])))
}

pub async fn latest(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Query(period): Query<Period>,
) -> Result<Response> {
    user.require(Role::Viewer)?;
    let (span, _) = period.window()?;
    let days = span / 86400;
    if !matches!(days, 1 | 30 | 365 | 1825) {
        return Err(Code::BAD_REQUEST);
    }
    let sql = "SELECT workbook FROM report_schedule
        WHERE check_id=$1 AND days=$2 AND workbook IS NOT NULL";
    let db = &a.db;
    let row = db
        .query_opt(sql, &[&id, &days])
        .await
        .map_err(db_err)?
        .ok_or(Code::NOT_FOUND)?;
    Ok(attachment(row.get(0)))
}

async fn run_one(db: &Client) -> std::result::Result<bool, tokio_postgres::Error> {
    let claim = include_str!("claim-report.sql");
    let Some(row) = db.query_opt(claim, &[]).await? else {
        return Ok(false);
    };
    let id: i64 = row.get(0);
    let generation: i64 = row.get(3);
    let period = Period {
        days: Some(row.get(2)),
        seconds: None,
    };
    let result = generate(db, row.get(1), period).await.ok();
    let save = include_str!("save-report.sql");
    db.execute(save, &[&id, &generation, &result]).await?;
    Ok(true)
}

pub async fn schedule() {
    loop {
        let db = ingestion::connect().await;
        loop {
            match run_one(&db).await {
                Ok(true) => continue,
                Ok(false) => {}
                Err(e) => {
                    db_err(e);
                    break;
                }
            }
            tokio::time::sleep(Duration::from_secs(2)).await;
        }
        tokio::time::sleep(Duration::from_secs(5)).await;
    }
}
