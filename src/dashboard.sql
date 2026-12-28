-- Aggregate active checks by host and state before joining enabled hosts:
-- the grouped relation is much smaller than the service inventory for
-- ordinary mixed-state fleets. Inline the filtered path so selective
-- searches can filter before the host join. One statement/snapshot.
WITH scoped AS NOT MATERIALIZED (
 SELECT c.id,c.site,c.host,c.service,c.state,c.seen,c.ack<>'' AS acked
 FROM checks c JOIN monitored_hosts h USING(site,host)
 WHERE h.status='enabled' AND c.decision='active' AND ($1='' OR c.site=$1)
), check_groups AS (
 -- No per-service host join for summary. A host may have many checks
 -- but only a few distinct states. Keep even legacy states verbatim.
 SELECT site,host,state,count(*) AS n,max(seen) AS last_seen
 FROM checks WHERE decision='active' AND ($1='' OR site=$1)
 GROUP BY site,host,state
), enabled_groups AS MATERIALIZED (
 SELECT g.* FROM check_groups g JOIN monitored_hosts h USING(site,host)
 WHERE h.status='enabled'
), hosts AS (
 SELECT max(last_seen)<now()-interval '180 seconds' AS stale
 FROM enabled_groups GROUP BY site,host
), states AS (
 SELECT state,sum(n)::bigint AS n FROM enabled_groups GROUP BY state
), filtered AS (
 SELECT id,site,host,service,
   CASE state WHEN 'CRIT' THEN 0 WHEN 'WARN' THEN 1 WHEN 'UNKNOWN' THEN 2 ELSE 3 END AS priority
 FROM scoped
 WHERE ($2='' OR state=$2 OR ($2='ACK' AND acked) OR ($2='PROBLEM' AND state<>'OK'))
 AND ($3='' OR strpos(lower(host||' '||service),lower($3))>0)
), page AS (
 SELECT * FROM filtered ORDER BY priority,site,host,service LIMIT 50 OFFSET $4
)
SELECT jsonb_build_object(
 'sites',(SELECT coalesce(jsonb_agg(DISTINCT site),'[]') FROM monitored_hosts WHERE status='enabled'),
 -- Count enabled hosts without active services separately from stale reports.
 'pending_hosts',(SELECT count(*) FROM monitored_hosts
                  WHERE status='enabled' AND ($1='' OR site=$1))-h.total,
 'hosts',h.total,'stale',h.stale,'services',s.total,'states',s.totals,
 'matches',(SELECT count(*) FROM filtered),
 'rows',(SELECT coalesce(jsonb_agg(
    to_jsonb(c) || jsonb_build_object('age',floor(extract(epoch FROM now()-c.seen))::bigint)
    ORDER BY p.priority,p.site,p.host,p.service),'[]')
    FROM page p JOIN checks c ON c.id=p.id))
FROM (SELECT count(*) AS total,count(*) FILTER(WHERE stale) AS stale FROM hosts) h
CROSS JOIN (SELECT coalesce(sum(n),0)::bigint AS total,
 coalesce(jsonb_object_agg(state,n),'{}') AS totals FROM states) s
