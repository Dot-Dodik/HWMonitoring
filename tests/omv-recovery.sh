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
    docker compose -p "restore-$GITHUB_RUN_ID-$GITHUB_RUN_ATTEMPT" -f compose.omv-lab.yaml "$@"
}
cleanup() {
    rm -rf "$tmp"
    recovered down -v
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
    test "$count" = 3
}

cp .git/omv-lab-root.crt "$tmp/root.crt"
source_lab stop gateway server
check_samples source_lab
snapshot source_lab > "$tmp/original"
test -s "$tmp/original"
source_lab exec -T db pg_dump -Fc -U rustmon rustmon > "$tmp/backup"
sha256sum "$tmp/backup" > "$tmp/checksum"
source_lab down
source_lab up -d --no-build --wait --wait-timeout 180
check_samples source_lab
source_lab exec -T gateway cat /data/caddy/pki/authorities/local/root.crt > "$tmp/restarted.crt"
cmp "$tmp/root.crt" "$tmp/restarted.crt"
source_lab down

recovered up -d --wait --wait-timeout 180 db
sha256sum -c "$tmp/checksum"
recovered exec -T db pg_restore --single-transaction --exit-on-error -U rustmon -d rustmon < "$tmp/backup"
snapshot recovered > "$tmp/restored"
cmp "$tmp/original" "$tmp/restored"
recovered up -d --no-build --wait --wait-timeout 180 server
check_samples recovered
recovered exec -T server sh -eu <<'SH'
curl -fsS -H "Authorization: Bearer $ADMIN_TOKEN" \
    'http://127.0.0.1:8080/api/dashboard?q=demo-omv' | grep demo-omv >/dev/null
SH
echo "PASS lab restart, CA persistence, fresh volume restore and dashboard before re-ingest"
