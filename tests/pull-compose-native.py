"""CI only. Enroll a pinned native agent on the isolated Compose bridge."""
from datetime import datetime
from urllib.parse import urlencode
import json
import os
import re
import subprocess as sp
import sys
import time

server, agent, checkpoint, *extra = sys.argv[1:]
assert os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"


def api(path, body=None, *, expect_status=None):
    cmd = ["docker", "exec", "-i", server, "sh", "-ec",
           'exec curl --noproxy "*" -fsS --max-time 8 -H "Authorization: Bearer $ADMIN_TOKEN" '
           '-H "Content-Type: application/json" "$@"', "api"]
    if body is not None:
        cmd.extend(["--data-binary", "@-"])
    if expect_status is not None:
        cmd.extend(["-o", "/dev/null", "-w", "%{http_code}"])
    cmd.append("http://127.0.0.1:8080/api/hosts" + path)
    result = sp.run(cmd, input=json.dumps(body).encode() if body is not None else b"",
                    stdout=sp.PIPE, check=expect_status is None, timeout=12)
    if expect_status is not None:
        assert result.returncode == 22 and result.stdout == str(expect_status).encode(), "expected policy denial"
        return None
    return json.loads(result.stdout) if result.stdout else None


def search_ids(query, status="enabled"):
    params = urlencode(dict(q=query, status=status, page=0))
    return {row["id"] for row in api("?" + params)}


def verify_transport(path, host, *, push=False):
    # One-shot API fixtures from server loopback only. The native agent never pushes.
    expected_mode = "push" if push else "pull"
    assert host["mode"] == expected_mode and host["status"] == "enabled"
    base = dict(site="lab", host="lab-node")
    report = dict(base, cpu=31, memory=42, disk=53)
    for route, body, denied in (
        ("ingest", report, 409),
        ("replay", report, 409),
        ("inventory", dict(base, model="synthetic-push-only"), 404),
    ):
        cmd = ["docker", "exec", "-i", server, "sh", "-ec",
               'exec curl --noproxy "*" -sS --max-time 8 -o /dev/null -w "%{http_code}" '
               '-H "Authorization: Bearer $AGENT_TOKEN" -H "Content-Type: application/json" '
               '--data-binary @- "$@"', "transport"]
        if route == "replay":
            cmd.extend(["-H", f"x-hw-sample-ms: {time.time_ns() // 1_000_000 - 60000}"])
        cmd.append("http://127.0.0.1:8080/api/" + route)
        result = sp.run(cmd, input=json.dumps(body).encode(), stdout=sp.PIPE,
                        check=True, timeout=12)
        assert result.stdout == str(204 if push else denied).encode(), (route, result.stdout)

    snapshot = api(path)
    for key in ("mode", "revision", "dynamic_pull_endpoint"):
        assert snapshot["host"][key] == host[key], f"unexpected change to {key}"
    if push:
        assert snapshot["inventory"]["data"]["model"] == "synthetic-push-only"
        assert any(s["name"] == "CPU" and s["value"] == 31 for s in snapshot["services"])
    else:
        assert snapshot["inventory"] is None
    print("PASS synthetic ingest, replay and inventory policy for", expected_mode)


def active_services(inventory):
    return {str(s["id"]): s["seen"] for s in inventory["services"]
            if s["decision"] == "active"}


def settings(host, **changes):
    result = {key: host[key] for key in
              ("id", "revision", "site", "host", "alias", "mode", "status")}
    result.update(changes)
    return result


def identity(registration):
    assert registration["status"] == "registered"
    assert registration["uuid"] and re.fullmatch("[0-9a-f]{64}", registration["leaf_pin"])
    return {key: registration[key] for key in ("uuid", "leaf_pin")}


def wait_fresh(path, active, status_id, baseline):
    deadline = time.monotonic() + 170
    while True:
        current = active_services(api(path))
        assert current.keys() == active.keys(), "service decision changed"
        seen = current[status_id]
        if seen and datetime.fromisoformat(seen) > datetime.fromisoformat(baseline):
            return current
        assert time.monotonic() < deadline, "no fresh scheduled Agent_Status"
        time.sleep(3)


def register_agent(agent, enrollment, token):
    assert token and not any(c.isspace() for c in token)
    pin = bytes.fromhex(os.environ["LAB_RECEIVER_PIN"]).hex(":").upper()
    cmd = ["docker", "exec", "-i", agent, "sh", "-ec",
           "read -r CMKAGENT_TLS_OTT; export CMKAGENT_TLS_OTT; "
           "exec /cmkagent register --server 192.168.250.20:8001 --site lab "
           "--hostname lab-node --config /tmp/agent.toml"]
    with sp.Popen(cmd, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL) as proc:
        try:
            proc.stdin.write((token + "\n").encode())
            proc.stdin.flush()
            output = bytearray()
            while b"Percayai sertifikat server ini untuk registrasi TLS?" not in output:
                chunk = proc.stdout.read1(1024)
                assert chunk and len(output) < 16384, "missing agent confirmation"
                output.extend(chunk)
            assert ("SHA-256    : " + pin).encode() in output, "receiver pin mismatch"
            proc.communicate(b"y\n", timeout=30)
            assert proc.returncode == 0, "agent registration failed"
        finally:
            if proc.poll() is None:
                proc.kill()
    assert api(enrollment)["status"] == "registered"
    sp.run(["docker", "exec", "-d", agent, "/cmkagent", "run", "--config", "/tmp/agent.toml"],
           check=True)


if agent == "--verify-recovery":
    assert not extra
    with open(checkpoint, encoding="utf-8") as stream:
        saved = json.load(stream)
    path = "/" + str(int(saved["id"]))
    enrollment = path + "/agent-enrollment"
    assert identity(api(enrollment)) == saved["identity"]
    inventory = api(path)
    host = inventory["host"]
    assert host["revision"] == saved["revision"] and host["mode"] == "pull"
    assert host["dynamic_pull_endpoint"] == saved["endpoint"]
    assert search_ids(saved["endpoint"]) == {host["id"]}
    assert active_services(inventory).keys() == saved["active"].keys()
    verify_transport(path, host)
    # Establish a new baseline after startup. Only the scheduler may trigger a poll.
    baseline = active_services(inventory)[saved["status_id"]]
    wait_fresh(path, saved["active"], saved["status_id"], baseline)
    print("PASS server replacement retained enrollment, accepted services and scheduled Pull at edited address")

    paused = api("", settings(host, status="paused"))
    assert api(enrollment)["status"] == "disabled"
    resumed = api("", settings(paused, status="enabled"))
    assert resumed["dynamic_pull_endpoint"] == saved["endpoint"]
    stale = api(enrollment)
    assert stale["status"] == "stale" and stale["stale_revision"] == host["revision"]
    api(path + "/poll", {}, expect_status=409)
    revoke = enrollment + "/revoke"
    request = dict(revision=resumed["revision"], leaf_pin=saved["identity"]["leaf_pin"])
    api(revoke, request, expect_status=409)
    api(revoke, dict(request, stale_revision=paused["revision"]), expect_status=409)
    request["stale_revision"] = host["revision"]
    api(revoke, dict(request, revision=paused["revision"]), expect_status=409)
    api(revoke, dict(request, leaf_pin="ab" * 32), expect_status=409)
    assert api(enrollment)["status"] == "stale"
    api(revoke, request)
    api(revoke, request, expect_status=409)
    print("PASS resumed Pull requires explicit revocation bound to both revisions and leaf pin")

    # An edit must never carry a revoked registration to a new usable revision.
    revoked = api("", settings(resumed, alias="Revoked LAN"))
    state = api(enrollment)
    assert state["status"] == "revoked" and state["uuid"] == saved["identity"]["uuid"]
    assert state["leaf_pin"] == saved["identity"]["leaf_pin"]
    api(path + "/poll", {}, expect_status=409)
    assert active_services(api(path)).keys() == saved["active"].keys()
    verify_transport(path, revoked)
    print("PASS revoked identity stayed revoked across edit")
    sys.exit(0)


if agent == "--replace-agent":
    replacement, = extra
    assert re.fullmatch("[0-9a-f]{64}", replacement)
    with open(checkpoint, encoding="utf-8") as stream:
        saved = json.load(stream)
    path = "/" + str(int(saved["id"]))
    enrollment = path + "/agent-enrollment"
    revoked = api(path)["host"]
    assert revoked["dynamic_pull_endpoint"] == saved["endpoint"] == "192.168.250.11:6557"
    prior = api(enrollment)
    assert prior["status"] == "revoked" and prior["uuid"] == saved["identity"]["uuid"]
    assert prior["receiver_pin"] == os.environ["LAB_RECEIVER_PIN"]
    recover = enrollment + "/recover"
    request = dict(revision=revoked["revision"], ttl_seconds=120,
                   leaf_pin=saved["identity"]["leaf_pin"])
    api(recover, dict(request, revision=saved["revision"]), expect_status=409)
    api(recover, dict(request, leaf_pin="ab" * 32), expect_status=409)
    assert api(enrollment)["status"] == "revoked"
    token = api(recover, request)["token"]
    api(recover, request, expect_status=409)
    assert api(enrollment)["status"] == "pending"
    api(path + "/poll", {}, expect_status=409)
    register_agent(replacement, enrollment, token)
    current = identity(api(enrollment))
    assert current["uuid"] != saved["identity"]["uuid"]
    assert current["leaf_pin"] != saved["identity"]["leaf_pin"]
    revoke = enrollment + "/revoke"
    api(revoke, dict(revision=revoked["revision"], leaf_pin=request["leaf_pin"]), expect_status=409)
    assert identity(api(enrollment)) == current
    baseline = active_services(api(path))[saved["status_id"]]
    wait_fresh(path, saved["active"], saved["status_id"], baseline)
    verify_transport(path, revoked)
    print("PASS replacement agent with new UUID and leaf resumed scheduled Pull with accepted services")

    api(revoke, dict(revision=revoked["revision"], leaf_pin=current["leaf_pin"]))
    assert api(enrollment)["status"] == "revoked"
    api(path + "/poll", {}, expect_status=409)
    # Only an explicit Push selection clears the stored endpoint.
    pushed = api("", settings(revoked, mode="push"))
    assert pushed["mode"] == "push" and pushed["dynamic_pull_endpoint"] is None
    assert pushed["pull_endpoint"] is None and api(enrollment)["status"] == "disabled"
    assert not search_ids(saved["endpoint"])
    assert search_ids("lab-node") == {pushed["id"]}
    verify_transport(path, pushed, push=True)
    print("PASS explicit Push cleared endpoint after replacement revocation")
    sys.exit(0)


network, = extra
assert re.fullmatch(r"pullfixture-[0-9a-f]{16}_pull_lab", network)
# Both endpoints are inside the bridge, but neither matches the generated policy.
for endpoint in ("192.168.250.12:6557", "192.168.250.10:6556"):
    api("", dict(site="lab", host="lab-node", alias="Synthetic LAN", mode="pull",
                 status="enabled", pull_endpoint=endpoint), expect_status=422)
print("PASS denied neighboring IP and default port before enrollment")

host = api("", dict(site="lab", host="lab-node", alias="Synthetic LAN", mode="pull",
                    status="enabled", pull_endpoint="192.168.250.10:6557"))
assert host["dynamic_pull_endpoint"] == "192.168.250.10:6557"
path = "/" + str(host["id"])
enrollment = path + "/agent-enrollment"
verify_transport(path, host)
target = api(enrollment)
assert target["receiver"] == "192.168.250.20:8001"
assert target["receiver_pin"] == os.environ["LAB_RECEIVER_PIN"]
token = api(enrollment, dict(revision=host["revision"], ttl_seconds=120))["token"]
register_agent(agent, enrollment, token)
# No manual poll until the server scheduler has discovered the native service.
deadline = time.monotonic() + 100
while True:
    inventory = api(path)
    if any(s["name"] == "Agent_Status" and s["decision"] == "new"
           for s in inventory["services"]):
        break
    assert time.monotonic() < deadline, "scheduled mTLS discovery timed out"
    time.sleep(2)
api(path + "/poll", {})
inventory = api(path)
pending = [s for s in inventory["services"] if s["decision"] == "new" and s["misses"] == 0]
assert len(pending) >= 2
ids = [s["id"] for s in pending]
# A single stale observation must reject the entire batch, even with valid IDs.
stamps = [s["seen"] for s in pending]
api(path + "/accept-all", dict(revision=inventory["host"]["revision"], ids=ids,
                               seen=["2000-01-01T00:00:00Z", *stamps[1:]]), expect_status=409)
fresh = api(path)
assert not set(map(str, ids)).intersection(active_services(fresh))
current = [s for s in fresh["services"] if s["decision"] == "new" and s["misses"] == 0]
assert set(ids) == {s["id"] for s in current}
api(path + "/accept-all", dict(revision=fresh["host"]["revision"],
                               ids=[s["id"] for s in current], seen=[s["seen"] for s in current]))
active = active_services(api(path))
assert set(active) == set(map(str, ids))
status_id, = [str(s["id"]) for s in pending if s["name"] == "Agent_Status"]
print("PASS native cross-container enrollment, scheduled Pull, rescan and Accept All")

# Address and alias edits preserve the current registered identity, not a token.
before = api(path)["host"]
registered = identity(api(enrollment))
alias = api("", settings(before, alias="Synthetic LAN moved"))
assert alias["revision"] == before["revision"] + 1
assert alias["dynamic_pull_endpoint"] == "192.168.250.10:6557"
assert identity(api(enrollment)) == registered
api("", settings(before, pull_endpoint="192.168.250.11:6557"), expect_status=409)
api("", settings(alias, pull_endpoint="192.168.250.12:6557"), expect_status=422)
unchanged = api(path)["host"]
assert unchanged["revision"] == alias["revision"]
assert unchanged["dynamic_pull_endpoint"] == alias["dynamic_pull_endpoint"]
assert identity(api(enrollment)) == registered
moved = api("", settings(alias, pull_endpoint="192.168.250.11:6557"))
assert moved["revision"] == alias["revision"] + 1 and moved["mode"] == "pull"
assert moved["dynamic_pull_endpoint"] == "192.168.250.11:6557"
assert identity(api(enrollment)) == registered

assert search_ids("192.168.250.11") == {moved["id"]}
assert search_ids("192.168.250.11:6557") == {moved["id"]}
assert not search_ids("192.168.250.11", "paused")
for query in ("192.168.250.1", "192.168.250.10:6557", "192.168.250.11:6556"):
    assert not search_ids(query)
print("PASS LAN Pull search matches current IPv4 and port, respects status and excludes old address")

# Keep the live agent and its certificate, move only its synthetic bridge IP.
sp.run(["docker", "network", "disconnect", network, agent], check=True, timeout=20)
sp.run(["docker", "network", "connect", "--ip", "192.168.250.11", network, agent],
       check=True, timeout=20)
baseline = active_services(api(path))[status_id]
active = wait_fresh(path, active, status_id, baseline)
assert identity(api(enrollment)) == registered
print("PASS alias and allowlisted address edits retained mTLS identity; stale/forbidden edits denied; scheduled Pull resumed")

# An outstanding enrollment token must remain bound to its original revision.
pending = api("", dict(site="lab", host="pending-node", alias="Pending", mode="pull",
                       status="enabled", pull_endpoint="192.168.250.10:6557"))
pending_path = "/" + str(pending["id"]) + "/agent-enrollment"
api(pending_path, dict(revision=pending["revision"], ttl_seconds=120))
assert api(pending_path)["status"] == "pending"
api("", settings(pending, alias="Pending revised"))
assert api(pending_path)["status"] == "unregistered"
print("PASS old enrollment token no longer pending after host edit")

with open(checkpoint, "x", encoding="utf-8") as stream:
    json.dump(dict(id=host["id"], active=active, status_id=status_id,
                   identity=registered, endpoint=moved["dynamic_pull_endpoint"],
                   revision=moved["revision"]), stream)
