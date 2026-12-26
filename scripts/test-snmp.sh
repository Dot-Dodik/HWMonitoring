#!/bin/sh
# Disposable Net-SNMP agent restricted to a single local scalar.
set -eu
umask 077
dir=$(mktemp -d)
cleanup(){
  kill ${api:-} ${device:-} ${db:-} 2>/dev/null || true
  wait || true
  rm -rf -- "$dir"
}
trap cleanup EXIT
# Allocate independent ephemeral loopback endpoints for this fixture.
# The ports are released before the daemons bind them; process readiness
# is still checked, and no polling request is retried.
set -- $(python3 - <<'PY'
import socket
with socket.socket() as db, socket.socket() as api, socket.socket(type=socket.SOCK_DGRAM) as snmp:
    for sock in (db, api, snmp):
        sock.bind(("127.0.0.1", 0))
    print(*(sock.getsockname()[1] for sock in (db, api, snmp)))
PY
)
test "$#" = 3
pg_port=$1
export LAB_API_PORT=$2
snmp_port=$3
check_alive(){
  if ! kill -0 "$1" 2>/dev/null; then
    echo "Disposable $2 exited before the test completed" >&2
    exit 1
  fi
}
initdb -D "$dir/pg" -A trust -U postgres >/dev/null
postgres -D "$dir/pg" -p "$pg_port" -k '' -h 127.0.0.1 >"$dir/pglog" 2>&1 &
db=$!
mkdir -p "$dir/conf/lab/device" "$dir/state"
auth=$(openssl rand -hex 20)
priv=$(openssl rand -hex 20)
cat > "$dir/fixture.conf" <<EOF
agentaddress udp:127.0.0.1:$snmp_port
createUser localtest SHA-256 "$auth" AES "$priv"
rouser localtest priv .1.3.6.1.2.1.1.3
EOF
cat > "$dir/conf/lab/device/snmp.conf" <<EOF
defSecurityName localtest
defAuthType SHA-256
defPrivType AES
defAuthPassphrase $auth
defPrivPassphrase $priv
EOF
SNMP_PERSISTENT_DIR="$dir/state" MIBS='' snmpd -f -Lo -C -c "$dir/fixture.conf" -p "$dir/pid" >"$dir/device.log" 2>&1 &
device=$!
sleep 1
check_alive "$db" PostgreSQL
check_alive "$device" SNMP
export ADMIN_TOKEN=$(openssl rand -hex 24) AGENT_TOKEN=$(openssl rand -hex 24)
export DATABASE_URL=postgresql://postgres@127.0.0.1:"$pg_port"/postgres BIND_ADDR=127.0.0.1:"$LAB_API_PORT"
export POLL_ROLE=central PULL_TARGETS=lab/device=snmpv3:127.0.0.1:"$snmp_port" SNMP_CONFIG_ROOT="$dir/conf"
target/debug/server >"$dir/api.log" 2>&1 &
api=$!
# The server may still be migrating its private database on a busy runner.
# Only probe readiness. Do not retry the state-changing test requests.
attempt=0
until curl --noproxy '*' -fs --max-time 1 "http://127.0.0.1:$LAB_API_PORT/healthz" >/dev/null; do
  check_alive "$api" server
  check_alive "$db" PostgreSQL
  check_alive "$device" SNMP
  attempt=$((attempt + 1))
  if [ "$attempt" -ge 50 ]; then
    echo "Disposable server did not become ready" >&2
    exit 1
  fi
  sleep 0.2
done
check_alive "$api" server
check_alive "$db" PostgreSQL
check_alive "$device" SNMP
python3 - <<'PY'
import json,os,http.client
def call(path,data=None,expected=200):
    client=http.client.HTTPConnection("127.0.0.1",int(os.environ["LAB_API_PORT"]),timeout=12)
    client.request("POST" if data is not None else "GET","/api/"+path,
                   json.dumps(data) if data is not None else None,
                   {"Authorization":"Bearer "+os.environ["ADMIN_TOKEN"],"Content-Type":"application/json"})
    res=client.getresponse()
    assert res.status==expected,(path,res.status)
    body=res.read()
    client.close()
    if body:return json.loads(body)

cfg=dict(site="lab",host="device",mode="pull",alias="Lab",status="enabled")
call("hosts",dict(cfg,host="not-registered"),422)
path="hosts/"+str(call("hosts",cfg)["id"])
call(path+"/poll",{},204)
svc,=call(path)["services"]
assert svc["name"]=="SNMP.Uptime" and svc["unit"]=="s" and svc["value"]>=0
assert svc["decision"]=="new"
call(path+"/services/"+str(svc["id"]),dict(decision="active",previous="new",seen=svc["seen"],misses=0),204)
call(path+"/poll",{},204)
assert call("dashboard")["matches"]==1
print("PASS isolated SNMPv3 authPriv uptime, registered host, discovery and acceptance")
PY
