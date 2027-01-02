#!/bin/sh
# Only the disposable GitHub-hosted lab, before any user activation.
set -eu
test "${GITHUB_ACTIONS:-}" = true
test "${RUNNER_ENVIRONMENT:-}" = github-hosted
grep -qx LAB_IP=127.0.0.1 .env
umask 077
tmp=$(mktemp -d)
source_lab() {
    docker compose -p hwmon-v20-lab -f compose.omv-lab.yaml "$@"
}
recovered() {
    docker compose --project-directory "$PWD" --env-file "$tmp/lab.env" \
        -p "restore-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT" -f "$tmp/compose.omv-lab.yaml" "$@"
}
recovered_wrong_key() {
    docker compose --project-directory "$PWD" --env-file "$tmp/wrong-key.env" \
        -p "restore-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT" -f "$tmp/compose.omv-lab.yaml" "$@"
}
cleanup() {
    if test -f "$tmp/lab.env" && test -f "$tmp/compose.omv-lab.yaml"; then
        recovered down -v || true
    fi
    # The profile is disposable and guarded at entry. Clean the source on
    # failure as well, so no lab credential/volume survives a failed run.
    source_lab down -v || true
    rm -rf "$tmp"
}
trap cleanup EXIT

# Compare every public table, including empty queues, without printing its rows.
snapshot() {
    "$1" exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon <<'SQL'
SET timezone = 'UTC';
SELECT format(
    'SELECT %L, count(*), sha256(convert_to(coalesce(string_agg(payload, chr(10) ORDER BY payload COLLATE "C"), ''''), ''UTF8'')) FROM (SELECT to_jsonb(t)::text AS payload FROM %I.%I t) rows_to_hash',
    tablename, schemaname, tablename)
FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename
\gexec
SQL
}

check_samples() {
    count=$("$1" exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon \
        -c "SELECT count(*) FROM samples s JOIN checks c ON c.id=s.check_id WHERE c.site='lab' AND c.host='demo-omv'")
    test "$count" = 3 || return 1
    "$1" exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon <<'SQL'
SET timezone = 'UTC';
SELECT encode(sha256(convert_to(string_agg(to_jsonb(s)::text, chr(10)
       ORDER BY to_jsonb(s)::text COLLATE "C"),'UTF8')),'hex')
FROM samples s JOIN checks c ON c.id=s.check_id
WHERE c.site='lab' AND c.host='demo-omv';
SQL
}

# Compare database-scoped DDL, constraints/indexes/functions/triggers,
# object owners and ACLs. pg_dump's randomized restrict nonce is the only
# normalized content. Do not emit the schema text or confuse it with data.
schema_digest() {
    "$1" exec -T db pg_dump --schema-only -U rustmon rustmon > "$tmp/schema.sql" || return 1
    python3 tests/omv-schema-audit.py "$tmp/schema.sql"
}
check_schema() {
    schema_digest "$1" > "$tmp/schema-current" || return 1
    cmp "$tmp/schema-original" "$tmp/schema-current"
}
# Capture the stable public catalog and sentinel in the separate probe DB.
# Never operate on the source database or reuse the failed target for recovery.
abort_probe_catalog() {
    recovered exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d lab_restore_abort <<'SQL'
SELECT 'class',c.relname,c.relkind,pg_get_userbyid(c.relowner),coalesce(c.relacl::text,''),
    CASE WHEN c.relkind='i' THEN pg_get_indexdef(c.oid) ELSE '' END
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
WHERE n.nspname='public' ORDER BY c.relname;
SELECT 'proc',count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public';
SELECT 'type',count(*) FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace WHERE n.nspname='public';
SELECT 'constraint',count(*) FROM pg_constraint c JOIN pg_namespace n ON n.oid=c.connamespace WHERE n.nspname='public';
SELECT 'trigger',count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
    JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public';
SELECT 'sentinel',id,note FROM public.lab_restore_conflict ORDER BY id;
SQL
}
abort_probe() {
    recovered exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d postgres \
        -c 'CREATE DATABASE lab_restore_abort TEMPLATE template0'
    recovered exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d lab_restore_abort <<'SQL'
CREATE TABLE public.lab_restore_conflict(id integer PRIMARY KEY, note text NOT NULL);
INSERT INTO public.lab_restore_conflict VALUES (734,'restore-abort-sentinel');
-- This name is an index in the backup, created in its post-data section.
CREATE INDEX samples_recent ON public.lab_restore_conflict(id);
SQL
    abort_probe_catalog > "$tmp/abort-before"
    test "$(wc -l < "$tmp/abort-before")" -eq 8
    # The archive is intact and data must have been processed before the
    # intentional post-data conflict. Keep verbose/error logs private.
    if recovered exec -T db pg_restore --single-transaction --exit-on-error --verbose \
           -U rustmon -d lab_restore_abort < "$tmp/backup" > "$tmp/abort-log" 2>&1; then
        echo 'FAIL intentional late restore conflict was accepted' >&2
        return 1
    fi
    python3 - "$tmp/abort-log" <<'PYABORT'
import sys
from pathlib import Path
path=Path(sys.argv[1])
assert 0 < path.stat().st_size <= 2*1024*1024
lines=path.read_text().splitlines()
data=[i for i,line in enumerate(lines) if 'processing data for table "public.samples"' in line]
conflict=[i for i,line in enumerate(lines) if 'relation "samples_recent" already exists' in line]
late=[i for i,line in enumerate(lines) if 'creating INDEX "public.samples_recent"' in line]
assert len(data)==len(conflict)==len(late)==1 and data[0]<late[0]<conflict[0], (
    "expected post-data conflict not observed", len(data),len(late),len(conflict))
PYABORT
    abort_probe_catalog > "$tmp/abort-after"
    cmp "$tmp/abort-before" "$tmp/abort-after"
    test "$(recovered exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d lab_restore_abort \
        -c "SELECT (to_regclass('public.samples') IS NULL AND to_regclass('public.checks') IS NULL)")" = t
    # Even sequence state and global OID allocation are not promised to be
    # reusable: discard the failed DB rather than restoring over it.
    recovered exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d postgres \
        -c 'DROP DATABASE lab_restore_abort'
    test "$(recovered exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d postgres \
        -c "SELECT count(*) FROM pg_database WHERE datname='lab_restore_abort'")" = 0
    test "$(recovered exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon \
        -c "SELECT count(*) FROM pg_tables WHERE schemaname='public'")" = 0
    echo 'PASS post-data restore conflict rolled back all probe objects and preserved sentinel; failed database discarded'
}

# Verify the actual running image, not just the image tag in Compose.
running_image() {
    cid=$("$1" ps -q server)
    test -n "$cid" || return 1
    docker inspect "$cid" --format '{{.Image}}'
}

# Read exact values without sending another ingest report.
check_dashboard() {
    # Before account initialization the static token is valid. After TOTP
    # activation use only the archived authenticated session via private stdin.
    if test -f "$tmp/session.json"; then
        python3 -c 'import json,pathlib,sys; p=pathlib.Path(sys.argv[1]); assert p.stat().st_mode & 0o077 == 0; print(json.loads(p.read_text())["active"])' "$tmp/session.json" |
            "$1" exec -T server sh -eu -c 'IFS= read -r token; curl -fsS -H "Authorization: Bearer $token" "http://127.0.0.1:8080/api/dashboard?site=lab&q=demo-omv"'
    else
        "$1" exec -T server sh -eu -c 'curl -fsS -H "Authorization: Bearer $ADMIN_TOKEN" "http://127.0.0.1:8080/api/dashboard?site=lab&q=demo-omv"'
    fi | python3 -c '
import json,sys
data=json.load(sys.stdin)
assert data["matches"] == 3 and len(data["rows"]) == 3
assert all(r["site"] == "lab" and r["host"] == "demo-omv" for r in data["rows"])
assert {r["service"]:r["value"] for r in data["rows"]} == {"CPU":96,"Memory":81,"Filesystem /":21}
'
}
# Verify actual published host ports, rather than trusting YAML alone.
check_published_ports() {
    for service in db server gateway; do
        cid=$("$1" ps -q "$service")
        test -n "$cid"
        docker inspect "$cid" --format '{{json .NetworkSettings.Ports}}' |
            python3 -c '
import json,sys
ports=json.load(sys.stdin) or {}
actual=sorted((port,b["HostIp"],b["HostPort"])
              for port,bindings in ports.items() for b in (bindings or []))
expected=[("443/tcp","127.0.0.1","18444")] if sys.argv[1]=="gateway" else []
assert actual == expected, "unexpected published port in lab"
' "$service"
    done
}

# The archived lab CA is the only trust anchor. Use fixed loopback and read
# tokens from the private archive, never from command-line arguments or logs.
check_https() {
    case "$1" in source|restart|restored) ;; *) return 1 ;; esac
    curl -fsS --retry 15 --retry-all-errors --retry-delay 1 --max-time 10 \
        --noproxy '*' --cacert "$tmp/root.crt" https://127.0.0.1:18444/healthz >/dev/null
    python3 - "$tmp/root.crt" "$tmp/lab.env" "$tmp/session.json" "$1" <<'PYHTTPS'
import http.client,json,re,secrets,ssl,sys
from contextlib import closing
from pathlib import Path
ca,env,sessionfile,phase=sys.argv[1:]
path=Path(env)
assert path.stat().st_mode & 0o077 == 0, "lab credential copy is not private"
keys={}
for line in path.read_text().splitlines():
    key,sep,value=line.partition("=")
    if key in ("LAB_IP","ADMIN_TOKEN","AGENT_TOKEN"):
        assert sep and key not in keys, "invalid lab credential copy"
        keys[key]=value
assert keys["LAB_IP"] == "127.0.0.1", "only loopback is allowed"
admin,agent=keys["ADMIN_TOKEN"],keys["AGENT_TOKEN"]
assert admin != agent and all(re.fullmatch(r"[0-9a-f]{64}", v) for v in (admin,agent))
invalid=secrets.token_hex(32)
while invalid in (admin,agent):
    invalid=secrets.token_hex(32)
# No certificate check may be bypassed. An empty trust store must fail before
# any HTTP request or credential is sent to the gateway.
untrusted=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
try:
    with closing(http.client.HTTPSConnection("127.0.0.1",18444,timeout=8,context=untrusted)) as conn:
        conn.connect()
except ssl.SSLCertVerificationError:
    pass
else:
    raise AssertionError("untrusted gateway certificate accepted")
trusted=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
trusted.load_verify_locations(cafile=ca)
assert trusted.check_hostname and trusted.verify_mode == ssl.CERT_REQUIRED

def request(token=None,path="/api/dashboard?site=lab&q=demo-omv"):
    headers={} if token is None else {"Authorization": "Bearer "+token}
    with closing(http.client.HTTPSConnection("127.0.0.1",18444,timeout=8,context=trusted)) as conn:
        conn.request("GET",path,headers=headers)
        response=conn.getresponse()
        body=response.read(262145)
        assert len(body) <= 262144, "lab dashboard response exceeds bound"
        return response.status,body

session=admin
actor="token/admin"
denied=(None,invalid,agent)
if phase != "source":
    private=Path(sessionfile)
    assert private.stat().st_mode & 0o077 == 0
    session=json.loads(private.read_text())["active"]
    assert re.fullmatch(r"s\.[0-9a-f]{64}", session)
    actor="local/hwadmin"
    denied+=(admin,)
for token in denied:
    status,_=request(token)
    assert status == 401, f"unexpected unauthorized lab status: {status}"
status,body=request(session)
assert status == 200, f"archived credential rejected: {status}"
data=json.loads(body)
assert data["role"] == "admin" and data["actor"] == actor
assert data["matches"] == 3 and len(data["rows"]) == 3
assert all(r["site"] == "lab" and r["host"] == "demo-omv" for r in data["rows"])
assert {r["service"]:r["value"] for r in data["rows"]} == {"CPU":96,"Memory":81,"Filesystem /":21}
if phase in ("restart","restored"):
    # The fleet already exists on both restart and restored copy. The source
    # phase deliberately runs before seeding, so never confuse a resend with recovery.
    status,body=request(session,"/api/dashboard?site=restore-fleet")
    fleet=json.loads(body)
    assert status==200 and fleet["hosts"]==10000 and fleet["matches"]==100000
    for i in (0,9999):
        host=f"fleet-{i:05d}"
        status,body=request(session,"/api/dashboard?site=restore-fleet&q="+host)
        data=json.loads(body)
        assert status==200 and data["matches"]==10 and len(data["rows"])==10
        assert all(r["site"]=="restore-fleet" and r["host"]==host for r in data["rows"])
        assert {r["service"]:r["value"] for r in data["rows"]}=={
            f"Service {j:02d}":(i%10)*5+j+2 for j in range(1,11)}
    print("PASS HTTPS fleet 10000 hosts/100000 services, boundary host values, phase="+phase)
print("PASS HTTPS lab phase="+phase+" archived CA/credential; untrusted CA and unauthorized tokens rejected")
PYHTTPS
}
# Hash only authentication state; never print password verifiers or digests.
auth_snapshot() {
    "$1" exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon <<'SQL'
SET timezone = 'UTC';
SELECT 'local_admin',count(*),sha256(convert_to(coalesce(string_agg(to_jsonb(a)::text,
    chr(10) ORDER BY to_jsonb(a)::text COLLATE "C"),''),'UTF8')) FROM local_admin a;
SELECT 'sessions',count(*),sha256(convert_to(coalesce(string_agg(to_jsonb(s)::text,
    chr(10) ORDER BY to_jsonb(s)::text COLLATE "C"),''),'UTF8')) FROM directory_sessions s;
SELECT format(
    'SELECT %L,count(*),sha256(convert_to(coalesce(string_agg(payload,chr(10) ORDER BY payload COLLATE "C"),''''),''UTF8'')) FROM (SELECT to_jsonb(t)::text AS payload FROM %I.%I t) rows_to_hash',
    tablename,schemaname,tablename)
FROM pg_tables WHERE schemaname='public'
 AND tablename IN ('authentication_policy','totp_factors','totp_recovery_codes','totp_enrollment_requests','totp_login_limits')
ORDER BY tablename
\gexec
SQL
}
session_count() {
    "$1" exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon \
        -c 'SELECT count(*) FROM directory_sessions s JOIN authentication_policy p ON p.singleton AND s.policy_revision=p.revision WHERE s.expires>now()'
}
check_sessions() {
    python3 tests/omv-session-recovery.py "$1" "$tmp/root.crt" "$tmp/lab.env" "$tmp/session.json"
}
# The factor ciphertext, recovery digests and policy are covered by auth_snapshot.
# Assert only counts/metadata here; never print the sealed bytes or proofs.
check_totp() {
    expected_codes=$2
    state=$("$1" exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon <<'SQL'
SELECT revision,google_oidc_enabled,totp_enabled,
    (SELECT count(*) FROM totp_factors WHERE provider='local' AND subject='hwadmin'
        AND octet_length(sealed)=48 AND last_step IS NOT NULL),
    (SELECT count(*) FROM totp_recovery_codes),
    (SELECT count(*) FROM totp_enrollment_requests)
FROM authentication_policy WHERE singleton;
SQL
)
    test "$state" = "2|f|t|1|$expected_codes|0"
}
factor_step() {
    "$1" exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon \
        -c "SELECT last_step FROM totp_factors WHERE provider='local' AND subject='hwadmin'"
}
# No delivery worker may become enabled in either stack, even if queued
# synthetic work is overdue. Inspect flags and actual container environment.
check_delivery_disabled() {
    cid=$("$1" ps -q server)
    test -n "$cid"
    docker inspect "$cid" --format '{{json .Config.Env}}' | python3 -c '
import json,sys
blocked={"WHATSAPP_URL","TELEGRAM_URL","SMTP_URL","WEBHOOK_URL","WEBHOOK_ID"}
assert not any(k in blocked and v for k,_,v in (entry.partition("=") for entry in json.load(sys.stdin)))
'
    flags=$("$1" exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon \
        -c "SELECT (SELECT enabled='{}'::text[] FROM delivery_channels WHERE singleton)
            AND (SELECT channel IS NULL FROM webhook_config WHERE singleton)")
    test "$flags" = t
}
queue_snapshot() {
    "$1" exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon <<'SQL'
SET timezone = 'UTC';
SELECT format(
    'SELECT %L,count(*),sha256(convert_to(coalesce(string_agg(payload,chr(10) ORDER BY payload COLLATE "C"),''''),''UTF8'')) FROM (SELECT to_jsonb(t)::text AS payload FROM %I.%I t) rows_to_hash',
    tablename,schemaname,tablename)
FROM pg_tables WHERE schemaname='public'
 AND tablename IN ('contact_queue','webhook_queue','host_cardbook')
ORDER BY tablename
\gexec
SQL
}
check_queue_states() {
    states=$("$1" exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon <<'SQL'
SELECT count(*),count(*) FILTER(WHERE due<=now() AND delivered IS NULL AND attempts=2),
       count(*) FILTER(WHERE due IS NULL AND delivered IS NOT NULL AND attempts=3),
       count(*) FILTER(WHERE due IS NULL AND delivered IS NULL AND attempts=5)
FROM contact_queue;
SELECT count(*),count(*) FILTER(WHERE due<=now() AND delivered IS NULL AND attempts=2),
       count(*) FILTER(WHERE due IS NULL AND delivered IS NOT NULL AND attempts=3 AND response=204),
       count(*) FILTER(WHERE due IS NULL AND delivered IS NULL AND attempts=5 AND response=503)
FROM webhook_queue;
SQL
)
    test "$states" = '3|1|1|1
3|1|1|1'
}
sequences() {
    "$1" exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon <<'SQL'
SELECT format('SELECT %L,last_value,is_called FROM %I.%I',
       sequencename,schemaname,sequencename)
FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename
\gexec
SQL
}
verify_new_ids() {
    recovered exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon <<'SQL' |
SELECT 'monitored_hosts_id_seq',count(*),min(id) FROM monitored_hosts WHERE site='restore-write';
SELECT 'checks_id_seq',count(*),min(id) FROM checks WHERE site='restore-write';
SELECT 'events_id_seq',count(*),min(e.id) FROM events e JOIN checks c ON c.id=e.check_id WHERE c.site='restore-write';
SELECT 'notifications_id_seq',count(*),min(n.id) FROM notifications n JOIN checks c ON c.id=n.check_id WHERE c.site='restore-write';
SQL
    python3 -c '
import sys
limits={}
for line in open(sys.argv[1]):
    name,value,called=line.strip().split("|")
    limits[name]=(int(value),called)
expected={"monitored_hosts_id_seq":1,"checks_id_seq":3,"events_id_seq":3,"notifications_id_seq":2}
seen=set()
for line in sys.stdin:
    name,count,first=line.strip().split("|")
    assert name not in seen and int(count)==expected[name]
    assert limits[name][1]=="t" and int(first)>limits[name][0], "restored sequence reused pre-backup ID"
    seen.add(name)
assert seen==expected.keys()
' "$tmp/sequences-original"
}
# Exact full-inventory oracle and identity digest in the same disposable cluster.
check_fleet() {
    "$1" exec -T db psql -XqAt -v ON_ERROR_STOP=1 -v fixture_ms="$fleet_ms" -U rustmon -d rustmon \
        < tests/omv-recovery-fleet-audit.sql > "$tmp/fleet-audit-raw" || return 1
    python3 -c '
import re,sys
lines=sys.stdin.read().splitlines()
assert len(lines)==3 and lines[0]=="0|0|0|300000|300000|100000|10000", "restore fleet oracle mismatch"
assert all(re.fullmatch(r"[0-9a-f]{64}", line) for line in lines[1:]), "missing fleet identities digest"
print("\n".join(lines))
' < "$tmp/fleet-audit-raw"
}
monotonic_ns() { python3 -c 'import time; print(time.monotonic_ns())'; }

cp .git/omv-lab-root.crt "$tmp/root.crt"
cp .env "$tmp/lab.env"
chmod 600 "$tmp/lab.env"
cp compose.omv-lab.yaml "$tmp/compose.omv-lab.yaml"
source_image=$(running_image source_lab)
test -n "$source_image"
check_dashboard source_lab
check_published_ports source_lab
check_delivery_disabled source_lab
check_https source
check_sessions seed
test "$(session_count source_lab)" = 1
check_totp source_lab 6
original_step=$(factor_step source_lab)
case "$original_step" in ''|*[!0-9]*) exit 1 ;; esac
auth_snapshot source_lab > "$tmp/auth-original"
source_lab stop gateway server
fleet_ms=$(source_lab exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon \
    < tests/omv-recovery-fleet.sql)
case "$fleet_ms" in ''|*[!0-9]*) echo 'FAIL invalid fleet seed timestamp' >&2; exit 1 ;; esac
check_fleet source_lab > "$tmp/fleet-original"
echo 'PASS fixture 10000 hosts, 100000 services, 300000 exact historical samples'
source_lab exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon \
    < tests/omv-recovery-queues.sql >/dev/null
check_queue_states source_lab
queue_snapshot source_lab > "$tmp/queues-original"
sequences source_lab > "$tmp/sequences-original"
test -s "$tmp/sequences-original"
sample_digest=$(check_samples source_lab)
test "${#sample_digest}" -eq 64
snapshot source_lab > "$tmp/original"
test -s "$tmp/original"
python3 tests/omv-schema-audit.py --self-test
schema_digest source_lab > "$tmp/schema-original"
test "$(wc -c < "$tmp/schema-original")" -eq 65
backup_started=$(monotonic_ns)
source_lab exec -T db pg_dump -Fc -U rustmon rustmon > "$tmp/backup"
backup_finished=$(monotonic_ns)
backup_bytes=$(wc -c < "$tmp/backup")
source_lab run --rm --no-deps -T --entrypoint tar gateway -C /data -cf - . > "$tmp/tlsdata.tar"
source_lab run --rm --no-deps -T --entrypoint tar gateway -C /config -cf - . > "$tmp/tlsconfig.tar"
(cd "$tmp" && sha256sum backup lab.env compose.omv-lab.yaml root.crt tlsdata.tar tlsconfig.tar schema-original > checksum)
# Prove the checksum gate rejects damage without changing the original backup.
mkdir "$tmp/corrupt"
cp "$tmp/backup" "$tmp/corrupt/backup"
sed -n '/  backup$/p' "$tmp/checksum" > "$tmp/corrupt/checksum"
test -s "$tmp/corrupt/checksum"
(cd "$tmp/corrupt" && sha256sum --status -c checksum)
printf 'fixture corruption\n' >> "$tmp/corrupt/backup"
if (cd "$tmp/corrupt" && sha256sum --status -c checksum); then
    echo 'FAIL modified backup passed checksum gate' >&2
    exit 1
fi
echo 'PASS corrupted backup rejected by checksum before restore'
source_lab down
source_lab up -d --no-build --wait --wait-timeout 180
test "$(running_image source_lab)" = "$source_image"
test "$(check_samples source_lab)" = "$sample_digest"
check_dashboard source_lab
test "$(check_samples source_lab)" = "$sample_digest"
source_lab exec -T gateway cat /data/caddy/pki/authorities/local/root.crt > "$tmp/restarted.crt"
cmp "$tmp/root.crt" "$tmp/restarted.crt"
check_published_ports source_lab
check_delivery_disabled source_lab
check_queue_states source_lab
queue_snapshot source_lab > "$tmp/queues-restart"
cmp "$tmp/queues-original" "$tmp/queues-restart"
check_https restart
check_sessions restart
check_totp source_lab 6
test "$(factor_step source_lab)" = "$original_step"
auth_snapshot source_lab > "$tmp/auth-restart"
cmp "$tmp/auth-original" "$tmp/auth-restart"
check_fleet source_lab > "$tmp/fleet-restart"
cmp "$tmp/fleet-original" "$tmp/fleet-restart"
check_schema source_lab
test "$(check_samples source_lab)" = "$sample_digest"
source_lab down

restore_started=$(monotonic_ns)
(cd "$tmp" && sha256sum -c checksum)
# Only the archived configuration supplies Compose interpolation for the copy.
unset LAB_IP LAB_REV LAB_OWNER DB_PASSWORD ADMIN_TOKEN AGENT_TOKEN TOTP_STORAGE_KEY
recovered config --quiet
recovered up -d --wait --wait-timeout 180 db
restore_abort_start=$(monotonic_ns)
abort_probe
restore_abort_end=$(monotonic_ns)
(cd "$tmp" && sha256sum --status -c checksum)
recovered exec -T db pg_restore --single-transaction --exit-on-error -U rustmon -d rustmon < "$tmp/backup"
snapshot recovered > "$tmp/restored"
cmp "$tmp/original" "$tmp/restored"
check_schema recovered
schema_probe_start=$(monotonic_ns)
# Deliberately introduce one harmless index on the restored copy only.
# The verifier has to reject the drift, then accept the exact schema again.
recovered exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon \
    -c 'CREATE INDEX lab_schema_probe ON public.totp_factors(last_step)'
schema_digest recovered > "$tmp/schema-drift"
if cmp -s "$tmp/schema-original" "$tmp/schema-drift"; then
    echo 'FAIL schema drift not detected' >&2
    exit 1
fi
recovered exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon \
    -c 'DROP INDEX public.lab_schema_probe'
check_schema recovered
schema_probe_end=$(monotonic_ns)
echo 'PASS restored schema/owner/ACL digest, extra index rejected and removed on disposable copy'
check_fleet recovered > "$tmp/fleet-db-restored"
cmp "$tmp/fleet-original" "$tmp/fleet-db-restored"
sequences recovered > "$tmp/sequences-restored"
cmp "$tmp/sequences-original" "$tmp/sequences-restored"
check_queue_states recovered
queue_snapshot recovered > "$tmp/queues-restored"
cmp "$tmp/queues-original" "$tmp/queues-restored"
test "$(check_samples recovered)" = "$sample_digest"
db_verified=$(monotonic_ns)
recovered run --rm --no-deps -T --entrypoint tar gateway -C /data -xf - < "$tmp/tlsdata.tar"
recovered run --rm --no-deps -T --entrypoint tar gateway -C /config -xf - < "$tmp/tlsconfig.tar"
recovered up -d --no-build --wait --wait-timeout 180 server gateway
restored_image=$(running_image recovered)
test "$source_image" = "$restored_image"
recovered exec -T gateway cat /data/caddy/pki/authorities/local/root.crt > "$tmp/recovered.crt"
cmp "$tmp/root.crt" "$tmp/recovered.crt"
curl -fsS --retry 15 --retry-all-errors --retry-delay 1 --max-time 10 \
    --noproxy '*' --cacert "$tmp/root.crt" https://127.0.0.1:18444/healthz >/dev/null
tls_verified=$(monotonic_ns)
check_published_ports recovered
check_delivery_disabled recovered
test "$(check_samples recovered)" = "$sample_digest"
check_dashboard recovered
test "$(check_samples recovered)" = "$sample_digest"
api_verified=$(monotonic_ns)
check_https restored
test "$(check_samples recovered)" = "$sample_digest"
https_verified=$(monotonic_ns)
auth_snapshot recovered > "$tmp/auth-restored"
cmp "$tmp/auth-original" "$tmp/auth-restored"
check_schema recovered
check_totp recovered 6
test "$(factor_step recovered)" = "$original_step"

# Fault injection is restricted to the disposable restored project. Keep the
# original env and CA unchanged; use a separately generated key in a private
# env file and recreate only server/gateway, never the source or its database.
key_fault_start=$(monotonic_ns)
python3 - "$tmp/lab.env" "$tmp/wrong-key.env" <<'PYKEY'
import base64,re,secrets,sys
from pathlib import Path
src,dst=map(Path,sys.argv[1:])
assert src.stat().st_mode & 0o077 == 0
lines=src.read_text().splitlines()
keys=[line for line in lines if line.startswith("TOTP_STORAGE_KEY=")]
assert len(keys)==1
old=keys[0].split("=",1)[1]
assert re.fullmatch(r"[A-Za-z0-9_-]{43}",old)
wrong=base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
assert wrong!=old
with dst.open("x") as f:
    f.write("\n".join("TOTP_STORAGE_KEY="+wrong if line==keys[0] else line for line in lines)+"\n")
assert dst.stat().st_mode & 0o077 == 0
PYKEY
recovered_wrong_key up -d --no-build --force-recreate --no-deps --wait --wait-timeout 180 server gateway
test "$(running_image recovered)" = "$source_image"
check_https restored
check_sessions wrong-key
test "$(session_count recovered)" = 1
check_totp recovered 5
test "$(factor_step recovered)" = "$original_step"
# Verify the expected single recovery-code consumption and the rate limiter
# separately. Everything else in the authentication snapshot must match.
auth_snapshot recovered > "$tmp/auth-wrong-key"
grep -vE '^totp_(recovery_codes|login_limits)\|' "$tmp/auth-original" > "$tmp/auth-original-stable"
grep -vE '^totp_(recovery_codes|login_limits)\|' "$tmp/auth-wrong-key" > "$tmp/auth-wrong-key-stable"
cmp "$tmp/auth-original-stable" "$tmp/auth-wrong-key-stable"
test "$(recovered exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon \
    -c "SELECT attempts FROM totp_login_limits WHERE provider='local' AND subject='hwadmin'")" = 1
recovered up -d --no-build --force-recreate --no-deps --wait --wait-timeout 180 server gateway
test "$(running_image recovered)" = "$source_image"
check_https restored
auth_snapshot recovered > "$tmp/auth-key-corrected"
cmp "$tmp/auth-wrong-key" "$tmp/auth-key-corrected"
key_fault_end=$(monotonic_ns)

check_sessions restore
test "$(session_count recovered)" = 0
check_totp recovered 4
test "$(factor_step recovered)" -gt "$original_step"
test "$(check_samples recovered)" = "$sample_digest"
sessions_verified=$(monotonic_ns)
check_queue_states recovered
queue_snapshot recovered > "$tmp/queues-before-write"
cmp "$tmp/queues-original" "$tmp/queues-before-write"
python3 tests/omv-restore-write.py "$tmp/root.crt" "$tmp/lab.env" "$tmp/session.json"
test "$(session_count recovered)" = 0
check_totp recovered 3
verify_new_ids
test "$(recovered exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon \
    -c "SELECT count(*),count(DISTINCT s.check_id),count(*) FILTER(WHERE s.value=c.value AND s.state=c.state)
        FROM samples s JOIN checks c ON c.id=s.check_id
        WHERE c.site='restore-write'")" = '3|3|3'
test "$(check_samples recovered)" = "$sample_digest"
check_queue_states recovered
queue_snapshot recovered > "$tmp/queues-after-write"
cmp "$tmp/queues-original" "$tmp/queues-after-write"
check_fleet recovered > "$tmp/fleet-copy-after-write"
cmp "$tmp/fleet-original" "$tmp/fleet-copy-after-write"
check_schema recovered
check_delivery_disabled recovered
write_verified=$(monotonic_ns)
# Stop the copy before restarting the source: both bind the same loopback port.
recovered down -v
source_lab up -d --no-build --wait --wait-timeout 180
check_https restart
check_sessions source-after-copy
check_totp source_lab 6
test "$(factor_step source_lab)" = "$original_step"
check_delivery_disabled source_lab
check_queue_states source_lab
queue_snapshot source_lab > "$tmp/queues-source-after-copy"
cmp "$tmp/queues-original" "$tmp/queues-source-after-copy"
sequences source_lab > "$tmp/sequences-source-after-copy"
cmp "$tmp/sequences-original" "$tmp/sequences-source-after-copy"
test "$(source_lab exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon \
    -c "SELECT count(*) FROM monitored_hosts WHERE site='restore-write'")" = 0
auth_snapshot source_lab > "$tmp/auth-source-after-copy"
cmp "$tmp/auth-original" "$tmp/auth-source-after-copy"
check_fleet source_lab > "$tmp/fleet-source-after-copy"
cmp "$tmp/fleet-original" "$tmp/fleet-source-after-copy"
check_schema source_lab
echo 'PASS fleet oracle and full stored identities after restart, restore, copy write and source restart'
test "$(check_samples source_lab)" = "$sample_digest"
python3 - "$restore_started" "$db_verified" "$tls_verified" "$api_verified" "$https_verified" "$sessions_verified" "$write_verified" "$backup_started" "$backup_finished" "$backup_bytes" "$key_fault_start" "$key_fault_end" "$schema_probe_start" "$schema_probe_end" "$restore_abort_start" "$restore_abort_end" <<'PYTIMING'
import json,sys
start,db,tls,api,https,sessions,write,backup_start,backup_end,backup_bytes,key_fault_start,key_fault_end,schema_probe_start,schema_probe_end,abort_start,abort_end=map(int,sys.argv[1:])
assert backup_start <= backup_end <= start and backup_bytes > 0
assert start <= abort_start <= abort_end <= schema_probe_start <= schema_probe_end <= db <= tls <= api <= https <= key_fault_start <= key_fault_end <= sessions <= write
print("restore_compose_seconds=" + str(round((api-start)/1e9,3)))
print(json.dumps(dict(profile="compose-fresh-volume-restore", db_verified_seconds=round((db-start)/1e9,3),
    tls_verified_seconds=round((tls-start)/1e9,3), http_read_verified_seconds=round((api-start)/1e9,3),
    https_security_verified_seconds=round((https-start)/1e9,3),
    restored_session_revocation_verified_seconds=round((sessions-start)/1e9,3),
    restored_write_verified_seconds=round((write-start)/1e9,3),
    queued_records_preserved=6, delivery_disabled=True, sequence_state_matches=True,
    schema_owner_acl_digest_matches=True, schema_extra_index_detected=True,
    schema_source_unchanged=True, schema_probe_seconds=round((schema_probe_end-schema_probe_start)/1e9,3),
    fleet_hosts=10000, fleet_services=100000, fleet_samples=300000,
    fleet_exact_oracle_and_identity_digest=True, fleet_https_boundary_values_verified=True,
    fleet_seed="sql-fixture", db_backup_seconds=round((backup_end-backup_start)/1e9,3),
    db_backup_bytes=backup_bytes,
    new_ids_above_backup_highwater=True, copy_new_samples=3, source_copy_write_absent=True,
    local_admin_password_restored=True, pre_revoked_session_rejected=True,
    copy_sessions_revoked=True, source_session_state_unchanged=True,
    totp_enabled_restored=True, archived_totp_factor_decrypted=True, totp_replay_rejected=True,
    recovery_code_replay_rejected=True, source_totp_state_unchanged=True,
    source_recovery_codes_remaining=6, copy_recovery_codes_remaining=3,
    wrong_totp_storage_key_rejected=True, wrong_key_recovery_once=True,
    archived_key_reapplied=True, wrong_key_other_auth_state_unchanged=True,
    key_fault_seconds=round((key_fault_end-key_fault_start)/1e9,3),
    restored_write_verified_seconds_excluding_key_fault=round((write-start-key_fault_end+key_fault_start)/1e9,3),
    post_data_restore_conflict_verified=True, failed_restore_catalog_rolled_back=True,
    failed_restore_database_discarded=True, restore_abort_probe_seconds=round((abort_end-abort_start)/1e9,3),
    restored_write_verified_seconds_excluding_key_and_abort_probe=round(
        (write-start-key_fault_end+key_fault_start-abort_end+abort_start)/1e9,3),
    pre_restore_samples=3, recovered_samples=3, sample_digest_matches=True, actual_image_matches=True,
    damaged_backup_rejected=True, no_resend=True, full_vm_restore=False,
    https_dashboard_verified=True, untrusted_ca_rejected=True,
    missing_invalid_agent_credentials_rejected=True, loopback_only_published_gateway=True)))
PYTIMING
echo "PASS lab restart, CA persistence, checked configuration and TLS volumes, fresh database volume, same candidate image and dashboard before re-ingest"
echo "PASS exact fixture sample digest, running image, checksum rejection and dashboard values without resend"
