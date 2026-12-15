-- Host cards adapted from Dot-Dodik/AddOn-cmk-Rust cmk-noc (MIT, bff7573).
-- Site totals stay independent of filters. One matching service opens detail/ACK.
WITH scoped AS (
 SELECT c.id,c.site,c.host,c.service,c.state,c.seen,c.ack<>'' AS acked,
   CASE c.state WHEN 'CRIT' THEN 0 WHEN 'WARN' THEN 1 WHEN 'UNKNOWN' THEN 2 ELSE 3 END AS priority
 FROM checks c JOIN monitored_hosts h USING(site,host)
 WHERE h.status='enabled' AND c.decision='active' AND ($1='' OR c.site=$1)
), devices AS (
 SELECT site,host,max(seen)<now()-interval '180 seconds' AS stale,
   count(*) AS total,count(*) FILTER(WHERE state='CRIT') AS crit,
   count(*) FILTER(WHERE state='WARN') AS warn,count(*) FILTER(WHERE state='UNKNOWN') AS unknowns,
   min(priority) AS tier
 FROM scoped GROUP BY site,host
), focus AS (
 SELECT DISTINCT ON (site,host) site,host,id,service,state,acked
 FROM scoped
 WHERE ($2='' OR state=$2 OR ($2='ACK' AND acked) OR ($2='PROBLEM' AND state<>'OK'))
   AND strpos(lower(host||' '||service),lower($3))>0
 ORDER BY site,host,priority,acked,service
), cards AS (
 SELECT * FROM devices JOIN focus USING(site,host)
), page AS (
 SELECT * FROM cards ORDER BY stale DESC,tier,crit DESC,warn DESC,site,host LIMIT 50 OFFSET $4
)
SELECT jsonb_build_object(
 'sites',(SELECT coalesce(jsonb_agg(DISTINCT site),'[]') FROM monitored_hosts WHERE status='enabled'),
 'hosts',(SELECT count(*) FROM devices),'stale',(SELECT count(*) FROM devices WHERE stale),
 'services',(SELECT count(*) FROM scoped),
 'states',(SELECT coalesce(jsonb_object_agg(state,n),'{}') FROM (SELECT state,count(*) n FROM scoped GROUP BY state) a),
 'matches',(SELECT count(*) FROM cards),
 'rows',(SELECT coalesce(jsonb_agg(page ORDER BY stale DESC,tier,crit DESC,warn DESC,site,host),'[]') FROM page))
