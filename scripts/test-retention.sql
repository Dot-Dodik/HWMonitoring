BEGIN;
DO $$
DECLARE
 k bigint;
 t timestamptz := date_trunc('hour',now())-interval '2 days';
BEGIN
 INSERT INTO checks(site,host,service,value,state)
 VALUES('lab','history','load',0,'OK') RETURNING id INTO k;
 INSERT INTO samples(check_id,ts,value,state,unit) VALUES
 (k,now(),1,'OK','%'),(k,t,10,'OK','%'),(k,t+interval '1 minute',20,'OK','%'),
 (k,t,4,'WARN','%'),(k,t,30,'OK','ms'),(k,t,5,NULL,'%'),
 (k,now()-interval '40 days',45,'OK','%'),
 (k,now()-interval '2 years',60,'OK','%'),
 (k,now()-interval '6 years',80,'OK','%');
 PERFORM compact_samples();
 ASSERT (SELECT count(*) FROM samples WHERE check_id=k)=1;
 ASSERT (SELECT observations=2 AND total=30 AND low=10 AND high=20
         FROM sample_rollups WHERE check_id=k AND resolution=300 AND unit='%' AND state='OK');
 ASSERT (SELECT count(*) FROM sample_rollups WHERE check_id=k AND resolution=300)=4;
 ASSERT (SELECT total FROM sample_rollups WHERE check_id=k AND resolution=3600)=45;
 ASSERT (SELECT total FROM sample_rollups WHERE check_id=k AND resolution=86400)=60;
 -- A second batch in the same bucket must merge, never average averages.
 INSERT INTO samples(check_id,ts,value,state,unit) VALUES(k,t,90,'OK','%');
 PERFORM compact_samples();
 PERFORM compact_samples();
 ASSERT (SELECT observations=3 AND total/observations=40 AND low=10 AND high=90
         FROM sample_rollups WHERE check_id=k AND resolution=300 AND unit='%' AND state='OK');
 ASSERT (SELECT sum(observations) FROM sample_rollups WHERE check_id=k)=8;
END $$;
ROLLBACK;
