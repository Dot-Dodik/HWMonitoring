#!/bin/sh
# Real Docker collision probes, restricted to a disposable GitHub runner.
set -eu
test "${GITHUB_ACTIONS:-}" = true
test "${RUNNER_ENVIRONMENT:-}" = github-hosted
test ! -e .env
python3 scripts/omv-lab-owner.py new 127.0.0.1
volume=hwmon-v20-lab_pgdata
network=hwmon-v20-lab_backend
volume_created=0
network_id=
env_copy=
cleanup() {
    if test "$volume_created" = 1; then docker volume rm "$volume" >/dev/null; fi
    if test -n "$network_id"; then docker network rm "$network_id" >/dev/null; fi
    if test -n "$env_copy"; then rm -f "$env_copy"; fi
}
trap cleanup EXIT

# An unlabeled matching name must not be adopted even if it is detached.
docker volume create "$volume" >/dev/null
volume_created=1
if sh scripts/omv-lab.sh init 127.0.0.1; then
    echo 'FAIL unrelated volume accepted at init' >&2
    exit 1
fi
test ! -e .env
docker volume inspect "$volume" --format '{{.Name}}' | grep -qx "$volume"
docker volume rm "$volume" >/dev/null
volume_created=0

network_id=$(docker network create --internal "$network")
if sh scripts/omv-lab.sh init 127.0.0.1; then
    echo 'FAIL unrelated network accepted at init' >&2
    exit 1
fi
test ! -e .env
docker network inspect "$network_id" --format '{{.Name}}' | grep -qx "$network"
docker network rm "$network_id" >/dev/null
network_id=

sh scripts/omv-lab.sh init 127.0.0.1
# A duplicate binding must be rejected before Compose or any HTTP request.
# Retain a mode-0600 copy; neither file is printed or uploaded.
env_copy=$(mktemp)
cp .env "$env_copy"
printf 'LAB_IP=127.0.0.2\n' >> .env
if sh scripts/omv-lab.sh check; then
    rm -f "$env_copy"
    echo 'FAIL conflicting lab binding accepted' >&2
    exit 1
fi
cat "$env_copy" > .env
rm -f "$env_copy"
python3 scripts/omv-lab-owner.py existing "$(git rev-parse --short=12 HEAD)"
echo 'PASS conflicting lab binding rejected before any HTTP request'
# Simulate another checkout claiming the reserved volume after init.
docker volume create --label com.docker.compose.project=hwmon-v20-lab \
    --label org.hwmonitoring.lab.owner=foreign-fixture "$volume" >/dev/null
volume_created=1
for action in start check stop; do
    if sh scripts/omv-lab.sh "$action"; then
        echo "FAIL foreign lab volume accepted by $action" >&2
        exit 1
    fi
    docker volume inspect "$volume" --format '{{index .Labels "org.hwmonitoring.lab.owner"}}' |
        grep -qx foreign-fixture
done
docker volume rm "$volume" >/dev/null
volume_created=0

# A valid detached volume for this lab is not mistaken for a conflict.
owner=$(sed -n 's/^LAB_OWNER=//p' .env)
test "${#owner}" = 32
docker volume create --label com.docker.compose.project=hwmon-v20-lab \
    --label "org.hwmonitoring.lab.owner=$owner" "$volume" >/dev/null
volume_created=1
python3 scripts/omv-lab-owner.py existing "$(git rev-parse --short=12 HEAD)"
docker volume rm "$volume" >/dev/null
volume_created=0
echo 'PASS OMV lab rejects foreign detached volume and network; start/check/stop fail closed; owned detached volume accepted'
