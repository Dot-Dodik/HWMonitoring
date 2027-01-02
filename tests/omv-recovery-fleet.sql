-- Only called by the guarded, disposable Compose recovery test with server stopped.
-- This is a SQL data-volume fixture, not an ingest or endurance measurement.
BEGIN;
SELECT floor(extract(epoch FROM clock_timestamp())*1000)::bigint AS fixture_ms \gset
INSERT INTO monitored_hosts(site,host,last_seen)
SELECT 'restore-fleet','fleet-'||lpad(i::text,5,'0'),to_timestamp(:fixture_ms/1000.0)
FROM generate_series(0,9999) i;

INSERT INTO checks(site,host,service,value,state,unit,seen,changed,ack)
SELECT h.site,h.host,'Service '||lpad(j::text,2,'0'),
       (right(h.host,5)::int%10)*5+j+2,
       CASE j%5 WHEN 0 THEN 'CRIT' WHEN 1 THEN 'WARN'
                WHEN 2 THEN 'UNKNOWN' ELSE 'OK' END,
       '%',to_timestamp(:fixture_ms/1000.0),to_timestamp(:fixture_ms/1000.0),
       CASE WHEN j=1 THEN 'restore-fleet-fixture' ELSE '' END
FROM monitored_hosts h CROSS JOIN generate_series(1,10) j
WHERE h.site='restore-fleet';

INSERT INTO samples(check_id,ts,value,unit,sample_ms,state)
SELECT c.id,to_timestamp((:fixture_ms-(2-k)*120000)/1000.0),
       c.value-2+k,'%',:fixture_ms-(2-k)*120000,c.state
FROM checks c CROSS JOIN generate_series(0,2) k
WHERE c.site='restore-fleet';
COMMIT;
-- psql -qAt returns just the timestamp; never log fixture credentials.
SELECT :fixture_ms;
