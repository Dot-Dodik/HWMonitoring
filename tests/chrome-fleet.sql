-- Disposable Compose CI database only.
BEGIN;
INSERT INTO monitored_hosts(site,host,last_seen)
SELECT 'chrome-fleet','chrome-fleet-' || lpad(i::text,5,'0'),now()
FROM generate_series(0,9999) AS hosts(i);
INSERT INTO checks(site,host,service,value,state,unit)
SELECT h.site,h.host,s.name,20,'OK','%'
FROM monitored_hosts h
CROSS JOIN (VALUES ('CPU'),('Memory'),('Filesystem /')) s(name)
WHERE h.site='chrome-fleet';
COMMIT;
