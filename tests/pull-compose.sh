#!/bin/sh
set -eu
test "${GITHUB_ACTIONS:-}" = true
test "${RUNNER_ENVIRONMENT:-}" = github-hosted
umask 077
tmp=$(mktemp -d)
project="pullfixture-$(openssl rand -hex 8)"
export LAB_SERVER_PKI="$tmp/pki"
mkdir "$LAB_SERVER_PKI"
compose() {
    docker compose --env-file .env -p "$project" -f compose.omv-lab.yaml -f compose.pull-lab.yaml "$@"
}
cleanup() {
    if [ "${started:-}" = yes ]; then compose down -v; fi
    sudo rm -rf -- "$tmp"
}
trap cleanup EXIT
cargo +1.88.0 test --locked --test pull_compose -- --ignored --exact provision_pull_lab
LAB_CA_PIN=$(cat "$tmp/CA")
LAB_POLLER_PIN=$(cat "$tmp/POLLER")
LAB_RECEIVER_PIN=$(cat "$tmp/RECEIVER")
export LAB_CA_PIN LAB_POLLER_PIN LAB_RECEIVER_PIN
openssl x509 -inform DER -in "$LAB_SERVER_PKI/ca/ca.der" -out "$tmp/public.pem"
chmod 0444 "$tmp/public.pem"
sudo chown -R 10001:10001 "$LAB_SERVER_PKI"
started=yes
compose up -d --no-build --pull never --wait --wait-timeout 90 db server
network="${project}_pull_lab"
test "$(docker network inspect -f '{{.Internal}}' "$network")" = true
image=$(docker inspect -f '{{.Image}}' "$(compose ps -q server)")
probe() {
    docker run --rm --pull never --network "$network" --ip "$1" --read-only \
        --cap-drop ALL --security-opt no-new-privileges \
        --mount "type=bind,src=$tmp/public.pem,dst=/ca.pem,readonly" \
        --entrypoint curl "$image" --noproxy '*' --cacert /ca.pem -sS \
        --max-time 5 -o /dev/null -w '%{http_code}' -X POST \
        https://192.168.250.20:8001/lab/agent-receiver/register_existing_token
}
# A trusted TLS response still requires a one-time enrollment token.
test "$(probe 192.168.250.10)" = 401
if status=$(probe 192.168.250.30); then exit 1; else code=$?; fi
test "$status" = 000
case "$code" in 35|56) ;; *) exit 1 ;; esac
test "$(probe 192.168.250.10)" = 401
echo "PASS isolated cross-container TLS, missing token and denied source"
