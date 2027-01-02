#!/bin/sh
set -eu
# Run on Linux from repo root with postgres 16 tools in PATH and a debug build.
# Always create a private cluster. Abort if the chosen port cannot be bound.
umask 077
dbdir=$(mktemp -d)
initdb -D "$dbdir" -A trust -U postgres >/dev/null
# Choose a free loopback port. PostgreSQL must own it before any test writes.
port=$(python3 - <<'PY'
import socket
with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    print(listener.getsockname()[1])
PY
)
postgres -D "$dbdir" -p "$port" -k '' -h 127.0.0.1 >"$dbdir/log" 2>&1 &
db=$!
cleanup() {
  kill "$db" ${srv:-} ${pull:-} ${w1:-} ${w2:-} 2>/dev/null || true
  wait || true
  rm -rf -- "$dbdir"
}
trap cleanup EXIT
export PGPORT="$port" PGHOST=127.0.0.1 PGUSER=postgres
tries=0
until kill -0 "$db" 2>/dev/null && [ -f "$dbdir/postmaster.pid" ] &&
  [ "$(head -n 1 "$dbdir/postmaster.pid")" = "$db" ] &&
  [ "$(psql -XAt -d postgres -c 'SHOW data_directory' 2>/dev/null || true)" = "$dbdir" ]; do
  tries=$((tries + 1))
  if ! kill -0 "$db" 2>/dev/null || [ "$tries" -ge 50 ]; then
    tail -n 20 "$dbdir/log" >&2
    exit 1
  fi
  sleep 0.2
done
# Allocate separate ephemeral loopback ports, then wait for both owned
# processes and the actual database migration. A fixed sleep is not a
# readiness barrier, especially on a shared CI runner.
set -- $(python3 - <<'PYPORT'
import socket
with socket.socket() as server, socket.socket() as agent:
    server.bind(("127.0.0.1",0))
    agent.bind(("127.0.0.1",0))
    print(server.getsockname()[1],agent.getsockname()[1])
PYPORT
)
export LAB_SERVER_PORT="$1" LAB_PULL_PORT="$2"
export DATABASE_URL="postgresql://postgres@127.0.0.1:$port/postgres" SITE=lab ADMIN_TOKEN=$(openssl rand -hex 24) PULL_TOKEN=$(openssl rand -hex 24) AGENT_TOKEN=$(openssl rand -hex 24) PULL_TARGETS="lab/pull-demo=127.0.0.1:$LAB_PULL_PORT"
POLL_ROLE=central BIND_ADDR="127.0.0.1:$LAB_SERVER_PORT" target/debug/server >"$dbdir/server.log" 2>&1 &
srv=$!
PULL_BIND="127.0.0.1:$LAB_PULL_PORT" MONITOR_HOST=pull-demo AGENT_MODE=pull target/debug/agent &
pull=$!
tries=0
until kill -0 "$srv" "$pull" 2>/dev/null &&
  [ "$(psql -XAtq -v ON_ERROR_STOP=1 -c "SELECT to_regclass('public.monitored_hosts') IS NOT NULL")" = t ] &&
  curl --noproxy '*' -fsS --max-time 1 "http://127.0.0.1:$LAB_SERVER_PORT/healthz" >/dev/null 2>&1 &&
  python3 -c 'import os,socket; socket.create_connection(("127.0.0.1",int(os.environ["LAB_PULL_PORT"])),timeout=1).close()' 2>/dev/null; do
  tries=$((tries + 1))
  if ! kill -0 "$srv" "$pull" 2>/dev/null || [ "$tries" -ge 100 ]; then
    echo 'FAIL worker lab server/agent readiness or schema migration' >&2
    tail -n 20 "$dbdir/server.log" >&2
    exit 1
  fi
  sleep 0.2
done
echo 'PASS worker lab central API, migrated schema and pull port ready before fixture writes'
psql -v ON_ERROR_STOP=1 -c "insert into monitored_hosts(site,host,mode,next_poll) values ('lab','pull-demo','pull',now()),('other','pull-demo','pull',now());"
env -u ADMIN_TOKEN -u AGENT_TOKEN POLL_ROLE=worker WORKER_ID=a target/debug/server &
w1=$!
env -u ADMIN_TOKEN -u AGENT_TOKEN POLL_ROLE=worker WORKER_ID=b target/debug/server &
w2=$!
# Registration and a completed poll are asynchronous. Fail immediately on
# duplicate successes or any worker failure; bound only the readiness wait.
python3 - <<'PY'
import urllib.request as u,os,json,time
url='http://127.0.0.1:'+os.environ['LAB_SERVER_PORT']+'/api/workers'
opener=u.build_opener(u.ProxyHandler({}))
deadline=time.monotonic()+30
while True:
    with opener.open(u.Request(url,headers={'Authorization':'Bearer '+os.environ['ADMIN_TOKEN']}),timeout=2) as response:
        workers=json.load(response)
    succeeded=sum(x['succeeded'] for x in workers)
    failed=sum(x['failed'] for x in workers)
    assert succeeded<=1 and failed==0,workers
    if len(workers)==2 and all(x['online'] and x['sites']==['lab'] for x in workers) and succeeded==1:
        break
    assert time.monotonic()<deadline, 'worker registration/poll timeout'
    time.sleep(.2)
print('PASS two workers, one successful poll')
PY
test "$(psql -Atc "select count(*) from samples")" -eq 3
test "$(psql -Atc "select count(*) from monitored_hosts where site='other' and last_seen is null")" -eq 1
echo 'PASS exactly one set of core samples, unassigned site untouched'
kill "$w1"
wait "$w1" || true
w1=
psql -v ON_ERROR_STOP=1 -c "UPDATE monitored_hosts SET next_poll=now() WHERE site='lab';"
tries=0
while :; do
  count=$(psql -XAtq -v ON_ERROR_STOP=1 -c "select count(*) from samples")
  [ "$count" -le 6 ] || { echo 'FAIL duplicate samples after worker stop' >&2; exit 1; }
  [ "$count" -eq 6 ] && break
  tries=$((tries+1))
  if ! kill -0 "$w2" 2>/dev/null || [ "$tries" -ge 150 ]; then
    echo 'FAIL remaining worker did not complete next cycle' >&2
    exit 1
  fi
  sleep 0.2
done
echo 'PASS remaining worker handled next cycle'
