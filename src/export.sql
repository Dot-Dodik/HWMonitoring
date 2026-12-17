-- One snapshot across all tiers, including a partially compacted interval.
WITH target AS (
 SELECT id,site,host,service,unit,now()-make_interval(secs=>
   -- Accept day counts from legacy callers and seconds from the shared preset resolver.
   CASE WHEN $2::integer IN (1,30,365,1825) THEN $2::integer*86400 ELSE $2::integer END) AS since
 FROM checks WHERE id=$1
), points AS (
 SELECT s.ts,s.value::numeric AS total,1::bigint AS n,s.value AS low,s.value AS high,s.state
 FROM target c JOIN samples s ON s.check_id=c.id AND s.unit=c.unit
 WHERE s.ts>=c.since AND s.ts<=now()
 UNION ALL
 SELECT r.bucket,r.total,r.observations,r.low,r.high,r.state
 FROM target c JOIN sample_rollups r ON r.check_id=c.id AND r.unit=c.unit
 WHERE r.bucket>=c.since AND r.bucket<=now()
), grouped AS (
 SELECT date_bin(make_interval(secs=>$3::integer),ts,timestamptz 'epoch') AS bucket,
        (sum(total)/sum(n))::float8 AS mean,min(low) AS low,max(high) AS high,
        sum(n)::float8 AS samples,coalesce(sum(n) FILTER (WHERE state='CRIT'),0)::float8 AS critical
 FROM points GROUP BY 1
), timeline AS (
 SELECT generate_series(min(bucket),max(bucket),make_interval(secs=>$3::integer)) AS stamp
 FROM grouped
)
SELECT c.site,c.host,c.service,c.unit,to_char(t.stamp AT TIME ZONE 'UTC','YYYY-MM-DD HH24:MI'),
       g.mean,g.low,g.high,g.samples,g.critical
FROM target c CROSS JOIN timeline t LEFT JOIN grouped g ON g.bucket=t.stamp ORDER BY t.stamp
