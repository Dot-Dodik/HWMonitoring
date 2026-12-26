use super::*;
use axum::response::{IntoResponse, Response};

pub const MIGRATION: &str = "
    CREATE SEQUENCE rule_activation_seq;
    CREATE TABLE rule_history (
        activation bigint NOT NULL, check_id bigint NOT NULL,
        actor text NOT NULL, created timestamptz NOT NULL DEFAULT now(),
        site text NOT NULL, host text NOT NULL, service text NOT NULL, unit text NOT NULL,
        revision bigint NOT NULL, old_warn float8, old_crit float8,
        new_warn float8, new_crit float8, restored_from bigint,
        PRIMARY KEY (activation, check_id)
    );
    CREATE INDEX rule_history_recent ON rule_history(check_id, activation DESC);";

pub async fn history(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
) -> Result<Json<Vec<Value>>> {
    user.require(Role::Admin)?;
    let sql = "WITH recent AS (
        SELECT activation FROM rule_history WHERE check_id=$1 ORDER BY activation DESC LIMIT 20
      )
      SELECT jsonb_build_object(
        'activation',h.activation,'actor',h.actor,'created',h.created,
        'restored_from',h.restored_from,
        'available',bool_and(c.id IS NOT NULL AND c.rule_revision=h.revision AND c.unit=h.unit),
        'items',jsonb_agg(jsonb_build_object(
            'id',h.check_id,'site',h.site,'host',h.host,'service',h.service,'unit',h.unit,
            'revision',h.revision,'old_warn',h.old_warn,'old_crit',h.old_crit,
            'new_warn',h.new_warn,'new_crit',h.new_crit) ORDER BY h.check_id))
      FROM recent JOIN rule_history h USING(activation)
      LEFT JOIN checks c ON c.id=h.check_id
      GROUP BY h.activation,h.actor,h.created,h.restored_from ORDER BY h.activation DESC";
    let rows = a.db.query(sql, &[&id]).await.map_err(db_err)?;
    Ok(Json(rows.iter().map(|row| row.get(0)).collect()))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Rule {
    unit: String,
    revision: i64,
    warn: Option<f64>,
    crit: Option<f64>,
}
fn valid(v: &Rule) -> bool {
    valid_limits(&v.unit, v.warn, v.crit)
}

pub(super) fn valid_limits(unit: &str, warn: Option<f64>, crit: Option<f64>) -> bool {
    let range = match unit {
        "%" => 0.0..=100.0,
        "dBm" => -200.0..=100.0,
        "°C" => -273.15..=10000.0,
        "s" | "ms" => 0.0..=1e15,
        _ => return false,
    };
    match (warn, crit) {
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
    Restore { restore: i64 },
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
    let mut source: Option<i64> = None;
    let changes = match request {
        Request::Restore { restore } => {
            // Never trust client-supplied old thresholds or a subset of the batch.
            let sql = "SELECT check_id,unit,revision,old_warn,old_crit
                FROM rule_history WHERE activation=$1 ORDER BY (check_id=$2) DESC,check_id LIMIT 51";
            let rows = a.db.query(sql, &[&restore, &id]).await.map_err(db_err)?;
            if rows.first().map(|r| r.get::<_, i64>(0)) != Some(id) {
                return Err(Code::NOT_FOUND);
            }
            source = Some(restore);
            rows.iter()
                .map(|r| Change {
                    id: r.get(0),
                    rule: Rule {
                        unit: r.get(1),
                        revision: r.get(2),
                        warn: r.get(3),
                        crit: r.get(4),
                    },
                })
                .collect()
        }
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
        SELECT c.id,c.site,c.host,c.service,c.unit,
          CASE WHEN c.rule_unit=c.unit THEN c.rule_warn END AS old_warn,
          CASE WHEN c.rule_unit=c.unit THEN c.rule_crit END AS old_crit
        FROM checks c JOIN draft d ON c.id=d.id
        WHERE c.unit=d.unit AND c.rule_revision=d.revision
        ORDER BY c.id FOR UPDATE OF c
      ), batch AS MATERIALIZED (
        SELECT nextval('rule_activation_seq') AS activation
      ), changed AS (
      UPDATE checks c SET rule_warn=d.warn, rule_crit=d.crit,
        rule_unit=CASE WHEN d.warn IS NULL THEN NULL ELSE c.unit END,
        rule_revision=c.rule_revision+1
      FROM draft d JOIN locked l USING(id)
      WHERE c.id=d.id AND (SELECT count(*) FROM locked)=(SELECT count(*) FROM draft)
      RETURNING c.id,c.rule_revision,c.rule_warn,c.rule_crit
      )
      INSERT INTO rule_history(activation,check_id,actor,site,host,service,unit,revision,
                               old_warn,old_crit,new_warn,new_crit,restored_from)
      SELECT batch.activation,l.id,$2,l.site,l.host,l.service,l.unit,c.rule_revision,
             l.old_warn,l.old_crit,c.rule_warn,c.rule_crit,$3
      FROM changed c JOIN locked l USING(id) CROSS JOIN batch";
    let n =
        a.db.execute(sql, &[&params, &user.actor, &source])
            .await
            .map_err(db_err)?;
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
