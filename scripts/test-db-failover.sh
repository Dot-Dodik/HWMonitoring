#!/bin/sh
# Disposable physical replication. No externally supplied DB or agent endpoints.
set -eu
umask 077
dir=$(mktemp -d)
stage=allocate
diagnostics() {
  echo "FAIL disposable database failover: stage=$stage" >&2
  for log in a.log b.log server-initial.log server-promote.log; do
    if [ -f "$dir/$log" ]; then
      echo "===== $log (last 60 lines, fixture credentials redacted) =====" >&2
      tail -n 60 "$dir/$log" | sed \
        -e "s/${pw:-unused-fixture-password}/[REDACTED]/g" \
        -e "s/${admin:-unused-fixture-admin}/[REDACTED]/g" \
        -e "s/${token:-unused-fixture-token}/[REDACTED]/g" >&2
    fi
  done
}
cleanup() {
  rc=$?
  trap - EXIT
  set +e
  if [ "$rc" -ne 0 ]; then diagnostics; fi
  if [ -n "${api:-}" ]; then kill "$api" 2>/dev/null || true; wait "$api" || true; fi
  stopped=1
  for data in "$dir/b" "$dir/a"; do
    if [ -f "$data/postmaster.pid" ]; then
      if ! pg_ctl -D "$data" -m immediate -w -t 20 stop >/dev/null; then
        echo 'FAIL could not stop disposable PostgreSQL; private fixture retained' >&2
        stopped=0
        rc=1
      fi
    fi
  done
  if [ "$stopped" = 1 ]; then rm -rf -- "$dir"; fi
  exit "$rc"
}
trap cleanup EXIT
# Reserve three distinct ports together, then let the daemons bind them.
# A bind race can still fail the test; never silently retry writes.
ports=$(python3 - <<'PY'
import socket
with socket.socket() as a, socket.socket() as b, socket.socket() as api:
    for listener in (a, b, api):
        listener.bind(("127.0.0.1", 0))
    print(*(listener.getsockname()[1] for listener in (a, b, api)))
PY
)
set -- $ports
test "$#" = 3
primary=$1
standby=$2
api_port=$3
echo "Disposable failover ports: primary=$primary standby=$standby api=$api_port"
unset PGHOSTADDR PGSERVICE PGOPTIONS PGPASSWORD
export PGHOST=127.0.0.1 PGUSER=postgres PGDATABASE=postgres PGCONNECT_TIMEOUT=2
export PGPASSFILE="$dir/pass"
pw=$(openssl rand -hex 24)
printf '%s\n' "$pw" >"$dir/init"
printf '127.0.0.1:*:*:postgres:%s\n' "$pw" >"$PGPASSFILE"
stage=primary-init
initdb -D "$dir/a" -A scram-sha-256 --pwfile="$dir/init" -U postgres >/dev/null
sql() { psql -X -w -At -v ON_ERROR_STOP=1 -p "$1" -c "$2"; }
start_db() {
  pg_ctl -D "$dir/$1" -l "$dir/$1.log" -o "-p $2 -h 127.0.0.1 -k ''" -w -t 30 start
  # The authenticated endpoint must belong to this fixture.
  test "$(sql "$2" 'SHOW data_directory')" = "$dir/$1"
}
stage=primary-start
start_db a "$primary"
test "$(sql "$primary" 'select pg_is_in_recovery()')" = f
stage=basebackup
pg_basebackup -h 127.0.0.1 -p "$primary" -U postgres -w -D "$dir/b" -X stream -R
stage=standby-start
start_db b "$standby"
test "$(sql "$standby" 'select pg_is_in_recovery()')" = t
# Put the read-only node first to verify writable selection.
url="postgresql://postgres:$pw@127.0.0.1:$standby,127.0.0.1:$primary/postgres"
admin=$(openssl rand -hex 24)
token=$(openssl rand -hex 24)
start_api() {
  env -i PATH="$PATH" DATABASE_URL="$url" ADMIN_TOKEN="$admin" AGENT_TOKEN="$token" \
    POLL_ROLE=central BIND_ADDR="127.0.0.1:$api_port" target/debug/server >"$dir/server-$1.log" 2>&1 &
  api=$!
}
healthy() { curl --noproxy '*' --max-time 1 -fs "http://127.0.0.1:$api_port/healthz" >/dev/null; }
ready() {
  for i in $(seq 1 80); do
    kill -0 "$api" || return 1
    if healthy; then return 0; fi
    sleep .2
  done
  return 1
}
push() {
  env -i PATH="$PATH" SITE=test MONITOR_HOST=replication SERVER_ADDR="127.0.0.1:$api_port" \
    AGENT_TOKEN="$token" target/debug/agent --once
}
stage=initial-write
start_api initial
ready
push
count='select count(*) from samples'
# Compare a canonical digest of every fixture row, including value and timestamp.
# Unlike a count, this detects a replaced sample with an unchanged inventory size.
fingerprint() {
  sql "$1" "select encode(sha256(convert_to(coalesce(string_agg(to_jsonb(s)::text, chr(10) order by to_jsonb(s)::text),''),'UTF8')),'hex') from samples s $2"
}
before=$(sql "$primary" "$count")
test "$before" -gt 0
digest=$(fingerprint "$primary" "")
cutoff=$(sql "$primary" 'select max(ts) from samples')
test -n "$cutoff"
stage=wal-replay
lsn=$(sql "$primary" 'select pg_current_wal_flush_lsn()')
replayed=f
for i in $(seq 1 60); do
  replayed=$(sql "$standby" "select pg_last_wal_replay_lsn() >= '$lsn'::pg_lsn")
  if [ "$replayed" = t ]; then break; fi
  sleep .2
done
test "$replayed" = t
test "$(sql "$standby" "$count")" = "$before"
test "$(fingerprint "$standby" "")" = "$digest"
# Fence primary before promotion. Simulate the container restart policy.
stage=fence
pg_ctl -D "$dir/a" -m fast -w -t 30 stop
for i in $(seq 1 50); do kill -0 "$api" 2>/dev/null || break; sleep .1; done
if kill -0 "$api" 2>/dev/null; then exit 1; fi
wait "$api" || test "$?" -eq 1
api=
stage=read-only-rejection
start_api promote
sleep 1
if healthy; then exit 1; fi
kill -0 "$api"
test "$(sql "$standby" 'select pg_is_in_recovery()')" = t
stage=promotion
pg_ctl -D "$dir/b" -w -t 30 promote
ready
test "$(sql "$standby" 'SHOW data_directory')" = "$dir/b"
test "$(sql "$standby" 'select pg_is_in_recovery()')" = f
test "$(sql "$standby" "$count")" = "$before"
test "$(fingerprint "$standby" "")" = "$digest"
stage=post-promotion-write
push
test "$(sql "$standby" "$count")" -gt "$before"
test "$(fingerprint "$standby" "where ts <= '$cutoff'::timestamptz")" = "$digest"
echo 'PASS exact sample digest before replay, after promotion and after new writes'
echo 'PASS standby replay, fencing, read-only rejection, promotion and agent writes'
