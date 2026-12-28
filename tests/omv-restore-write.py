"""Write a new report to the restored disposable Compose gateway only."""
import http.client
import json
import os
import re
import ssl
import sys
from contextlib import closing
from pathlib import Path

HOST = "new-after-restore"
SITE = "restore-write"
VALUES = {"CPU": 99, "Memory": 81, "Filesystem /": 21}


def read_credentials(path):
    assert path.is_file() and path.stat().st_mode & 0o077 == 0
    keys = {}
    for line in path.read_text().splitlines():
        k, sep, v = line.partition("=")
        if k in ("LAB_IP", "ADMIN_TOKEN", "AGENT_TOKEN"):
            assert sep and k not in keys
            keys[k] = v
    assert keys["LAB_IP"] == "127.0.0.1"
    admin, agent = keys["ADMIN_TOKEN"], keys["AGENT_TOKEN"]
    assert admin != agent and all(re.fullmatch(r"[0-9a-f]{64}", v) for v in (admin, agent))
    return admin, agent


def validate(data):
    assert data["matches"] == 3 and len(data["rows"]) == 3
    assert all((r["site"], r["host"]) == (SITE, HOST) for r in data["rows"])
    assert {r["service"]: r["value"] for r in data["rows"]} == VALUES


def request(tls, method, path, token, expected, payload=None):
    assert path in ("/api/ingest", "/api/dashboard?site=restore-write&q=new-after-restore",
                    "/api/local-admin", "/api/logout")
    headers = {"Authorization": "Bearer " + token} if token is not None else {}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    with closing(http.client.HTTPSConnection("127.0.0.1",18444,timeout=12,context=tls)) as conn:
        conn.request(method,path,json.dumps(payload) if payload is not None else None,headers)
        res = conn.getresponse()
        body = res.read(262145)
        assert len(body) <= 262144
        assert res.status == expected, f"lab HTTP {res.status}, expected {expected}"
        return json.loads(body) if expected == 200 else None


def run(ca, env, statefile):
    admin, agent = read_credentials(env)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.load_verify_locations(cafile=ca)
    assert tls.check_hostname and tls.verify_mode == ssl.CERT_REQUIRED
    payload = dict(site=SITE,host=HOST,cpu=99,memory=81,disk=21)
    request(tls,"POST","/api/ingest",agent,204,payload)
    assert statefile.is_file() and statefile.stat().st_mode & 0o077 == 0
    state = json.loads(statefile.read_text())
    path = "/api/dashboard?site=restore-write&q=new-after-restore"
    request(tls,"GET",path,admin,401)
    response = request(tls,"POST","/api/local-admin",None,200,
                       dict(username="hwadmin",password=state["password"],
                            second_factor=state["write_recovery"]))
    assert response["role"] == "admin"
    token = response["token"]
    assert re.fullmatch(r"s\.[0-9a-f]{64}", token)
    try:
        validate(request(tls,"GET",path,token,200))
    finally:
        request(tls,"POST","/api/logout",token,204)
    request(tls,"GET",path,token,401)
    print("PASS fresh report via restored HTTPS, three exact values through MFA session, session revoked")


if __name__ == "__main__":
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    ca, env, statefile = map(Path, sys.argv[1:])
    run(ca, env, statefile)
