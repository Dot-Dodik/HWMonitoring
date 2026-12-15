use super::*;
use axum::response::{IntoResponse, Response};
use tokio::sync::Semaphore;
use xlsx::{CellVal::*, ChartSeriesRef, NativeLineChartSpec, Worksheet};

static EXPORTS: Semaphore = Semaphore::const_new(2);

#[derive(Deserialize)]
pub struct Period {
    days: i32,
}

pub async fn download(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Query(period): Query<Period>,
) -> Result<Response> {
    user.require(Role::Viewer)?;
    Ok(attachment(generate(&a.db, id, period.days).await?))
}

async fn generate(db: &Client, id: i64, days: i32) -> Result<Vec<u8>> {
    let seconds: i32 = match days {
        1 => 300,
        30 => 3600,
        365 | 1825 => 86400,
        _ => return Err(Code::BAD_REQUEST),
    };
    let permit = EXPORTS.try_acquire().map_err(|_| Code::TOO_MANY_REQUESTS)?;
    let sql = include_str!("export.sql");
    let rows = db
        .query(sql, &[&id, &days, &seconds])
        .await
        .map_err(db_err)?;
    if rows.is_empty() {
        return Err(Code::NOT_FOUND);
    }
    let detail = if days == 1 {
        let row = db
            .query_one(include_str!("detail.sql"), &[&id])
            .await
            .map_err(db_err)?;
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

fn attachment(bytes: Vec<u8>) -> Response {
    let mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
    let headers = [
        ("content-type", mime),
        ("content-disposition", "attachment; filename=rustmon.xlsx"),
        ("cache-control", "private, no-store"),
    ];
    (headers, bytes).into_response()
}

fn hourly_sheet(detail: &Value) -> Worksheet {
    let headings = [
        "Mulai (ISO 8601)",
        "Tersedia (detik)",
        "Gangguan (detik)",
        "Tanpa data (detik)",
        "Cakupan (%)",
        "Ketersediaan (%)",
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
            ]);
        }
    }
    Worksheet {
        name: "SLA 24 jam".into(),
        rows,
    }
}

fn workbook(data: Vec<tokio_postgres::Row>, detail: Option<Value>) -> Vec<u8> {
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
    let sql = "SELECT workbook FROM report_schedule
        WHERE check_id=$1 AND days=$2 AND workbook IS NOT NULL";
    let row =
        a.db.query_opt(sql, &[&id, &period.days])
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
    let result = generate(db, row.get(1), row.get(2)).await.ok();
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
