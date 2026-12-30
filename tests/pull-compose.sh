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
    docker compose --env-file .env -p "$project" -f compose.omv-lab.yaml -f "$tmp/pull.yaml" "$@"
}
cleanup() {
    if [ -n "${agent:-}" ]; then docker rm -f "$agent" >/dev/null || true; fi
    if [ "${started:-}" = yes ]; then compose down -v; fi
    sudo rm -rf -- "$tmp"
}
trap cleanup EXIT
python3 scripts/render-pull-lab.py 192.168.250.0/24 192.168.250.20 192.168.250.10/32 \
    --port 6557 > "$tmp/pull.yaml"
cargo +1.88.0 test --locked --test pull_compose -- --ignored --exact provision_pull_lab
LAB_CA_PIN=$(cat "$tmp/CA")
LAB_POLLER_PIN=$(cat "$tmp/POLLER")
LAB_RECEIVER_PIN=$(cat "$tmp/RECEIVER")
export LAB_CA_PIN LAB_POLLER_PIN LAB_RECEIVER_PIN
openssl x509 -inform DER -in "$LAB_SERVER_PKI/ca/ca.der" -out "$tmp/public.pem"
chmod 0444 "$tmp/public.pem"
sudo chown -R 10001:10001 "$LAB_SERVER_PKI"
curl --proto '=https' --proto-redir '=https' -fsSL --max-time 90 --max-filesize 4194304 \
    https://github.com/Dot-Dodik/public-rilis/releases/download/auto-latest/cmkagent-linux-x86_64 -o "$tmp/cmkagent"
echo "0c9373547c6d6510abb2584ec1934e566f766a6d74aee3fc2edf9ef7e889441f  $tmp/cmkagent" | sha256sum -c -
chmod 0555 "$tmp/cmkagent"
compose config --format json > "$tmp/model.json"
python3 scripts/check-pull-lab.py lab 192.168.250.10 6557 < "$tmp/model.json"
rm "$tmp/model.json"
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
if status=$(probe 192.168.250.11); then exit 1; else code=$?; fi
test "$status" = 000
case "$code" in 35|56) ;; *) exit 1 ;; esac
test "$(probe 192.168.250.10)" = 401
echo "PASS isolated cross-container TLS, missing token and denied source"

agent=$(docker run -d --pull never --network "$network" --ip 192.168.250.10 \
    --read-only --cap-drop ALL --security-opt no-new-privileges --user 10001:10001 \
    --tmpfs /tmp:rw,nosuid,nodev,size=64m,mode=1777 -e HOME=/tmp -w /tmp \
    --mount "type=bind,src=$tmp/cmkagent,dst=/cmkagent,readonly" \
    --entrypoint sleep "$image" 480)
docker exec -i "$agent" sh -ec 'umask 077; mkdir /tmp/data; cat > /tmp/agent.toml' <<'CFG'
[agent]
hostname = "lab-node"
port = 6557
[network]
allowed_servers = "192.168.250.20"
allow_all_private = false
[ping]
enabled = false
[push]
enabled = false
[update]
enabled = false
allow_restart = false
[tls]
mode = "required"
auto_import_legacy = false
auto_renew = false
[paths]
data_dir = "/tmp/data"
[sections]
agent_status = true
transport_status = true
uptime = false
cpu_load = false
cpu_util = false
memory = false
win_license = false
hw_sw_inventory = false
cpu_info = false
fan_health = false
battery_health = false
ram_usage = false
ram_health = false
storage_usage = false
storage_health = false
network_info = false
os_office_info = false
remote_support = false
CFG
before=$(compose ps -q server)
db=$(compose ps -q db)
timeout 180 python3 tests/pull-compose-native.py "$before" "$agent" "$tmp/accepted.json"
# Keep the enrolled agent, database and read-only PKI, replace only the server.
compose up -d --no-build --pull never --no-deps --force-recreate --wait --wait-timeout 60 server
after=$(compose ps -q server)
test -n "$after" && test "$before" != "$after" || exit 1
test "$db" = "$(compose ps -q db)"
test "$image" = "$(docker inspect -f '{{.Image}}' "$after")"
timeout 190 python3 tests/pull-compose-native.py "$after" --verify-recovery "$tmp/accepted.json"
