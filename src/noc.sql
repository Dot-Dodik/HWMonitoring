-- Host cards adapted from Dot-Dodik/AddOn-cmk-Rust cmk-noc (MIT, bff7573).
-- Site totals stay independent of filters. One matching service opens detail/ACK.
WITH scoped AS NOT MATERIALIZED (
 SELECT c.id,h.id AS host_id,c.site,c.host,c.service,c.state,c.seen,c.ack<>'' AS acked,
   CASE c.state WHEN 'CRIT' THEN 0 WHEN 'WARN' THEN 1 WHEN 'UNKNOWN' THEN 2 ELSE 3 END AS priority
 FROM checks c JOIN monitored_hosts h USING(site,host)
 WHERE h.status='enabled' AND c.decision='active' AND ($1='' OR c.site=$1)
), hardware_values AS MATERIALIZED (
 -- Evaluate the historical fallback only for hardware checks, not all services.
 SELECT c.site,c.host,c.id,c.service,
   CASE WHEN c.state='UNKNOWN' AND c.seen<now()-interval '180 seconds'
     THEN (SELECT jsonb_build_object('state',s.state,'ts',s.ts,'historical',true)
           FROM samples s WHERE s.check_id=c.id AND s.state IN ('OK','WARN','CRIT')
           AND s.ts>=now()-interval '24 hours' AND s.ts<=now() ORDER BY s.ts DESC LIMIT 1)
     ELSE jsonb_build_object('state',c.state,'ts',c.seen,'historical',false) END AS hardware
 FROM scoped c
 WHERE lower(c.service) IN ('battery','health_battery','storage_health','health_storage')
   OR (left(lower(c.service),15)='storage_health_' AND lower(c.service) ~ '^storage_health_[^[:space:]]')
   OR (split_part(lower(c.service),' ',1) IN ('health_storage','storage_health','health_battery')
       AND lower(c.service) ~ '^(health_storage|storage_health|health_battery) [(]')
), hardware_summary AS (
 SELECT site,host,bool_or(hardware->>'state'='CRIT') AS hardware_critical,
   bool_or(hardware->>'state'='WARN') AS hardware_warning
 FROM hardware_values GROUP BY site,host
), summary_groups AS MATERIALIZED (
 -- Aggregate host metrics and global state counts in one scoped scan.
 -- The small grouped result is reused; never materialize the service inventory.
 SELECT site,host,state,GROUPING(state) AS by_host,
   max(seen)<now()-interval '180 seconds' AS stale,
   count(*) AS total,count(*) FILTER(WHERE state='CRIT') AS crit,
   count(*) FILTER(WHERE state='WARN') AS warn,count(*) FILTER(WHERE state='UNKNOWN') AS unknowns,
   min(priority) AS tier,
   bool_or(($2='' OR state=$2 OR ($2='ACK' AND acked) OR ($2='PROBLEM' AND state<>'OK'))
     AND ($3='' OR strpos(lower(host||' '||service),lower($3))>0)) AS matched
 FROM scoped GROUP BY GROUPING SETS ((site,host),(state))
), host_counts AS (
 SELECT site,host,stale,total,crit,warn,unknowns,
   CASE WHEN lower(host) ~ '(^|[._-])(mikrotik|router|ruijie|reyee|unifi|omada|switch|firewall|server|srv|ap|sw|fw)[0-9]*([._-]|$)' THEN 'INFRA'
        WHEN lower(host) ~ '(^|[._-])(pc|laptop|pda|desktop|notebook)[0-9]*([._-]|$)' THEN 'ENDPOINT'
        ELSE 'UNCLASSIFIED' END AS device_class,
   tier,matched
 FROM summary_groups WHERE by_host=1
), devices AS (
 SELECT h.*,coalesce(a.hardware_critical,false) AS hardware_critical,
   coalesce(a.hardware_warning,false) AS hardware_warning
 FROM host_counts h LEFT JOIN hardware_summary a USING(site,host)
), page AS (
 -- Rank all matching hosts, but resolve the focus service for only the page.
 SELECT site,host,stale,total,crit,warn,unknowns,hardware_critical,hardware_warning,device_class,tier
 FROM devices WHERE matched ORDER BY stale DESC,tier,crit DESC,warn DESC,site,host LIMIT 50 OFFSET $4
), focused AS (
 SELECT p.*,f.id,f.host_id,f.service,f.state,f.acked
 FROM page p CROSS JOIN LATERAL (
   SELECT id,host_id,service,state,acked FROM scoped s
   WHERE s.site=p.site AND s.host=p.host
     AND ($2='' OR state=$2 OR ($2='ACK' AND acked) OR ($2='PROBLEM' AND state<>'OK'))
     AND ($3='' OR strpos(lower(s.host||' '||service),lower($3))>0)
   ORDER BY priority,acked,service LIMIT 1
 ) f
), alarm AS (
 -- The service matching a search can differ from the host's hardware alert.
 SELECT DISTINCT ON (s.site,s.host) s.site,s.host,
   s.hardware || jsonb_build_object('id',s.id,'service',s.service) AS hardware_source
 FROM hardware_values s JOIN page p USING(site,host)
 WHERE s.hardware->>'state' IN ('CRIT','WARN')
 ORDER BY s.site,s.host,(s.hardware->>'state'='CRIT') DESC,
   (s.hardware->>'historical')::boolean,(s.hardware->>'ts')::timestamptz DESC,s.id
), visible AS (
 SELECT p.*,a.hardware_source FROM focused p LEFT JOIN alarm a USING(site,host)
)
SELECT jsonb_build_object(
 'sites',(SELECT coalesce(jsonb_agg(DISTINCT site),'[]') FROM monitored_hosts WHERE status='enabled'),
 'hosts',(SELECT count(*) FROM devices),'stale',(SELECT count(*) FROM devices WHERE stale),
 'health',(SELECT jsonb_build_object(
   'infra',count(*) FILTER(WHERE device_class='INFRA'),
   'endpoints',count(*) FILTER(WHERE device_class='ENDPOINT'),
   'unclassified',count(*) FILTER(WHERE device_class='UNCLASSIFIED'),
   'infra_critical',count(*) FILTER(WHERE device_class='INFRA' AND crit>0),
   'infra_stale',count(*) FILTER(WHERE device_class='INFRA' AND stale),
   'hardware_critical',count(*) FILTER(WHERE hardware_critical),
   'hardware_warning',count(*) FILTER(WHERE hardware_warning AND NOT hardware_critical)
 ) FROM devices),
 'services',(SELECT coalesce(sum(total),0)::bigint FROM summary_groups WHERE by_host=0),
 'states',(SELECT coalesce(jsonb_object_agg(state,total),'{}') FROM summary_groups WHERE by_host=0),
 'matches',(SELECT count(*) FROM devices WHERE matched),
 'rows',(SELECT coalesce(jsonb_agg(visible ORDER BY stale DESC,tier,crit DESC,warn DESC,site,host),'[]') FROM visible))
