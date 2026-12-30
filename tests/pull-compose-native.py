"""CI only. Enroll a pinned native agent on the isolated Compose bridge."""
import json
import os
import subprocess as sp
import sys
import time

server, agent = sys.argv[1:]
assert os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"


def api(path, body=None, *, expect_denial=False):
    cmd = ["docker", "exec", "-i", server, "sh", "-ec",
           'exec curl --noproxy "*" -fsS --max-time 8 -H "Authorization: Bearer $ADMIN_TOKEN" '
           '-H "Content-Type: application/json" "$@"', "api"]
    if body is not None:
        cmd.extend(["--data-binary", "@-"])
    if expect_denial:
        cmd.extend(["-o", "/dev/null", "-w", "%{http_code}"])
    cmd.append("http://127.0.0.1:8080/api/hosts" + path)
    result = sp.run(cmd, input=json.dumps(body).encode() if body is not None else b"",
                    stdout=sp.PIPE, check=not expect_denial, timeout=12)
    if expect_denial:
        assert result.returncode == 22 and result.stdout == b"422", "expected policy denial"
        return None
    return json.loads(result.stdout) if result.stdout else None


# Both endpoints are inside the bridge, but neither matches the generated policy.
for endpoint in ("192.168.250.11:6557", "192.168.250.10:6556"):
    api("", dict(site="lab", host="lab-node", alias="Synthetic LAN", mode="pull",
                 status="enabled", pull_endpoint=endpoint), expect_denial=True)
print("PASS denied neighboring IP and default port before enrollment")

host = api("", dict(site="lab", host="lab-node", alias="Synthetic LAN", mode="pull",
                    status="enabled", pull_endpoint="192.168.250.10:6557"))
assert host["dynamic_pull_endpoint"] == "192.168.250.10:6557"
path = "/" + str(host["id"])
enrollment = path + "/agent-enrollment"
token = api(enrollment, dict(revision=host["revision"], ttl_seconds=120))["token"]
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
pending = [s for s in inventory["services"] if s["decision"] == "new"]
assert len(pending) >= 2
ids = [s["id"] for s in pending]
api(path + "/accept-all", dict(revision=inventory["host"]["revision"],
                               ids=ids, seen=[s["seen"] for s in pending]))
active = {s["id"] for s in api(path)["services"] if s["decision"] == "active"}
assert active == set(ids)
print("PASS native cross-container enrollment, scheduled Pull, rescan and Accept All")
