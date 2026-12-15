-- Consume the lease atomically. A repeated completion cannot postpone the
-- next run, and a worker that missed its deadline cannot overwrite a result.
UPDATE report_schedule SET generation=generation+1,
 workbook=coalesce($3::bytea,workbook),
 generated_at=CASE WHEN $3 IS NULL THEN generated_at ELSE now() END,
 failures=CASE WHEN $3 IS NULL THEN failures+1 ELSE 0 END,
 due=CASE WHEN $3 IS NULL AND failures<2 THEN now()+interval '5 minutes'
          ELSE contact_slot(now()+interval '1 second',zone,daily_at,weekdays) END
WHERE id=$1 AND generation=$2 AND due>now()
