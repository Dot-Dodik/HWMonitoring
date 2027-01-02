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
), maintenance AS MATERIALIZED (
 -- Union before splitting, so overlaps cannot double count elapsed time.
 SELECT lower(win) AS started,upper(win) AS stopped FROM (
   SELECT range_agg(tstzrange(greatest(starts,now()-interval '24 hours'),least(ends,now()),'[)')) AS windows
   FROM service_maintenance WHERE check_id=$1 AND starts<now()
     AND ends>now()-interval '24 hours' AND ends>starts
 ) m CROSS JOIN LATERAL unnest(m.windows) AS merged(win)
), transitions AS (
 -- Merge adjacent samples only when both state and coverage are continuous.
 SELECT *, CASE WHEN lag(state) OVER w = state AND lag(stopped) OVER w = started
                THEN 0 ELSE 1 END AS boundary
 FROM spans WHERE stopped > started
 WINDOW w AS (ORDER BY started)
), runs AS (
 SELECT state,min(started) AS started,max(stopped) AS stopped
 FROM (SELECT *,sum(boundary) OVER (ORDER BY started) AS grp FROM transitions) t
 GROUP BY grp,state
), intervals AS (
 SELECT state,started,stopped FROM runs
 UNION ALL
 SELECT 'GAP',prev_stop,started FROM (
   SELECT started,lag(stopped,1,now()-interval '24 hours') OVER (ORDER BY started) AS prev_stop
   FROM (SELECT started,stopped FROM runs UNION ALL SELECT now(),now()) r
 ) gaps WHERE started > prev_stop
), zones(code,tz) AS (
 VALUES ('WIB','Asia/Jakarta'),('WITA','Asia/Makassar'),('WIT','Asia/Jayapura')
), calendar_input AS (
 -- Use the validated active host/folder schedule. Old activations keep the default.
 SELECT coalesce(a.resolved->'service_hours',
          '{"first_day":1,"last_day":5,"opens":480,"closes":1020,"label":"Sen–Jum 08:00–17:00","source":"default"}'::jsonb) AS schedule,
        a.resolved->'service_excluded_dates' AS exclusions
 FROM checks c LEFT JOIN monitored_hosts h ON h.site=c.site AND h.host=c.host
 LEFT JOIN folder_activations a ON a.id=h.folder_activation_id AND a.site=h.site
 WHERE c.id=$1
), calendar AS (
 SELECT schedule || CASE WHEN exclusions IS NULL THEN '{}'::jsonb ELSE jsonb_build_object(
   'excluded_dates', exclusions->'dates',
   'excluded_dates_source', exclusions->'source',
   'label', (schedule->>'label') || CASE WHEN jsonb_array_length(exclusions->'dates') > 0 THEN
     ' · Libur: ' || array_to_string(ARRAY(SELECT jsonb_array_elements_text(exclusions->'dates')), ', ')
     ELSE '' END
 ) END AS schedule
 FROM calendar_input
), service_windows AS (
 -- Intersect both local dates with the rolling 24h window, independent of DB timezone.
 SELECT code,greatest((day + make_interval(mins => (shift->>'opens')::int)) AT TIME ZONE tz,
                       now()-interval '24 hours') AS opened,
        least((day + make_interval(mins => (shift->>'closes')::int)) AT TIME ZONE tz,now()) AS closed
 FROM (SELECT code,tz,(now() AT TIME ZONE tz)::date - n AS day
       FROM zones CROSS JOIN generate_series(0,1) AS d(n)) dates
 CROSS JOIN calendar
 CROSS JOIN LATERAL jsonb_array_elements(
   coalesce(schedule->'windows', jsonb_build_array(schedule))) AS shifts(shift)
 WHERE extract(isodow FROM day) BETWEEN (shift->>'first_day')::int AND (shift->>'last_day')::int
 AND NOT coalesce((schedule->'excluded_dates') ? to_char(day, 'YYYY-MM-DD'), false)
), service_time AS (
 SELECT code,state,extract(epoch FROM least(stopped,closed)-greatest(started,opened)) AS seconds
 FROM service_windows JOIN (
   SELECT state,started,stopped FROM intervals
   UNION ALL SELECT 'MAINT',started,stopped FROM maintenance
 ) periods ON started<closed AND stopped>opened
 WHERE closed>opened
), service_totals AS (
 SELECT code,coalesce(sum(seconds) FILTER (WHERE state IN ('OK','WARN')),0) AS up,
        coalesce(sum(seconds) FILTER (WHERE state='CRIT'),0) AS down,
        coalesce(sum(seconds) FILTER (WHERE state='UNKNOWN'),0) AS unknown_state,
        coalesce(sum(seconds) FILTER (WHERE state='GAP'),0) AS gap,
        coalesce(sum(seconds) FILTER (WHERE state='MAINT'),0) AS maint
 FROM zones LEFT JOIN service_time USING(code) GROUP BY code
), recent AS (
 -- Retain the newest intervals without changing the full-window totals.
 SELECT * FROM intervals ORDER BY started DESC LIMIT 256
), segments AS (
 SELECT * FROM spans
 UNION ALL SELECT 'MAINT',started,stopped FROM maintenance
 UNION ALL
 SELECT 'MAINT_'||state,greatest(s.started,m.started),least(s.stopped,m.stopped)
 FROM spans s JOIN maintenance m ON s.started<m.stopped AND s.stopped>m.started
 WHERE state IN ('OK','WARN','CRIT')
), pieces AS (
 -- A maintenance interval can cross multiple hourly boundaries.
 SELECT bucket, state, extract(epoch FROM
   least(stopped,bucket+interval '1 hour') - greatest(started,bucket)) AS seconds
 FROM segments CROSS JOIN LATERAL generate_series(
   date_bin(interval '1 hour',started,now()),stopped-interval '1 microsecond',
   interval '1 hour') AS buckets(bucket)
 WHERE stopped > started
), hourly AS (
 SELECT bucket,
        coalesce(sum(seconds) FILTER (WHERE state IN ('OK','WARN')),0) AS up,
        coalesce(sum(seconds) FILTER (WHERE state='CRIT'),0) AS down,
        coalesce(sum(seconds) FILTER (WHERE state='UNKNOWN'),0) AS explicit_unknown,
        coalesce(sum(seconds) FILTER (WHERE state='MAINT'),0) AS maint,
        coalesce(sum(seconds) FILTER (WHERE state IN ('MAINT_OK','MAINT_WARN')),0) AS muted_up,
        coalesce(sum(seconds) FILTER (WHERE state='MAINT_CRIT'),0) AS muted_down
 FROM generate_series(now()-interval '24 hours',now()-interval '1 hour',
                      interval '1 hour') AS hours(bucket)
 LEFT JOIN pieces USING(bucket)
 GROUP BY bucket
), totals AS (
 SELECT sum(maint) AS maint,sum(muted_up) AS muted_up,sum(muted_down) AS muted_down,
        sum(up) AS up, sum(down) AS down, sum(explicit_unknown) AS explicit_unknown,
        jsonb_agg(jsonb_build_object(
          'start', bucket, 'up_seconds', up, 'down_seconds', down,
          'unknown_state_seconds', explicit_unknown, 'gap_seconds', 3600-up-down-explicit_unknown,
          'unknown_seconds', 3600-up-down, 'coverage_pct', (up+down)*100/3600,
          'maintenance_seconds',maint,'maintenance_down_seconds',muted_down,
          'outside_measured_seconds',up+down-muted_up-muted_down,
          'outside_availability_pct',(up-muted_up)*100/nullif(up+down-muted_up-muted_down,0),
          'availability_pct', up*100/nullif(up+down,0)) ORDER BY bucket) AS hours
 FROM hourly
)
SELECT jsonb_build_object(
 'check', c,
 'sla', jsonb_build_object(
   'office_schedule', (SELECT schedule FROM calendar),
   'office_hours', (SELECT jsonb_object_agg(code,jsonb_build_object(
     'window_seconds',up+down+unknown_state+gap,'up_seconds',up,'down_seconds',down,
     'unknown_state_seconds',unknown_state,'gap_seconds',gap,'maintenance_seconds',maint,
     'measured_seconds',up+down,'availability_pct',up*100/nullif(up+down,0)))
     FROM service_totals),
   'timeline', (SELECT jsonb_agg(jsonb_build_object(
      'state',state,'start',started,'end',stopped,
      'seconds',extract(epoch FROM stopped-started)) ORDER BY started) FROM recent),
   'timeline_truncated', (SELECT min(started)>now()-interval '24 hours' FROM recent),
   'end', now(), 'hours', hours, 'window_seconds', 86400, 'up_seconds', up, 'down_seconds', down,
   'unknown_state_seconds', explicit_unknown, 'gap_seconds', 86400-up-down-explicit_unknown,
   'unknown_seconds', 86400-up-down, 'coverage_pct', (up+down)*100/86400,
   'maintenance_seconds',maint,'maintenance_down_seconds',muted_down,
          'outside_measured_seconds',up+down-muted_up-muted_down,
          'outside_availability_pct',(up-muted_up)*100/nullif(up+down-muted_up-muted_down,0),
          'availability_pct', up*100/nullif(up+down,0)),
 'history', (SELECT jsonb_agg(x ORDER BY ts) FROM (
   SELECT ts,value FROM samples WHERE check_id=c.id AND unit=c.unit ORDER BY ts DESC LIMIT 120
 ) x),
 'events', (SELECT jsonb_agg(y ORDER BY id DESC) FROM (
   SELECT * FROM events WHERE check_id=c.id ORDER BY id DESC LIMIT 20
 ) y)
) FROM checks c CROSS JOIN totals WHERE c.id=$1
