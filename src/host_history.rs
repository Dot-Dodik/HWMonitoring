use super::*;

// Only explicit host observations are evidence. Service health, device
// inventory and the absence of an agent heartbeat do not imply reachability.
pub const MIGRATION: &str = "
CREATE TABLE host_observations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    host_id bigint NOT NULL REFERENCES monitored_hosts(id),
    revision bigint NOT NULL,
    observed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    state text NOT NULL CHECK (state IN ('UP','DOWN','UNREACHABLE','UNKNOWN')),
    actor text NOT NULL
);
CREATE INDEX host_observations_recent ON host_observations(host_id,observed_at,id);
CREATE INDEX host_observations_retention ON host_observations USING brin(observed_at);
CREATE FUNCTION stop_host_observation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO host_observations(host_id,revision,state,actor)
    VALUES (NEW.id,NEW.revision,'UNKNOWN','system/status');
    RETURN NEW;
END $$;
CREATE TRIGGER stop_host_observation AFTER UPDATE OF status ON monitored_hosts
    FOR EACH ROW WHEN (OLD.status='enabled' AND NEW.status<>'enabled')
    EXECUTE FUNCTION stop_host_observation();";

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Observation {
    revision: i64,
    state: String,
}

pub async fn record(
    State(a): Shared,
    Extension(user): Extension<User>,
    Path(id): Path<i64>,
    Json(input): Json<Observation>,
) -> Result<Code> {
    user.require(Role::Admin)?;
    let state = input.state.as_str();
    if !matches!(state, "UP" | "DOWN" | "UNREACHABLE" | "UNKNOWN") {
        return Err(Code::BAD_REQUEST);
    }
    let sql = "WITH target AS MATERIALIZED (
        SELECT id,revision FROM monitored_hosts
        WHERE id=$1 AND revision=$2 AND status='enabled' FOR UPDATE
    )
    INSERT INTO host_observations(host_id,revision,state,actor)
    SELECT id,revision,$3,$4 FROM target";
    let db = &a.db;
    let changed = db
        .execute(sql, &[&id, &input.revision, &input.state, &user.actor])
        .await
        .map_err(db_err)?;
    if changed == 0 {
        return Err(Code::CONFLICT);
    }
    Ok(Code::NO_CONTENT)
}

pub const SUMMARY: &str = "WITH bounds AS (
    SELECT coalesce((($4::text::date+1)::timestamp AT TIME ZONE 'UTC'),now()) AS ends
), targets AS MATERIALIZED (
    SELECT id,site,host FROM monitored_hosts
    WHERE site=$1 AND ($2::text IS NULL OR host=ANY(string_to_array($2,','))) LIMIT 501
)
SELECT t.site,t.host,to_char(b.ends AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI:SS'),
    up::float8,down::float8,unreachable::float8,
    ($3::int-up-down-unreachable)::float8,
    ((up+down+unreachable)*100/$3::int)::float8,
    (up*100/nullif(up+down+unreachable,0))::float8
FROM targets t CROSS JOIN bounds b CROSS JOIN LATERAL (
    SELECT coalesce(sum(duration) FILTER (WHERE state='UP'),0) AS up,
           coalesce(sum(duration) FILTER (WHERE state='DOWN'),0) AS down,
           coalesce(sum(duration) FILTER (WHERE state='UNREACHABLE'),0) AS unreachable
    FROM (
        SELECT state,greatest(0,extract(epoch FROM
          least(lead(observed_at,1,b.ends) OVER (ORDER BY observed_at,id),
                observed_at+interval '180 seconds')
          - greatest(observed_at,b.ends-make_interval(secs=>$3::int)))) AS duration
        FROM host_observations WHERE host_id=t.id
          AND observed_at BETWEEN b.ends-make_interval(secs=>$3::int+180) AND b.ends
          AND (SELECT count(*) FROM targets)<=500
    ) spans
) totals ORDER BY t.host";
