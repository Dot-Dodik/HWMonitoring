#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
umask 077
project=hwmon-v20-lab
compose() {
    docker compose --env-file .env -p "$project" -f compose.omv-lab.yaml "$@"
}
unset LAB_IP LAB_REV LAB_OWNER ADMIN_TOKEN AGENT_TOKEN DB_PASSWORD TOTP_STORAGE_KEY COMPOSE_COMPATIBILITY
if [ "${1:-}" != init ]; then
    python3 scripts/omv-lab-owner.py existing "$(git rev-parse --short=12 HEAD)"
fi
case "${1:-}" in
    init)
        test ! -e .env || { echo "Gunakan checkout baru tanpa .env"; exit 1; }
        python3 scripts/omv-lab-owner.py new "${2:?IP lab diperlukan}"
        python3 - "${2:?IP lab diperlukan}" <<'PY'
import ipaddress, secrets, subprocess, sys
ip = ipaddress.IPv4Address(sys.argv[1])
if not any(ip in ipaddress.ip_network(net) for net in
           ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
    sys.exit("Gunakan IPv4 privat atau loopback")
rev = subprocess.check_output(["git", "rev-parse", "--short=12", "HEAD"], text=True).strip()
with open(".env", "x") as env:
    print(f"LAB_IP={ip}\nLAB_REV={rev}\nLAB_OWNER={secrets.token_hex(16)}", file=env)
    for key in ("ADMIN_TOKEN", "AGENT_TOKEN", "DB_PASSWORD"):
        print(f"{key}={secrets.token_hex(32)}", file=env)
    print(f"TOTP_STORAGE_KEY={secrets.token_urlsafe(32)}", file=env)
PY
        compose config --quiet
        ;;
    start)
        compose build server
        python3 scripts/omv-lab-owner.py existing "$(git rev-parse --short=12 HEAD)"
        compose up -d --no-build --wait --wait-timeout 180
        python3 scripts/omv-lab-owner.py existing "$(git rev-parse --short=12 HEAD)"
        ;;
    check)
        ip=$(sed -n 's/^LAB_IP=//p' .env)
        tmp=$(mktemp -d)
        trap 'rm -rf "$tmp"' EXIT
        for attempt in $(seq 1 30); do
            if compose exec -T gateway cat /data/caddy/pki/authorities/local/root.crt > "$tmp/root.crt" 2>/dev/null &&
               curl --noproxy '*' -fsS --max-time 4 --cacert "$tmp/root.crt" "https://$ip:18444/healthz" >/dev/null; then
                cp "$tmp/root.crt" .git/omv-lab-root.crt
                echo "HTTPS OK https://$ip:18444"
                break
            fi
            test "$attempt" -lt 30 || exit 1
            sleep 1
        done
        compose exec -T server sh -eu <<'SH'
curl -fsS -H "Authorization: Bearer $AGENT_TOKEN" -H 'Content-Type: application/json' \
    -d '{"site":"lab","host":"demo-omv","cpu":96,"memory":81,"disk":21}' \
    http://127.0.0.1:8080/api/ingest
curl -fsS -H "Authorization: Bearer $ADMIN_TOKEN" \
    'http://127.0.0.1:8080/api/dashboard?q=demo-omv' | grep 'demo-omv' >/dev/null
SH
        echo "PASS demo-omv"
        ;;
    stop) compose down ;;
    *) echo "init IP | start | check | stop"; exit 2 ;;
esac
