-- Run only in benchmark.py's disposable cluster. Simulate two days of age
-- without changing timestamps in any external installation.
BEGIN;
SET LOCAL statement_timeout='120s';
DO $$
DECLARE
 expected_count bigint;
 expected_sum numeric;
 batches integer := 0;
 started timestamptz;
BEGIN
 SELECT count(*),sum(value::numeric) INTO expected_count,expected_sum FROM samples;
 IF expected_count<>430000 OR EXISTS(SELECT FROM sample_rollups) THEN
   RAISE EXCEPTION 'unexpected benchmark fixture';
 END IF;
 UPDATE samples SET ts=ts-interval '48 hours';
 started := clock_timestamp();
 WHILE EXISTS(SELECT FROM samples) LOOP
   PERFORM compact_samples();
   batches := batches+1;
   IF batches>18 THEN RAISE EXCEPTION 'compaction did not drain in 18 batches'; END IF;
 END LOOP;
 PERFORM compact_samples();
 IF (SELECT sum(observations) FROM sample_rollups) IS DISTINCT FROM expected_count
 OR (SELECT sum(total) FROM sample_rollups) IS DISTINCT FROM expected_sum
 OR (SELECT count(DISTINCT check_id) FROM sample_rollups)<>200000
 OR EXISTS(SELECT FROM sample_rollups WHERE resolution<>300 OR low>high)
 THEN RAISE EXCEPTION 'rollup mismatch'; END IF;
 RAISE NOTICE 'PASS % observations, 200000 checks, % batches, elapsed %',
   expected_count,batches,clock_timestamp()-started;
END $$;
ROLLBACK;
