"""Disposable OMV Compose HTTPS acceptance, never a production client."""
import http.client
import json
import os
import re
import secrets
import ssl
import sys
from contextlib import closing
from pathlib import Path

DASHBOARD = "/api/dashboard?site=lab&q=demo-omv"
LOGIN = "/api/local-admin"
LOGOUT = "/api/logout"


def private_read(path):
    assert path.is_file() and path.stat().st_mode & 0o077 == 0, "private fixture required"
    return path.read_text()


class Lab:
    def __init__(self, ca):
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.tls.load_verify_locations(cafile=ca)
        assert self.tls.check_hostname and self.tls.verify_mode == ssl.CERT_REQUIRED

    def request(self, method, path, expected, token=None, payload=None):
        assert path in (DASHBOARD, LOGIN, LOGOUT), "fixed lab endpoints only"
        headers = {}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode()
        with closing(http.client.HTTPSConnection("127.0.0.1", 18444, timeout=12,
                                                 context=self.tls)) as connection:
            connection.request(method, path, body, headers)
            response = connection.getresponse()
            data = response.read(262145)
            assert len(data) <= 262144, "lab response exceeds bound"
            assert response.status == expected, (
                f"{method} {path} expected {expected}, got {response.status}"
            )
            return json.loads(data) if expected == 200 else None

    def login(self, password, admin=None):
        payload = {"username": "hwadmin", "password": password}
        if admin is not None:
            payload["confirmation"] = password
        response = self.request("POST", LOGIN, 200, admin, payload)
        assert response["role"] == "admin"
        token = response["token"]
        assert re.fullmatch(r"s\.[0-9a-f]{64}", token), "invalid session shape"
        return token

    def dashboard(self, token, expected=200):
        data = self.request("GET", DASHBOARD, expected, token)
        if expected == 200:
            assert data["actor"] == "local/hwadmin" and data["role"] == "admin"
            assert data["matches"] == 3 and len(data["rows"]) == 3
            assert all((r["site"], r["host"]) == ("lab", "demo-omv") for r in data["rows"])
            assert {r["service"]: r["value"] for r in data["rows"]} == {
                "CPU": 96, "Memory": 81, "Filesystem /": 21
            }

    def logout(self, token):
        self.request("POST", LOGOUT, 204, token)
        self.dashboard(token, 401)


def check_active(lab, state):
    assert lab.request("GET", LOGIN, 200) == {"setup": False}
    lab.dashboard(state["active"])
    lab.dashboard(state["revoked"], 401)


def run(phase, lab, env, statefile):
    if phase == "seed":
        keys = {}
        for line in private_read(env).splitlines():
            key, sep, value = line.partition("=")
            if key in ("LAB_IP", "ADMIN_TOKEN"):
                assert sep and key not in keys
                keys[key] = value
        assert keys["LAB_IP"] == "127.0.0.1"
        assert re.fullmatch(r"[0-9a-f]{64}", keys["ADMIN_TOKEN"])
        assert lab.request("GET", LOGIN, 200) == {"setup": True}
        password = secrets.token_urlsafe(32)
        active = lab.login(password, keys["ADMIN_TOKEN"])
        revoked = lab.login(password)
        assert active != revoked
        lab.dashboard(active)
        lab.dashboard(revoked)
        lab.logout(revoked)
        state = {"password": password, "active": active, "revoked": revoked}
        check_active(lab, state)
        with statefile.open("x") as stream:
            json.dump(state, stream)
        assert statefile.stat().st_mode & 0o077 == 0
        print("PASS source local admin initialized over HTTPS; two sessions, one revoked before backup")
        return

    state = json.loads(private_read(statefile))
    check_active(lab, state)
    if phase in ("restart", "source-after-copy"):
        print("PASS " + phase + " active session retained and previously revoked session rejected")
    elif phase == "restore":
        # Restoring a backup preserves the session state at that point. Exercise
        # explicit revocation on the isolated copy before any operator use.
        lab.request("POST", LOGIN, 401, payload={
            "username": "hwadmin", "password": "incorrect-" + secrets.token_urlsafe(32)
        })
        lab.logout(state["active"])
        new = lab.login(state["password"])
        assert new not in (state["active"], state["revoked"])
        lab.dashboard(new)
        lab.logout(new)
        for old in (state["active"], state["revoked"], new):
            lab.dashboard(old, 401)
        print("PASS restored HTTPS local credential, wrong password rejected, archived and new sessions revoked")
    else:
        raise AssertionError("unknown fixture phase")


if __name__ == "__main__":
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    os.umask(0o077)
    phase, ca, env, statefile = sys.argv[1:]
    assert phase in ("seed", "restart", "restore", "source-after-copy")
    # Every phase uses the same archived loopback CA, never system trust.
    run(phase, Lab(ca), Path(env), Path(statefile))
