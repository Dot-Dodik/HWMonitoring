-- Host cards adapted from Dot-Dodik/AddOn-cmk-Rust cmk-noc (MIT, bff7573).
-- Site totals stay independent of filters. One matching service opens detail/ACK.
WITH scoped AS (
 SELECT c.id,h.id AS host_id,c.site,c.host,c.service,c.state,c.seen,c.ack<>'' AS acked,
   CASE WHEN lower(c.service) IN ('battery','health_battery','storage_health','health_storage')
     OR lower(c.service) ~ '^storage_health_[^[:space:]]'
     OR lower(c.service) ~ '^(health_storage|storage_health|health_battery) [(]'
     THEN CASE WHEN c.state='UNKNOWN' AND c.seen<now()-interval '180 seconds'
       THEN (SELECT jsonb_build_object('state',s.state,'ts',s.ts,'historical',true)
             FROM samples s WHERE s.check_id=c.id AND s.state IN ('OK','WARN','CRIT')
             AND s.ts>=now()-interval '24 hours' AND s.ts<=now() ORDER BY s.ts DESC LIMIT 1)
       ELSE jsonb_build_object('state',c.state,'ts',c.seen,'historical',false) END END AS hardware,
   CASE c.state WHEN 'CRIT' THEN 0 WHEN 'WARN' THEN 1 WHEN 'UNKNOWN' THEN 2 ELSE 3 END AS priority
 FROM checks c JOIN monitored_hosts h USING(site,host)
 WHERE h.status='enabled' AND c.decision='active' AND ($1='' OR c.site=$1)
), devices AS (
 SELECT site,host,max(seen)<now()-interval '180 seconds' AS stale,
   count(*) AS total,count(*) FILTER(WHERE state='CRIT') AS crit,
   count(*) FILTER(WHERE state='WARN') AS warn,count(*) FILTER(WHERE state='UNKNOWN') AS unknowns,
   coalesce(bool_or(hardware->>'state'='CRIT'),false) AS hardware_critical,
   coalesce(bool_or(hardware->>'state'='WARN'),false) AS hardware_warning,
   CASE WHEN lower(host) ~ '(^|[._-])(mikrotik|router|ruijie|reyee|unifi|omada|switch|firewall|server|srv|ap|sw|fw)[0-9]*([._-]|$)' THEN 'INFRA'
        WHEN lower(host) ~ '(^|[._-])(pc|laptop|pda|desktop|notebook)[0-9]*([._-]|$)' THEN 'ENDPOINT'
        ELSE 'UNCLASSIFIED' END AS device_class,
   min(priority) AS tier
 FROM scoped GROUP BY site,host
), focus AS (
 SELECT DISTINCT ON (site,host) site,host,id,host_id,service,state,acked
 FROM scoped
 WHERE ($2='' OR state=$2 OR ($2='ACK' AND acked) OR ($2='PROBLEM' AND state<>'OK'))
   AND strpos(lower(host||' '||service),lower($3))>0
 ORDER BY site,host,priority,acked,service
), cards AS (
 SELECT * FROM devices JOIN focus USING(site,host)
), page AS (
 SELECT * FROM cards ORDER BY stale DESC,tier,crit DESC,warn DESC,site,host LIMIT 50 OFFSET $4
), alarm AS (
 -- The service matching a search can differ from the host's hardware alert.
 SELECT DISTINCT ON (s.site,s.host) s.site,s.host,
   s.hardware || jsonb_build_object('id',s.id,'service',s.service) AS hardware_source
 FROM scoped s JOIN page p USING(site,host)
 WHERE s.hardware->>'state' IN ('CRIT','WARN')
 ORDER BY s.site,s.host,(s.hardware->>'state'='CRIT') DESC,
   (s.hardware->>'historical')::boolean,(s.hardware->>'ts')::timestamptz DESC,s.id
), visible AS (
 SELECT p.*,a.hardware_source FROM page p LEFT JOIN alarm a USING(site,host)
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
 'services',(SELECT count(*) FROM scoped),
 'states',(SELECT coalesce(jsonb_object_agg(state,n),'{}') FROM (SELECT state,count(*) n FROM scoped GROUP BY state) a),
 'matches',(SELECT count(*) FROM cards),
 'rows',(SELECT coalesce(jsonb_agg(visible ORDER BY stale DESC,tier,crit DESC,warn DESC,site,host),'[]') FROM visible))
