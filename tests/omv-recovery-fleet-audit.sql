-- Independently derive the exact expected identity/value/timestamp/state set.
-- The timestamp is captured from the seed transaction, not from restored rows.
SET timezone = 'UTC';
WITH expected AS (
    SELECT 'fleet-'||lpad(i::text,5,'0') host,
           'Service '||lpad(j::text,2,'0') service,
           (i%10)*5+j+2 AS value,
           CASE j%5 WHEN 0 THEN 'CRIT' WHEN 1 THEN 'WARN'
                    WHEN 2 THEN 'UNKNOWN' ELSE 'OK' END state,
           CASE WHEN j=1 THEN 'restore-fleet-fixture' ELSE '' END ack
    FROM generate_series(0,9999) i CROSS JOIN generate_series(1,10) j
), actual AS (
    SELECT id,host,service,value,state,ack,unit,seen,changed,decision
    FROM checks WHERE site='restore-fleet'
), host_delta AS (
    SELECT count(*) bad FROM (
      SELECT 'fleet-'||lpad(i::text,5,'0') host FROM generate_series(0,9999) i
    ) e FULL JOIN (
      SELECT host,last_seen,status,mode FROM monitored_hosts WHERE site='restore-fleet'
    ) h USING(host)
    WHERE e.host IS NULL OR h.host IS NULL OR h.status<>'enabled' OR h.mode<>'push'
       OR h.last_seen IS DISTINCT FROM to_timestamp(:fixture_ms/1000.0)
), check_delta AS (
    SELECT count(*) bad FROM expected e FULL JOIN actual a USING(host,service)
    WHERE e.host IS NULL OR a.host IS NULL OR a.value IS DISTINCT FROM e.value::float8
       OR a.state IS DISTINCT FROM e.state OR a.ack IS DISTINCT FROM e.ack
       OR a.unit<>'%' OR a.decision<>'active'
       OR a.seen IS DISTINCT FROM to_timestamp(:fixture_ms/1000.0)
       OR a.changed IS DISTINCT FROM to_timestamp(:fixture_ms/1000.0)
), expected_samples AS (
    SELECT host,service,:fixture_ms-(2-k)*120000 AS sample_ms,value-2+k AS value,state
    FROM expected CROSS JOIN generate_series(0,2) k
), actual_samples AS (
    SELECT c.host,c.service,s.sample_ms,s.ts,s.value,s.unit,s.state
    FROM actual c JOIN samples s ON s.check_id=c.id
), sample_delta AS (
    SELECT count(*) bad FROM expected_samples e
    FULL JOIN actual_samples a USING(host,service,sample_ms)
    WHERE e.host IS NULL OR a.host IS NULL OR a.value IS DISTINCT FROM e.value::float8
       OR a.state IS DISTINCT FROM e.state OR a.unit<>'%'
       OR a.ts IS DISTINCT FROM to_timestamp(e.sample_ms/1000.0)
)
SELECT (SELECT bad FROM host_delta),(SELECT bad FROM check_delta),
       (SELECT bad FROM sample_delta),
       (SELECT count(*) FROM actual_samples),
       (SELECT count(DISTINCT (host,service,sample_ms)) FROM actual_samples),
       (SELECT count(*) FROM actual),
       (SELECT count(*) FROM monitored_hosts WHERE site='restore-fleet');

-- Hash identities and every stored row, including sample check IDs (not just
-- logical keys), in bounded per-check groups. The oracle above also catches
-- symmetric data corruption at the source, which a digest alone would miss.
WITH fleet_checks AS (
    SELECT * FROM checks WHERE site='restore-fleet'
), groups AS (
    SELECT c.id,encode(sha256(convert_to(to_jsonb(c)::text||chr(10)||
      coalesce(string_agg(to_jsonb(s)::text,chr(10) ORDER BY s.sample_ms),''),
      'UTF8')),'hex') digest
    FROM fleet_checks c LEFT JOIN samples s ON s.check_id=c.id
    GROUP BY c.id,to_jsonb(c)
)
SELECT encode(sha256(convert_to(string_agg(digest,chr(10) ORDER BY id),'UTF8')),'hex')
FROM groups;
SELECT encode(sha256(convert_to(string_agg(to_jsonb(h)::text,chr(10) ORDER BY id),'UTF8')),'hex')
FROM monitored_hosts h WHERE site='restore-fleet';
