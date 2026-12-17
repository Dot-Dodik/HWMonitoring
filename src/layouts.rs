use super::*;
use axum::response::{IntoResponse, Response};

pub const MIGRATION: &str = "
    CREATE TABLE dashboard_layouts (
      id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
      owner text NOT NULL, site text NOT NULL, reader text,
      revision bigint NOT NULL DEFAULT 1, layout jsonb NOT NULL,
      UNIQUE(owner,site)
    );
    CREATE INDEX dashboard_reader ON dashboard_layouts(reader,site) WHERE reader IS NOT NULL;";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Filter {
    site: String,
    id: Option<i64>,
    after: Option<i64>,
}

fn site_ok(site: &str) -> bool {
    site.is_empty() || rustmon::valid_id(site)
}

// Return metadata on discovery. Fetch the layout again for both load and export.
pub async fn list(
    State(a): Shared,
    Extension(user): Extension<User>,
    Query(filter): Query<Filter>,
) -> Result<Response> {
    user.require(Role::Viewer)?;
    let bad_cursor = filter
        .after
        .is_some_and(|id| id <= 0 || filter.id.is_some());
    if !site_ok(&filter.site) || bad_cursor {
        return Err(Code::BAD_REQUEST);
    }
    let sql = "SELECT jsonb_build_object(
        'id',id,'owner',owner,'mine',owner=$1,'site',site,'revision',revision,
        'reader',CASE WHEN owner=$1 THEN reader END,
        'layout',CASE WHEN $3::bigint IS NOT NULL THEN layout END)
      FROM dashboard_layouts
      WHERE site=$2 AND (owner=$1 OR reader=$1) AND ($3 IS NULL OR id=$3)
        AND ($4::bigint IS NULL OR (owner<>$1 AND id>$4))
      ORDER BY (owner=$1) DESC,id LIMIT 100";
    let db = &a.db;
    let params: &[&(dyn tokio_postgres::types::ToSql + Sync)] =
        &[&user.actor, &filter.site, &filter.id, &filter.after];
    let rows = db.query(sql, params).await.map_err(db_err)?;
    if filter.id.is_some() && rows.is_empty() {
        return Err(Code::NOT_FOUND);
    }
    let data: Vec<Value> = rows.iter().map(|row| row.get(0)).collect();
    let headers = [("cache-control", "private, no-store")];
    Ok((headers, Json(data)).into_response())
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Change {
    site: String,
    id: Option<i64>,
    revision: i64,
    reader: Option<String>,
    order: [u8; 4],
    wide: Vec<u8>,
}

fn valid(change: &Change) -> bool {
    if change.wide.len() > 4 {
        return false;
    }
    let mut order = change.order;
    order.sort_unstable();
    let mut wide = change.wide.clone();
    wide.sort_unstable();
    wide.dedup();
    site_ok(&change.site)
        && order == [0, 1, 2, 3]
        && wide.len() == change.wide.len()
        && wide.iter().all(|i| *i < 4)
        && change.reader.as_deref().is_none_or(|name| {
            let fixed = [
                "token/viewer",
                "token/operator",
                "token/admin",
                "local/hwadmin",
            ];
            fixed.contains(&name) || name.strip_prefix("ldap/").is_some_and(rustmon::valid_id)
        })
}

pub async fn save(
    State(a): Shared,
    Extension(user): Extension<User>,
    Json(change): Json<Change>,
) -> Result<Json<Value>> {
    user.require(Role::Admin)?;
    if !valid(&change) || change.reader.as_ref() == Some(&user.actor) {
        return Err(Code::BAD_REQUEST);
    }
    let layout = serde_json::json!({"order":change.order,"wide":change.wide});
    let db = &a.db;
    let owner = &user.actor;
    let site = &change.site;
    let reader = &change.reader;
    let row = match (change.id, change.revision) {
        (None, 0) => {
            let sql = "INSERT INTO dashboard_layouts(owner,site,reader,layout)
              VALUES($1,$2,$3,$4) ON CONFLICT(owner,site) DO NOTHING RETURNING id,revision";
            db.query_opt(sql, &[owner, site, reader, &layout]).await
        }
        (Some(id), rev) if id > 0 && rev > 0 => {
            let sql = "UPDATE dashboard_layouts SET reader=$3,layout=$4,revision=revision+1
              WHERE owner=$1 AND site=$2 AND id=$5 AND revision=$6 RETURNING id,revision";
            let args: &[&(dyn tokio_postgres::types::ToSql + Sync)] =
                &[owner, site, reader, &layout, &id, &rev];
            db.query_opt(sql, args).await
        }
        _ => return Err(Code::BAD_REQUEST),
    };
    let saved = row.map_err(db_err)?.ok_or(Code::CONFLICT)?;
    Ok(Json(serde_json::json!({
        "id":saved.get::<_, i64>(0), "revision":saved.get::<_, i64>(1)
    })))
}
