#!/bin/sh
# Restore the released baseline's pre-upgrade dump using its own image.
# This job only runs on disposable GitHub-hosted runners.
set -eu
test "${GITHUB_ACTIONS:-}" = true
test "${RUNNER_ENVIRONMENT:-}" = github-hosted
grep -qx LAB_IP=127.0.0.1 .env
umask 077
tmp=$(mktemp -d)
baseline=a302e34587f8da7ad4bd2370b501d1949c783f9f213cb19c87480e545ab124d9
old_rev=$(git rev-parse --short=12 "$baseline")
new_rev=$(sed -n 's/^LAB_REV=//p' .env)
test "$new_rev" = "$(git rev-parse --short=12 HEAD)"
test "$old_rev" != "$new_rev"
old_image="hwmonitoring:omv-lab-$old_rev"
new_image="hwmonitoring:omv-lab-$new_rev"
project="rollback-src-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"
copy="rollback-copy-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT"

old() {
    LAB_REV="$old_rev" docker compose -p "$project" -f compose.omv-lab.yaml "$@"
}
candidate() {
    LAB_REV="$new_rev" docker compose -p "$project" -f compose.omv-lab.yaml "$@"
}
restored() {
    LAB_REV="$old_rev" docker compose -p "$copy" -f compose.omv-lab.yaml "$@"
}
cleanup() {
    old down -v || true
    restored down -v || true
    rm -rf "$tmp"
}
trap cleanup EXIT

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
# All queries and writes use fixed, synthetic host names within the lab.
check_host() {
    case "$2" in demo-rollback|demo-rollback-new|demo-restored-write) ;; *) return 1 ;; esac
    "$1" exec -T -e "LAB_HOST=$2" server sh -eu <<'SH' > "$tmp/dashboard.json"
curl -fsS -H "Authorization: Bearer $ADMIN_TOKEN" \
    "http://127.0.0.1:8080/api/dashboard?site=lab&q=$LAB_HOST"
SH
    python3 - "$tmp/dashboard.json" "$2" "$3" "$4" "$5" <<'PYDASH'
import json, sys
path, host, cpu, memory, disk = sys.argv[1:]
with open(path) as f:
    data = json.load(f)
assert data["matches"] == 3 and len(data["rows"]) == 3
assert all(r["site"] == "lab" and r["host"] == host for r in data["rows"])
assert {r["service"]: r["value"] for r in data["rows"]} == {
    "CPU": int(cpu), "Memory": int(memory), "Filesystem /": int(disk)
}
PYDASH
}
seed() {
    case "$2" in
        demo-rollback) cpu=96; memory=81; disk=21 ;;
        demo-rollback-new) cpu=23; memory=34; disk=45 ;;
        demo-restored-write) cpu=12; memory=25; disk=38 ;;
        *) return 1 ;;
    esac
    result=$("$1" exec -T -e "LAB_HOST=$2" -e "LAB_CPU=$cpu" -e "LAB_MEMORY=$memory" -e "LAB_DISK=$disk" server sh -eu <<'SH'
curl -fsS -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $AGENT_TOKEN" -H 'Content-Type: application/json' \
    -d "{\"site\":\"lab\",\"host\":\"$LAB_HOST\",\"cpu\":$LAB_CPU,\"memory\":$LAB_MEMORY,\"disk\":$LAB_DISK}" \
    http://127.0.0.1:8080/api/ingest
SH
    )
    test "$result" = 204
}
sample_count() {
    case "$2" in demo-rollback|demo-rollback-new|demo-restored-write) ;; *) return 1 ;; esac
    "$1" exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon \
        -c "SELECT count(*) FROM samples s JOIN checks c ON c.id=s.check_id WHERE c.site='lab' AND c.host='$2'"
}
# Canonical digest of the original host's complete raw sample rows.
original_digest() {
    "$1" exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon <<'SQL'
SET timezone = 'UTC';
SELECT encode(sha256(convert_to(string_agg(to_jsonb(s)::text, chr(10)
       ORDER BY to_jsonb(s)::text COLLATE "C"), 'UTF8')), 'hex')
FROM samples s JOIN checks c ON c.id=s.check_id
WHERE c.site='lab' AND c.host='demo-rollback';
SQL
}
# Use the pinned baseline schema for a deterministic data-volume fixture.
# The source API remains stopped while SQL seeds the fleet; this is not ingest.
seed_fleet() {
    old exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon <<'SQL'
BEGIN;
SELECT floor(extract(epoch FROM clock_timestamp())*1000)::bigint AS fixture_ms \gset
INSERT INTO monitored_hosts(site,host,last_seen)
SELECT 'rollback-fleet','fleet-'||lpad(i::text,5,'0'),to_timestamp(:fixture_ms/1000.0)
FROM generate_series(0,9999) i;
INSERT INTO checks(site,host,service,value,state,unit,seen,changed,ack)
SELECT h.site,h.host,'Service '||lpad(j::text,2,'0'),
       (right(h.host,5)::int%10)*5+j+2,'OK','%',
       to_timestamp(:fixture_ms/1000.0),to_timestamp(:fixture_ms/1000.0),
       CASE WHEN j=1 THEN 'rollback-fleet-fixture' ELSE '' END
FROM monitored_hosts h CROSS JOIN generate_series(1,10) j
WHERE h.site='rollback-fleet';
INSERT INTO samples(check_id,ts,value,unit,sample_ms,state)
SELECT c.id,to_timestamp((:fixture_ms-(2-k)*120000)/1000.0),
       c.value-2+k,'%',:fixture_ms-(2-k)*120000,'OK'
FROM checks c CROSS JOIN generate_series(0,2) k
WHERE c.site='rollback-fleet';
COMMIT;
SELECT :fixture_ms;
SQL
}
fleet_audit() {
    # Compare the complete inventory and all sample keys and values with an
    # independent oracle; the SHA also includes IDs and full raw sample rows.
    "$1" exec -T db psql -XqAt -v ON_ERROR_STOP=1 -v stamp="$fleet_stamp" -U rustmon -d rustmon <<'SQL'
SET timezone = 'UTC';
WITH expected AS (
 SELECT 'fleet-'||lpad(i::text,5,'0') host FROM generate_series(0,9999) i
), actual AS (
 SELECT host,status,mode FROM monitored_hosts WHERE site='rollback-fleet'
)
SELECT count(*) FROM expected e FULL JOIN actual a USING(host)
WHERE e.host IS NULL OR a.host IS NULL OR a.status IS DISTINCT FROM 'enabled'
   OR a.mode IS DISTINCT FROM 'push';
WITH expected AS (
 SELECT 'fleet-'||lpad(i::text,5,'0') host,'Service '||lpad(j::text,2,'0') service,
        (i%10)*5+j+2 value, CASE WHEN j=1 THEN 'rollback-fleet-fixture' ELSE '' END ack
 FROM generate_series(0,9999) i CROSS JOIN generate_series(1,10) j
), actual AS (
 SELECT host,service,value,state,ack,unit,decision FROM checks WHERE site='rollback-fleet'
)
SELECT count(*) FROM expected e FULL JOIN actual a USING(host,service)
WHERE e.host IS NULL OR a.host IS NULL OR a.value IS DISTINCT FROM e.value::float8
   OR a.state IS DISTINCT FROM 'OK' OR a.ack IS DISTINCT FROM e.ack
   OR a.unit IS DISTINCT FROM '%' OR a.decision IS DISTINCT FROM 'active';
WITH expected AS (
 SELECT 'fleet-'||lpad(i::text,5,'0') host,'Service '||lpad(j::text,2,'0') service,
        :stamp::bigint-(2-k)*120000 sample_ms,(i%10)*5+j+k value
 FROM generate_series(0,9999) i CROSS JOIN generate_series(1,10) j CROSS JOIN generate_series(0,2) k
), actual AS (
 SELECT c.host,c.service,s.sample_ms,s.value,s.ts,s.unit,s.state
 FROM samples s JOIN checks c ON c.id=s.check_id WHERE c.site='rollback-fleet'
)
SELECT count(*) FROM expected e FULL JOIN actual a USING(host,service,sample_ms)
WHERE e.host IS NULL OR a.host IS NULL OR a.value IS DISTINCT FROM e.value::float8
   OR a.ts IS DISTINCT FROM to_timestamp(e.sample_ms/1000.0)
   OR a.unit IS DISTINCT FROM '%' OR a.state IS DISTINCT FROM 'OK';
SELECT count(*),count(DISTINCT (s.check_id,s.sample_ms)),
  encode(sha256(convert_to(string_agg(to_jsonb(s)::text,chr(10)
  ORDER BY s.check_id,s.sample_ms),'UTF8')),'hex')
FROM samples s JOIN checks c ON c.id=s.check_id WHERE c.site='rollback-fleet';
SQL
}
check_fleet() {
    fleet_audit "$1" > "$tmp/fleet-current"
    cmp "$tmp/fleet-original" "$tmp/fleet-current"
}
monotonic_ns() { python3 -c 'import time; print(time.monotonic_ns())'; }

# Build a distinct, explicitly pinned release from repository history.
mkdir "$tmp/old"
git archive "$baseline" | tar -xf - -C "$tmp/old"
docker build -t "$old_image" "$tmp/old"
old_id=$(docker image inspect "$old_image" --format '{{.Id}}')
new_id=$(docker image inspect "$new_image" --format '{{.Id}}')
test "$old_id" != "$new_id"
echo "Rollback baseline=$baseline candidate=$(git rev-parse HEAD)"
old up -d --no-build --wait --wait-timeout 180 db server
test "$(docker inspect "$(old ps -q server)" --format '{{.Image}}')" = "$old_id"
seed old demo-rollback
check_host old demo-rollback 96 81 21
test "$(sample_count old demo-rollback)" = 3
old stop server
fleet_stamp=$(seed_fleet)
case "$fleet_stamp" in ''|*[!0-9]*) exit 1 ;; esac
fleet_audit old > "$tmp/fleet-original"
python3 - "$tmp/fleet-original" <<'PYFLEET'
import re,sys
from pathlib import Path
lines=Path(sys.argv[1]).read_text().splitlines()
assert lines[:3]==["0","0","0"] and len(lines)==4
assert re.fullmatch(r"300000\|300000\|[a-f0-9]{64}",lines[3])
PYFLEET
original=$(original_digest old)
test "${#original}" -eq 64
snapshot old > "$tmp/pre-upgrade"
old exec -T db pg_dump -Fc -U rustmon rustmon > "$tmp/pre-upgrade.dump"
(cd "$tmp" && sha256sum pre-upgrade.dump > checksum)

# Upgrade in place in the isolated source stack; never downgrade its schema.
candidate up -d --no-build --wait --wait-timeout 180 db server
test "$(docker inspect "$(candidate ps -q server)" --format '{{.Image}}')" = "$new_id"
check_host candidate demo-rollback 96 81 21
test "$(sample_count candidate demo-rollback)" = 3
test "$(original_digest candidate)" = "$original"
check_fleet candidate
seed candidate demo-rollback-new
check_host candidate demo-rollback-new 23 34 45
test "$(sample_count candidate demo-rollback-new)" = 3
candidate stop server
snapshot candidate > "$tmp/upgraded"
test "$(wc -l < "$tmp/upgraded")" -gt "$(wc -l < "$tmp/pre-upgrade")"

# Restore the pre-upgrade DB into a separate volume; preserve the migrated source.
started=$(monotonic_ns)
(cd "$tmp" && sha256sum -c checksum)
restored up -d --wait --wait-timeout 180 db
restored exec -T db pg_restore --single-transaction --exit-on-error -U rustmon -d rustmon < "$tmp/pre-upgrade.dump"
snapshot restored > "$tmp/copy"
cmp "$tmp/pre-upgrade" "$tmp/copy"
check_fleet restored
test "$(original_digest restored)" = "$original"
db_verified=$(monotonic_ns)
restored up -d --no-build --wait --wait-timeout 180 server
test "$(docker inspect "$(restored ps -q server)" --format '{{.Image}}')" = "$old_id"
check_host restored demo-rollback 96 81 21
test "$(sample_count restored demo-rollback)" = 3
test "$(sample_count restored demo-rollback-new)" = 0
test "$(original_digest restored)" = "$original"
check_fleet restored
read_verified=$(monotonic_ns)
# A restored baseline must also accept new writes, without resending or
# changing the original report. The migration-only report remains excluded.
seed restored demo-restored-write
check_host restored demo-restored-write 12 25 38
test "$(sample_count restored demo-restored-write)" = 3
check_host restored demo-rollback 96 81 21
test "$(sample_count restored demo-rollback)" = 3
test "$(original_digest restored)" = "$original"
test "$(sample_count restored demo-rollback-new)" = 0
check_fleet restored
write_verified=$(monotonic_ns)
test "$(sample_count candidate demo-rollback-new)" = 3
test "$(sample_count candidate demo-restored-write)" = 0
check_fleet candidate
snapshot candidate > "$tmp/source-after"
cmp "$tmp/upgraded" "$tmp/source-after"
python3 - "$started" "$db_verified" "$read_verified" "$write_verified" <<'PYTIMING'
import json, sys
start, db, read, write = map(int, sys.argv[1:])
assert start <= db <= read <= write
print("rollback_restore_seconds=" + str(round((read-start)/1e9, 3)))
print(json.dumps(dict(profile="compose-baseline-rollback",
    db_verified_seconds=round((db-start)/1e9, 3),
    http_read_verified_seconds=round((read-start)/1e9, 3),
    http_write_verified_seconds=round((write-start)/1e9, 3),
    pre_upgrade_samples=3, preserved_baseline_samples=3,
    post_backup_samples_excluded_from_copy=3, new_copy_samples=3,
    original_digest_matches=True, migrated_source_preserved=True,
    fleet_hosts=10000, fleet_services=100000, fleet_samples=300000,
    fleet_seed="baseline-sql-fixture", fleet_oracle_and_digest_matches=True,
    no_resend=True, full_vm_restore=False)))
PYTIMING
echo "PASS pinned baseline accepts new writes after rollback, original samples and upgraded source unchanged"
echo "PASS distinct pinned baseline image, candidate migration, pre-upgrade DB restore, dashboard and migrated source preserved"
