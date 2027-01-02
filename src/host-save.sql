-- Keep a current, unrevoked identity across an authorized dynamic Pull edit.
-- Pending enrollments, stale/revoked registrations, and mode/status changes
-- must not acquire the new revision. Lock the host first, as enrollment,
-- rotation, revocation and ingestion do.
WITH locked AS MATERIALIZED (
    SELECT id,site,host,revision,mode,status,dynamic_pull_endpoint
    FROM monitored_hosts
    WHERE site=$1 AND host=$2 AND id=$6 AND revision=$7
    FOR UPDATE
), updated AS (
    UPDATE monitored_hosts h
    SET alias=$3,mode=$4,status=$5,revision=h.revision+1,
        pull_endpoint=CASE WHEN $4='pull' THEN coalesce($8,h.pull_endpoint) ELSE NULL END,
        dynamic_pull_endpoint=$9
    FROM locked l WHERE h.id=l.id
    RETURNING h.id,h.site,h.host,h.revision,to_jsonb(h) AS config,
        (l.mode='pull' AND h.mode='pull' AND l.status='enabled' AND h.status='enabled'
         AND l.dynamic_pull_endpoint IS NOT NULL AND h.dynamic_pull_endpoint IS NOT NULL) AS carry
), carried AS (
    UPDATE agent_registrations r SET host_revision=u.revision
    FROM updated u
    WHERE u.carry AND r.host_id=u.id AND r.site=u.site AND r.host=u.host
      AND r.host_revision=u.revision-1 AND r.revoked_at IS NULL
)
SELECT config FROM updated
