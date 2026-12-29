WITH due AS (
 SELECT id FROM monitored_hosts
 WHERE status='enabled' AND mode IN ('pull','hybrid') AND next_poll<=now()
 AND (mode='pull' OR last_seen IS NULL OR last_seen<now()-interval '125 seconds')
 AND ((dynamic_pull_endpoint IS NULL AND site||'/'||host=ANY($1::text[]))
 OR (site=$2 AND dynamic_pull_endpoint IS NOT NULL
 AND NOT (site||'/'||host=ANY($1::text[]))
 AND split_part(dynamic_pull_endpoint,':',2)=ANY($4::text[])
 AND EXISTS (
   SELECT 1 FROM unnest($3::text[]) AS allowed(cidr_text)
   WHERE CASE WHEN pg_input_is_valid(split_part(dynamic_pull_endpoint,':',1),'inet')
   THEN split_part(dynamic_pull_endpoint,':',1)::inet <<= allowed.cidr_text::cidr
    AND (masklen(allowed.cidr_text::cidr)>30 OR
      split_part(dynamic_pull_endpoint,':',1) NOT IN
      (host(network(allowed.cidr_text::cidr)),host(broadcast(allowed.cidr_text::cidr))))
   ELSE false END)))
 ORDER BY next_poll,id LIMIT 16 FOR UPDATE SKIP LOCKED
)
UPDATE monitored_hosts h SET next_poll=now()+interval '60 seconds'
FROM due WHERE h.id=due.id RETURNING h.site,h.host,h.revision,h.dynamic_pull_endpoint
