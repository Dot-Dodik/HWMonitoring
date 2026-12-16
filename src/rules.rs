use super::*;
use axum::response::{IntoResponse, Response};

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Rule {
    unit: String,
    revision: i64,
    warn: Option<f64>,
    crit: Option<f64>,
}
fn valid(v: &Rule) -> bool {
    let range = match v.unit.as_str() {
        "%" => 0.0..=100.0,
        "dBm" => -200.0..=100.0,
        "°C" => -273.15..=10000.0,
        "s" | "ms" => 0.0..=1e15,
        _ => return false,
    };
    match (v.warn, v.crit) {
        (None, None) => true,
        (Some(w), Some(c)) => w != c && range.contains(&w) && range.contains(&c),
        _ => false,
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Change {
    id: i64,
    rule: Rule,
}

#[derive(Deserialize)]
#[serde(untagged, deny_unknown_fields)]
pub enum Request {
    Single(Rule),
    Batch { changes: Vec<Change> },
    Preview { preview: Vec<Change> },
}

pub async fn save(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Json(request): Json<Request>,
) -> Result<Response> {
    user.require(Role::Admin)?;
    let preview = matches!(&request, Request::Preview { .. });
    let changes = match request {
        Request::Single(rule) => vec![Change { id, rule }],
        Request::Batch { changes } | Request::Preview { preview: changes } => changes,
    };
    if changes.len() > 50 || changes.first().map(|c| c.id) != Some(id) {
        return Err(Code::BAD_REQUEST);
    }
    let mut ids = std::collections::HashSet::new();
    let mut draft = Vec::new();
    for Change { id, rule } in changes {
        if id <= 0 || !ids.insert(id) || !valid(&rule) {
            return Err(Code::BAD_REQUEST);
        }
        draft.push(serde_json::json!({
            "id": id, "unit": rule.unit, "revision": rule.revision,
            "warn": rule.warn, "crit": rule.crit
        }));
    }
    let count = draft.len();
    let params = Value::Array(draft);
    if preview {
        // A single snapshot, using the ingestion evaluator. Never infer agent
        // status after a reset from the already overridden stored state.
        let sql = "SELECT jsonb_build_object(
            'id',c.id,'site',c.site,'host',c.host,'service',c.service,
            'value',c.value,'unit',c.unit,'seen',c.seen,'revision',c.rule_revision,
            'current',c.state,'pending',CASE
              WHEN d.warn IS NULL THEN NULL
              WHEN c.state='UNKNOWN' OR c.value IS NULL OR c.misses>0 THEN 'UNKNOWN'
              ELSE evaluate_rule(c.value,c.state,d.warn,d.crit) END)
          FROM jsonb_to_recordset($1::jsonb) AS d(
            id bigint, unit text, revision bigint, warn float8, crit float8)
          JOIN checks c ON c.id=d.id AND c.unit=d.unit AND c.rule_revision=d.revision
          ORDER BY c.site,c.host,c.service,c.id";
        let rows = a.db.query(sql, &[&params]).await.map_err(db_err)?;
        if rows.len() != count {
            return Err(Code::CONFLICT);
        }
        let items: Vec<Value> = rows.iter().map(|row| row.get(0)).collect();
        return Ok(Json(items).into_response());
    }
    // Lock in deterministic order. A stale or missing target blocks every write.
    let sql = "WITH draft AS (
        SELECT * FROM jsonb_to_recordset($1::jsonb) AS d(
          id bigint, unit text, revision bigint, warn float8, crit float8)
      ), locked AS MATERIALIZED (
        SELECT c.id FROM checks c JOIN draft d ON c.id=d.id
        WHERE c.unit=d.unit AND c.rule_revision=d.revision
        ORDER BY c.id FOR UPDATE OF c
      )
      UPDATE checks c SET rule_warn=d.warn, rule_crit=d.crit,
        rule_unit=CASE WHEN d.warn IS NULL THEN NULL ELSE c.unit END,
        rule_revision=c.rule_revision+1
      FROM draft d JOIN locked l USING(id)
      WHERE c.id=d.id AND (SELECT count(*) FROM locked)=(SELECT count(*) FROM draft)";
    let n = a.db.execute(sql, &[&params]).await.map_err(db_err)?;
    if n == 0 {
        return Err(Code::CONFLICT);
    }
    Ok(Code::NO_CONTENT.into_response())
}
pub async fn list(State(a): Shared, Extension(user): Extension<User>) -> Result<Json<Value>> {
    user.require(Role::Viewer)?;
    let row =
        a.db.query_one(
            "SELECT jsonb_build_object(
      'unread',(SELECT count(*) FROM notifications WHERE read_at IS NULL),
      'items',(SELECT coalesce(jsonb_agg(x ORDER BY (read_at IS NULL) DESC,id DESC),'[]') FROM
        (SELECT n.*,c.site,c.host,c.service FROM notifications n JOIN checks c ON c.id=n.check_id
          ORDER BY (read_at IS NULL) DESC,n.id DESC LIMIT 50) x))",
            &[],
        )
        .await
        .map_err(db_err)?;
    Ok(Json(row.get(0)))
}
pub async fn read(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
) -> Result<Code> {
    user.require(Role::Operator)?;
    let n =
        a.db.execute(
            "UPDATE notifications SET read_at=coalesce(read_at,now()) WHERE id=$1",
            &[&id],
        )
        .await
        .map_err(db_err)?;
    if n == 0 {
        return Err(Code::NOT_FOUND);
    }
    Ok(Code::NO_CONTENT)
}
