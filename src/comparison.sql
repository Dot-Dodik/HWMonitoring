-- Two adjacent half-open windows on a shared clock. Each rollup contributes
-- its total and observation count exactly once, at its stored bucket start.
WITH target AS (
 SELECT id,unit,now() AS finish,
        make_interval(secs=>$2::integer) AS span,
        make_interval(secs=>$3::integer) AS step
 FROM checks WHERE id=$1
), raw AS (
 SELECT s.ts,s.value::numeric AS total,1::bigint AS n,s.value AS low,s.value AS high
 FROM target t JOIN samples s ON s.check_id=t.id AND s.unit=t.unit
 WHERE s.ts>=t.finish-2*t.span AND s.ts<t.finish AND s.value IS NOT NULL
 UNION ALL
 SELECT r.bucket,r.total,r.observations,r.low,r.high
 FROM target t JOIN sample_rollups r ON r.check_id=t.id AND r.unit=t.unit
 WHERE r.bucket>=t.finish-2*t.span AND r.bucket<t.finish AND r.observations>0
), grouped AS (
 SELECT date_bin(t.step,r.ts,t.finish) AS stamp,
        (sum(r.total)/sum(r.n))::float8 AS mean,min(r.low) AS low,max(r.high) AS high,
        sum(r.n)::bigint AS samples
 FROM raw r CROSS JOIN target t GROUP BY 1
)
SELECT t.unit,b.stamp<t.finish-t.span,
       to_char(b.stamp AT TIME ZONE 'UTC','YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
       g.mean,g.low,g.high,coalesce(g.samples,0)
FROM target t CROSS JOIN LATERAL generate_series(t.finish-2*t.span,t.finish-t.step,t.step) b(stamp)
LEFT JOIN grouped g ON g.stamp=b.stamp ORDER BY b.stamp
