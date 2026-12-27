-- Disposable Compose CI database only: skewed service density and mixed states.
BEGIN;
INSERT INTO monitored_hosts(site,host,last_seen)
SELECT 'chrome-fleet','chrome-fleet-' || lpad(i::text,5,'0'),now()
FROM generate_series(0,9999) AS hosts(i);
INSERT INTO checks(site,host,service,value,state,unit)
SELECT h.site,h.host,'Service ' || lpad(i::text,2,'0'),20,
       CASE i%5 WHEN 0 THEN 'CRIT' WHEN 1 THEN 'WARN' WHEN 2 THEN 'UNKNOWN' ELSE 'OK' END,'%'
FROM monitored_hosts h
CROSS JOIN LATERAL generate_series(1,CASE WHEN h.host<'chrome-fleet-05000' THEN 10 ELSE 30 END) AS s(i)
WHERE h.site='chrome-fleet';
DO $$
BEGIN
    IF (SELECT count(*) FROM monitored_hosts WHERE site='chrome-fleet')<>10000
       OR (SELECT count(*) FROM checks WHERE site='chrome-fleet')<>200000 THEN
        RAISE EXCEPTION 'Unexpected Chrome fleet fixture size';
    END IF;
END $$;
COMMIT;
ANALYZE monitored_hosts;
ANALYZE checks;
