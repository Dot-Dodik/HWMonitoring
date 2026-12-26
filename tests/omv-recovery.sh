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
cleanup() {
    if test -f "$tmp/lab.env" && test -f "$tmp/compose.omv-lab.yaml"; then
        recovered down -v || true
    fi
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
    test "$count" = 3
}

cp .git/omv-lab-root.crt "$tmp/root.crt"
cp .env "$tmp/lab.env"
chmod 600 "$tmp/lab.env"
cp compose.omv-lab.yaml "$tmp/compose.omv-lab.yaml"
source_image=$(source_lab images -q server)
test -n "$source_image"
source_lab stop gateway server
check_samples source_lab
snapshot source_lab > "$tmp/original"
test -s "$tmp/original"
source_lab exec -T db pg_dump -Fc -U rustmon rustmon > "$tmp/backup"
source_lab run --rm --no-deps -T --entrypoint tar gateway -C /data -cf - . > "$tmp/tlsdata.tar"
source_lab run --rm --no-deps -T --entrypoint tar gateway -C /config -cf - . > "$tmp/tlsconfig.tar"
(cd "$tmp" && sha256sum backup lab.env compose.omv-lab.yaml root.crt tlsdata.tar tlsconfig.tar > checksum)
source_lab down
source_lab up -d --no-build --wait --wait-timeout 180
check_samples source_lab
source_lab exec -T gateway cat /data/caddy/pki/authorities/local/root.crt > "$tmp/restarted.crt"
cmp "$tmp/root.crt" "$tmp/restarted.crt"
source_lab down

restore_started=$(date +%s)
(cd "$tmp" && sha256sum -c checksum)
# Only the archived configuration supplies Compose interpolation for the copy.
unset LAB_IP LAB_REV DB_PASSWORD ADMIN_TOKEN AGENT_TOKEN TOTP_STORAGE_KEY
recovered config --quiet
recovered up -d --wait --wait-timeout 180 db
recovered exec -T db pg_restore --single-transaction --exit-on-error -U rustmon -d rustmon < "$tmp/backup"
snapshot recovered > "$tmp/restored"
cmp "$tmp/original" "$tmp/restored"
recovered run --rm --no-deps -T --entrypoint tar gateway -C /data -xf - < "$tmp/tlsdata.tar"
recovered run --rm --no-deps -T --entrypoint tar gateway -C /config -xf - < "$tmp/tlsconfig.tar"
recovered up -d --no-build --wait --wait-timeout 180 server gateway
restored_image=$(recovered images -q server)
test "$source_image" = "$restored_image"
recovered exec -T gateway cat /data/caddy/pki/authorities/local/root.crt > "$tmp/recovered.crt"
cmp "$tmp/root.crt" "$tmp/recovered.crt"
curl -fsS --retry 15 --retry-all-errors --retry-delay 1 --max-time 10 \
    --noproxy '*' --cacert "$tmp/root.crt" https://127.0.0.1:18444/healthz >/dev/null
check_samples recovered
recovered exec -T server sh -eu <<'SH'
curl -fsS -H "Authorization: Bearer $ADMIN_TOKEN" \
    'http://127.0.0.1:8080/api/dashboard?q=demo-omv' | grep demo-omv >/dev/null
SH
echo "restore_compose_seconds=$(($(date +%s) - restore_started))"
echo "PASS lab restart, CA persistence, checked configuration and TLS volumes, fresh database volume, same candidate image and dashboard before re-ingest"
