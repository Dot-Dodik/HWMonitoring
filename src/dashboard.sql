-- Aggregate site totals in one scan. Inline the scoped relation so that a
-- selective service search can filter checks before joining enabled hosts.
-- Read the full service rows only for the requested page. All totals and
-- filtered rows still share PostgreSQL's single-statement snapshot.
WITH scoped AS NOT MATERIALIZED (
 SELECT c.id,c.site,c.host,c.service,c.state,c.seen,c.ack<>'' AS acked
 FROM checks c JOIN monitored_hosts h USING(site,host)
 WHERE h.status='enabled' AND c.decision='active' AND ($1='' OR c.site=$1)
), summary_groups AS MATERIALIZED (
 SELECT site,host,state,GROUPING(state) AS by_host,
   count(*) AS n,max(seen) AS last_seen
 FROM scoped GROUP BY GROUPING SETS ((site,host),(state))
), hosts AS (
 SELECT last_seen<now()-interval '180 seconds' AS stale
 FROM summary_groups WHERE by_host=1
), states AS (
 SELECT state,n FROM summary_groups WHERE by_host=0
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
