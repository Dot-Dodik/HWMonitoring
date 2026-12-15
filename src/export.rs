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
    let seconds: i32 = match period.days {
        1 => 300,
        30 => 3600,
        365 | 1825 => 86400,
        _ => return Err(Code::BAD_REQUEST),
    };
    let permit = EXPORTS.try_acquire().map_err(|_| Code::TOO_MANY_REQUESTS)?;
    let sql = include_str!("export.sql");
    let rows = a
        .db
        .query(sql, &[&id, &period.days, &seconds])
        .await
        .map_err(db_err)?;
    if rows.is_empty() {
        return Err(Code::NOT_FOUND);
    }
    let bytes = tokio::task::spawn_blocking(move || {
        let _permit = permit;
        workbook(rows)
    })
    .await
    .map_err(|_| Code::INTERNAL_SERVER_ERROR)?;
    let mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
    let headers = [
        ("content-type", mime),
        ("content-disposition", "attachment; filename=rustmon.xlsx"),
        ("cache-control", "private, no-store"),
    ];
    Ok((headers, bytes).into_response())
}

fn workbook(data: Vec<tokio_postgres::Row>) -> Vec<u8> {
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
    xlsx::build_xlsx_bytes(&[sheet], Some((&meta, &[chart])))
}
