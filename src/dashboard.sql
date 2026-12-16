-- Keep the shared working set narrow. Read notes, thresholds, maintenance
-- and the rest of each service only for the requested page.
WITH scoped AS (
 SELECT c.id,c.site,c.host,c.service,c.state,c.seen,c.ack<>'' AS acked
 FROM checks c JOIN monitored_hosts h USING(site,host)
 WHERE h.status='enabled' AND c.decision='active' AND ($1='' OR c.site=$1)
), hosts AS (
 SELECT site,host,max(seen)<now()-interval '180 seconds' AS stale
 FROM scoped GROUP BY site,host
), states AS (
 SELECT state,count(*) AS n FROM scoped GROUP BY state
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
