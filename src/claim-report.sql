WITH candidate AS (
 SELECT id FROM report_schedule WHERE due<=now()
 ORDER BY due,id LIMIT 1 FOR UPDATE SKIP LOCKED
)
UPDATE report_schedule s SET due=now()+interval '2 minutes',generation=generation+1
FROM candidate c WHERE s.id=c.id RETURNING s.id,s.check_id,s.days,s.generation
