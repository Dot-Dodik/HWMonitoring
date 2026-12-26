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
check_host() {
    "$1" exec -T server sh -eu <<'SH'
curl -fsS -H "Authorization: Bearer $ADMIN_TOKEN" \
    'http://127.0.0.1:8080/api/dashboard?q=demo-rollback' | grep demo-rollback >/dev/null
SH
}
seed() {
    "$1" exec -T -e "LAB_HOST=$2" server sh -eu <<'SH'
curl -fsS -H "Authorization: Bearer $AGENT_TOKEN" -H 'Content-Type: application/json' \
    -d "{\"site\":\"lab\",\"host\":\"$LAB_HOST\",\"cpu\":96,\"memory\":81,\"disk\":21}" \
    http://127.0.0.1:8080/api/ingest
SH
}
sample_count() {
    case "$2" in demo-rollback|demo-rollback-new) ;; *) return 1 ;; esac
    "$1" exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U rustmon -d rustmon \
        -c "SELECT count(*) FROM samples s JOIN checks c ON c.id=s.check_id WHERE c.site='lab' AND c.host='$2'"
}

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
check_host old
test "$(sample_count old demo-rollback)" = 3
old stop server
snapshot old > "$tmp/pre-upgrade"
old exec -T db pg_dump -Fc -U rustmon rustmon > "$tmp/pre-upgrade.dump"
(cd "$tmp" && sha256sum pre-upgrade.dump > checksum)

# Upgrade in place in the isolated source stack; never downgrade its schema.
candidate up -d --no-build --wait --wait-timeout 180 db server
test "$(docker inspect "$(candidate ps -q server)" --format '{{.Image}}')" = "$new_id"
check_host candidate
test "$(sample_count candidate demo-rollback)" = 3
seed candidate demo-rollback-new
test "$(sample_count candidate demo-rollback-new)" = 3
candidate stop server
snapshot candidate > "$tmp/upgraded"
test "$(wc -l < "$tmp/upgraded")" -gt "$(wc -l < "$tmp/pre-upgrade")"

# Restore the pre-upgrade DB into a separate volume; preserve the migrated source.
started=$(date +%s)
(cd "$tmp" && sha256sum -c checksum)
restored up -d --wait --wait-timeout 180 db
restored exec -T db pg_restore --single-transaction --exit-on-error -U rustmon -d rustmon < "$tmp/pre-upgrade.dump"
snapshot restored > "$tmp/copy"
cmp "$tmp/pre-upgrade" "$tmp/copy"
restored up -d --no-build --wait --wait-timeout 180 server
test "$(docker inspect "$(restored ps -q server)" --format '{{.Image}}')" = "$old_id"
check_host restored
test "$(sample_count restored demo-rollback)" = 3
test "$(sample_count restored demo-rollback-new)" = 0
snapshot candidate > "$tmp/source-after"
cmp "$tmp/upgraded" "$tmp/source-after"
echo "rollback_restore_seconds=$(($(date +%s) - started))"
echo "PASS distinct pinned baseline image, candidate migration, pre-upgrade DB restore, dashboard and migrated source preserved"
