#!/bin/sh
# Disposable physical replication. No externally supplied DB or agent endpoints.
set -eu
mode=${1:-planned}
case "$mode" in
  planned) test "$#" -le 1 ;;
  primary-crash|primary-lagged)
    test "$#" = 1
    test "${GITHUB_ACTIONS:-}" = true
    test "${RUNNER_ENVIRONMENT:-}" = github-hosted
    ;;
  *) echo 'invalid disposable failover profile' >&2; exit 2 ;;
esac
umask 077
dir=$(mktemp -d)
stage=allocate
diagnostics() {
  echo "FAIL disposable database failover: stage=$stage" >&2
  for log in a.log b.log server-initial.log server-promote.log server-recover.log; do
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
  env -i PATH="$PATH" SITE=test MONITOR_HOST="${1:-replication}" SERVER_ADDR="127.0.0.1:$api_port" \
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
if [ "$mode" = primary-lagged ]; then
  # Deliberately stop the replica before acknowledging a new source report.
  # This models a replication gap and proves asynchronous failover can lose it.
  stage=replication-gap
  test "$(sql "$primary" 'SHOW synchronous_standby_names')" = ""
  pg_ctl -D "$dir/b" -m fast -w -t 30 stop
  test ! -e "$dir/b/postmaster.pid"
  push lost-wal
  source_count=$(sql "$primary" "$count")
  test "$before" = 3
  test "$source_count" = "$((before + 3))"
  test "$(sql "$primary" "select count(*) from samples s join checks c on c.id=s.check_id where c.site='test' and c.host='lost-wal'")" = 3
  lost_lsn=$(sql "$primary" 'select pg_current_wal_flush_lsn()')
  test "$(sql "$primary" "select '$lost_lsn'::pg_lsn > '$lsn'::pg_lsn")" = t
fi
# Both loss scenarios must terminate the old API process before restarting it.
wait_api_exit() {
  for i in $(seq 1 50); do kill -0 "$api" 2>/dev/null || break; sleep .1; done
  if kill -0 "$api" 2>/dev/null; then return 1; fi
  wait "$api" || test "$?" -eq 1 || return 1
  api=
}
# Fence primary before promotion. Simulate the container restart policy.
stage=fence
monotonic_ns() { python3 -c 'import time; print(time.monotonic_ns())'; }
fence_start=$(monotonic_ns)
if [ "$mode" != planned ]; then
  # Preserve default durability. The primary-lagged profile deliberately
  # acknowledges one additional report after the replica stops.
  # Immediate stop is an unclean shutdown, not a physical power cut.
  test "$(sql "$primary" 'SHOW fsync')" = on
  test "$(sql "$primary" 'SHOW full_page_writes')" = on
  test "$(sql "$primary" 'SHOW synchronous_commit')" = on
  # Measure from the actual disruption, not the durability prechecks.
  fence_start=$(monotonic_ns)
  pg_ctl -D "$dir/a" -m immediate -w -t 30 stop
  LC_ALL=C pg_controldata -D "$dir/a" | grep -Eq '^Database cluster state:[[:space:]]+in production$'
else
  pg_ctl -D "$dir/a" -m fast -w -t 30 stop
fi
primary_offline() {
  test ! -e "$dir/a/postmaster.pid"
  python3 - "$primary" <<'PYOFFLINE'
import socket
import sys
with socket.socket() as conn:
    conn.settimeout(2)
    assert conn.connect_ex(("127.0.0.1", int(sys.argv[1]))) != 0
PYOFFLINE
}
primary_offline
wait_api_exit
if [ "$mode" = primary-lagged ]; then
  stage=lagged-standby-start
  start_db b "$standby"
  test "$(sql "$standby" 'select pg_is_in_recovery()')" = t
  test "$(sql "$standby" "$count")" = "$before"
  test "$(fingerprint "$standby" "")" = "$digest"
  test "$(sql "$standby" "select count(*) from monitored_hosts where site='test' and host='lost-wal'")" = 0
fi
stage=read-only-rejection
start_api promote
sleep 1
if healthy; then exit 1; fi
kill -0 "$api"
test "$(sql "$standby" 'select pg_is_in_recovery()')" = t
stage=promotion
primary_offline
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
primary_offline
if [ "$mode" = primary-crash ]; then
  post_count=$(sql "$standby" "$count")
  test "$before" = 3
  test "$post_count" = "$((before + 3))"
  verified=$(monotonic_ns)
  python3 - "$fence_start" "$verified" "$before" "$post_count" <<'PYFENCE'
import json
import sys
start, verified, before, after = map(int, sys.argv[1:])
assert verified >= start and after > before > 0
print(json.dumps(dict(profile="unclean-primary-loss-failover",
    replay_verified_before_fault=True, primary_fenced=True,
    read_only_rejected=True, pre_fault_samples=before,
    preserved_samples=before, post_promotion_samples=after,
    exact_sample_digest=True, write_verified_seconds=round((verified-start)/1e9, 3),
    physical_power_loss=False, asynchronous_unreplayed_wal_loss_tested=False)))
PYFENCE
elif [ "$mode" = primary-lagged ]; then
  post_count=$(sql "$standby" "$count")
  test "$post_count" = "$((before + 3))"
  test "$(sql "$standby" "select count(*) from monitored_hosts where site='test' and host='lost-wal'")" = 0
  test "$(sql "$standby" "select count(*) from checks where site='test' and host='lost-wal'")" = 0
  verified=$(monotonic_ns)
  python3 - "$fence_start" "$verified" "$before" "$source_count" "$post_count" <<'PYGAP'
import json
import sys
start, verified, before, source, after = map(int, sys.argv[1:])
assert verified >= start and source == before + 3 == after
print(json.dumps(dict(profile="asynchronous-replication-gap-failover",
    primary_fenced=True, read_only_rejected=True, replication_offline_during_write=True,
    replayed_samples=before, source_acknowledged_samples=source,
    preserved_samples=before, expected_unreplicated_samples_lost=source-before,
    post_promotion_samples=after, missing_host_not_recreated=True, exact_cutoff_digest=True,
    write_verified_seconds=round((verified-start)/1e9, 3), physical_power_loss=False)))
PYGAP
fi
echo 'PASS exact sample digest before replay, after promotion and after new writes'
echo 'PASS standby replay, fencing, read-only rejection, promotion and agent writes'
# A deterministic acknowledged report lets us verify the read path after an
# unclean shutdown without masking lost data by resending the report.
probe() {
  env -i PATH="$PATH" LAB_PORT="$api_port" LAB_ADMIN="$admin" LAB_AGENT="$token" \
    python3 - "$1" "$2" <<'PYPROBE'
import json
import os
import sys
from contextlib import closing
from http.client import HTTPConnection

mode, generation = sys.argv[1], int(sys.argv[2])
assert mode in ("write", "read") and generation in (1, 2)
port = int(os.environ["LAB_PORT"])
cpu, memory, disk = 16 + generation, 27 + generation, 38 + generation
if mode == "write":
    payload = json.dumps(dict(site="test", host="crash-probe",
                              cpu=cpu, memory=memory, disk=disk))
    with closing(HTTPConnection("127.0.0.1", port, timeout=10)) as conn:
        conn.request("POST", "/api/ingest", payload, {
            "Content-Type": "application/json",
            "Authorization": "Bearer " + os.environ["LAB_AGENT"],
        })
        response = conn.getresponse()
        assert response.status == 204, response.status
        response.read()
with closing(HTTPConnection("127.0.0.1", port, timeout=10)) as conn:
    conn.request("GET", "/api/dashboard?site=test&q=crash-probe", headers={
        "Authorization": "Bearer " + os.environ["LAB_ADMIN"],
    })
    response = conn.getresponse()
    assert response.status == 200, response.status
    result = json.load(response)
    assert result["matches"] == 3 and len(result["rows"]) == 3
    assert all(row["host"] == "crash-probe" for row in result["rows"])
    values = {row["service"]: row["value"] for row in result["rows"]}
    assert values == {"CPU": cpu, "Memory": memory, "Filesystem /": disk}, values
PYPROBE
}
stage=crash-probe-write
# Fixture durability settings must not be disabled.
test "$(sql "$standby" 'SHOW fsync')" = on
test "$(sql "$standby" 'SHOW full_page_writes')" = on
test "$(sql "$standby" 'SHOW synchronous_commit')" = on
before_probe=$(sql "$standby" "$count")
probe write 1
crash_count=$(sql "$standby" "$count")
test "$crash_count" -eq "$((before_probe + 3))"
crash_digest=$(fingerprint "$standby" "")
crash_cutoff=$(sql "$standby" 'select max(ts) from samples')
test -n "$crash_cutoff"
started=$(sql "$standby" 'select pg_postmaster_start_time()')
test -n "$started"
stage=immediate-stop
crash_start=$(monotonic_ns)
# Immediate shutdown has no clean shutdown checkpoint. It is not power loss.
pg_ctl -D "$dir/b" -m immediate -w -t 30 stop
LC_ALL=C pg_controldata -D "$dir/b" | grep -Eq '^Database cluster state:[[:space:]]+in production$'
wait_api_exit
stage=crash-restart
start_db b "$standby"
test "$(sql "$standby" 'select pg_is_in_recovery()')" = f
restarted=$(sql "$standby" 'select pg_postmaster_start_time()')
test -n "$restarted"
test "$restarted" != "$started"
test "$(sql "$standby" "$count")" = "$crash_count"
test "$(fingerprint "$standby" "")" = "$crash_digest"
db_ready=$(monotonic_ns)
stage=crash-read
start_api recover
ready
probe read 1
test "$(sql "$standby" "$count")" = "$crash_count"
test "$(fingerprint "$standby" "")" = "$crash_digest"
read_ready=$(monotonic_ns)
stage=crash-new-write
probe write 2
test "$(sql "$standby" "$count")" -eq "$((crash_count + 3))"
test "$(fingerprint "$standby" "where ts <= '$crash_cutoff'::timestamptz")" = "$crash_digest"
write_ready=$(monotonic_ns)
python3 - "$crash_start" "$db_ready" "$read_ready" "$write_ready" "$crash_count" <<'PYTIMING'
import json
import sys
start, db, read, write, samples = map(int, sys.argv[1:])
assert start <= db <= read <= write and samples > 0
print(json.dumps(dict(profile="immediate-db-stop",
    db_verified_seconds=round((db-start)/1e9, 3),
    http_read_verified_seconds=round((read-start)/1e9, 3),
    http_write_verified_seconds=round((write-start)/1e9, 3),
    pre_crash_samples=samples, recovered_samples=samples,
    post_recovery_samples=samples+3, physical_power_loss=False)))
PYTIMING
echo 'PASS unclean PostgreSQL restart, exact sample digest, HTTP read without resend and new write'
