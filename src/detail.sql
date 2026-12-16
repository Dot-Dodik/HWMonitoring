WITH timeline AS (
 SELECT ts, state, lead(ts, 1, now()) OVER (ORDER BY ts) AS until_ts
 FROM samples
 WHERE check_id=$1 AND state IS NOT NULL
 AND ts BETWEEN now()-interval '24 hours 180 seconds' AND now()
), spans AS (
 SELECT state, greatest(ts, now()-interval '24 hours') AS started,
        least(until_ts, ts+interval '180 seconds') AS stopped
 FROM timeline
 WHERE state IN ('OK','WARN','CRIT','UNKNOWN') AND until_ts > now()-interval '24 hours'
), pieces AS (
 -- A measured span lasts at most 180 seconds and can cross one hour boundary.
 SELECT bucket, state, extract(epoch FROM
   least(stopped,bucket+interval '1 hour') - greatest(started,bucket)) AS seconds
 FROM spans CROSS JOIN LATERAL generate_series(
   date_bin(interval '1 hour',started,now()),stopped-interval '1 microsecond',
   interval '1 hour') AS buckets(bucket)
 WHERE stopped > started
), hourly AS (
 SELECT bucket,
        coalesce(sum(seconds) FILTER (WHERE state IN ('OK','WARN')),0) AS up,
        coalesce(sum(seconds) FILTER (WHERE state='CRIT'),0) AS down,
        coalesce(sum(seconds) FILTER (WHERE state='UNKNOWN'),0) AS explicit_unknown
 FROM generate_series(now()-interval '24 hours',now()-interval '1 hour',
                      interval '1 hour') AS hours(bucket)
 LEFT JOIN pieces USING(bucket)
 GROUP BY bucket
), totals AS (
 SELECT sum(up) AS up, sum(down) AS down, sum(explicit_unknown) AS explicit_unknown,
        jsonb_agg(jsonb_build_object(
          'start', bucket, 'up_seconds', up, 'down_seconds', down,
          'unknown_state_seconds', explicit_unknown, 'gap_seconds', 3600-up-down-explicit_unknown,
          'unknown_seconds', 3600-up-down, 'coverage_pct', (up+down)*100/3600,
          'availability_pct', up*100/nullif(up+down,0)) ORDER BY bucket) AS hours
 FROM hourly
)
SELECT jsonb_build_object(
 'check', c,
 'sla', jsonb_build_object(
   'end', now(), 'hours', hours, 'window_seconds', 86400, 'up_seconds', up, 'down_seconds', down,
   'unknown_state_seconds', explicit_unknown, 'gap_seconds', 86400-up-down-explicit_unknown,
   'unknown_seconds', 86400-up-down, 'coverage_pct', (up+down)*100/86400,
   'availability_pct', up*100/nullif(up+down,0)),
 'history', (SELECT jsonb_agg(x ORDER BY ts) FROM (
   SELECT ts,value FROM samples WHERE check_id=c.id AND unit=c.unit ORDER BY ts DESC LIMIT 120
 ) x),
 'events', (SELECT jsonb_agg(y ORDER BY id DESC) FROM (
   SELECT * FROM events WHERE check_id=c.id ORDER BY id DESC LIMIT 20
 ) y)
) FROM checks c CROSS JOIN totals WHERE c.id=$1
