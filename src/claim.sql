WITH due AS (
 SELECT id FROM monitored_hosts
 WHERE status='enabled' AND mode IN ('pull','hybrid') AND next_poll<=now()
 AND (mode='pull' OR last_seen IS NULL OR last_seen<now()-interval '125 seconds')
 AND ((dynamic_pull_endpoint IS NULL AND site||'/'||host=ANY($1::text[]))
 OR (dynamic_pull_endpoint=ANY($3::text[]) AND site=$2 AND NOT (site||'/'||host=ANY($1::text[]))))
 ORDER BY next_poll,id LIMIT 16 FOR UPDATE SKIP LOCKED
)
UPDATE monitored_hosts h SET next_poll=now()+interval '60 seconds'
FROM due WHERE h.id=due.id RETURNING h.site,h.host,h.revision,h.dynamic_pull_endpoint
