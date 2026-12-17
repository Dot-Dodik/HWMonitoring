#!/bin/sh
# Disposable two-API test, using a private PostgreSQL cluster on loopback.
set -eu
umask 077
dir=$(mktemp -d)
initdb -D "$dir" -A trust -U postgres >/dev/null
postgres -D "$dir" -p 55645 -k '' -h 127.0.0.1 >"$dir/log" 2>&1 &
db=$!
cleanup(){
  kill "$db" ${one:-} ${two:-} 2>/dev/null || true
  wait || true
  rm -rf -- "$dir"
}
trap cleanup EXIT
sleep 1
kill -0 "$db"
export PGPORT=55645 PGHOST=127.0.0.1 PGUSER=postgres DATABASE_URL=postgresql://postgres@127.0.0.1:55645/postgres
export ADMIN_TOKEN=$(openssl rand -hex 24) AGENT_TOKEN=$(openssl rand -hex 24) POLL_ROLE=central
unset PULL_TARGETS
DATABASE_URL="$DATABASE_URL?application_name=api-a" BIND_ADDR=127.0.0.1:18081 target/debug/server >"$dir/a" 2>&1 &
one=$!
DATABASE_URL="$DATABASE_URL?application_name=api-b" BIND_ADDR=127.0.0.1:18082 target/debug/server >"$dir/b" 2>&1 &
two=$!
sleep 2
kill -0 "$one" "$two"
for port in 18081 18082; do curl -fsS "http://127.0.0.1:$port/healthz"; done
owner(){
  psql -Atc "select pid from pg_locks where locktype='advisory' and objid=78462002 and granted"
}
before=$(owner)
test -n "$before"
# Determine which server owns the lock via the session application_name.
leader=$(psql -Atc "select application_name from pg_stat_activity where pid=$before")
push(){
  SITE=test MONITOR_HOST=ha SERVER_ADDR="127.0.0.1:$1" target/debug/agent --once
}
push 18081
push 18082
# Both replicas poll the same due row. Expect one claim and one completion.
sql(){
  psql -XAtq -v ON_ERROR_STOP=1 -c "$1"
}
wait_report(){
  for attempt in $(seq 1 20); do
    if [ "$(sql "SELECT count(*) FROM report_schedule WHERE generation=$1 AND generated_at IS NOT NULL AND due>now() AND failures=0")" = 1 ]; then
      return 0
    fi
    sleep 1
  done
  sql "SELECT id,generation,generated_at,due,failures FROM report_schedule"
  return 1
}
sql "INSERT INTO report_schedule(check_id,days,daily_at)
     SELECT min(id),1,((now() AT TIME ZONE 'Asia/Jakarta')+interval '2 hours')::time FROM checks;
     UPDATE report_schedule SET due=now()"
wait_report 3
# Replaying a completed lease must not replace the workbook.
save=$(cat src/save-report.sql)
sql "PREPARE finish(bigint,bigint,bytea) AS $save;
     EXECUTE finish(1,2,decode('00','hex'))"
test "$(sql 'SELECT generation=3 AND length(workbook)>100 FROM report_schedule')" = t
# Simulate a stopped worker after it claims the second run.
claim=$(cat src/claim-report.sql)
sql "BEGIN; UPDATE report_schedule SET due=now(); $claim; COMMIT" >/dev/null
test "$(sql 'SELECT generation FROM report_schedule')" = 4
case "$leader" in
 api-a) kill "$one"; wait "$one" || true; one=; survivor=18082 ;;
 api-b) kill "$two"; wait "$two" || true; two=; survivor=18081 ;;
 *) echo "No maintenance owner"; exit 1 ;;
esac
sql "UPDATE report_schedule SET due=now()-interval '1 second'"
wait_report 6
sql "PREPARE finish(bigint,bigint,bytea) AS $save;
     EXECUTE finish(1,4,decode('00','hex'))"
test "$(sql 'SELECT generation=6 AND length(workbook)>100 FROM report_schedule')" = t
echo 'PASS two report workers, expired lease recovery and stale completion rejection'
push "$survivor"
sleep 6
after=$(owner)
test -n "$after" && test "$after" != "$before" || exit 1
test "$(psql -Atc 'select count(*) from samples')" -eq 9
echo 'PASS concurrent schema migration, shared samples, failover and maintenance re-election'
