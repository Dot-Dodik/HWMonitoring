"""Disposable OMV Compose HTTPS acceptance, never a production client."""
import base64
import hmac
import http.client
import json
import os
import re
import secrets
import ssl
import sys
import struct
import time
from contextlib import closing
from pathlib import Path

DASHBOARD = "/api/dashboard?site=lab&q=demo-omv"
LOGIN = "/api/local-admin"
LOGOUT = "/api/logout"
ENROLL = "/api/auth/totp/enroll"
CONFIRM = "/api/auth/totp/confirm"
POLICY = "/api/auth-policy"
OPTIONS = "/api/auth/options"


def totp_code(secret, step):
    raw = base64.b32decode(secret + "=" * (-len(secret) % 8))
    signed = hmac.digest(raw, struct.pack(">Q", step), "sha1")
    start = signed[-1] & 15
    value = int.from_bytes(signed[start:start + 4], "big") & 0x7FFFFFFF
    return f"{value % 1000000:06d}"


def private_read(path):
    assert path.is_file() and path.stat().st_mode & 0o077 == 0, "private fixture required"
    return path.read_text()


class Lab:
    def __init__(self, ca):
        self.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        self.tls.load_verify_locations(cafile=ca)
        assert self.tls.check_hostname and self.tls.verify_mode == ssl.CERT_REQUIRED

    def request(self, method, path, expected, token=None, payload=None):
        assert path in (DASHBOARD, LOGIN, LOGOUT, ENROLL, CONFIRM, POLICY, OPTIONS), "fixed lab endpoints only"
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

    def login(self, password, admin=None, factor=None):
        payload = {"username": "hwadmin", "password": password}
        if admin is not None:
            payload["confirmation"] = password
        if factor is not None:
            payload["second_factor"] = factor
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
    assert lab.request("GET", OPTIONS, 200) == {"totp_enabled": True}
    lab.dashboard(state["active"])
    lab.dashboard(state["revoked"], 401)
    lab.dashboard(state["pre_policy"], 401)
    assert lab.request("GET", ENROLL, 200, state["active"]) == {
        "configured": True, "enabled": True, "enrolled": True}
    assert lab.request("GET", POLICY, 200, state["active"]) == {
        "revision": 2, "google_oidc_enabled": False, "totp_enabled": True}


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
        initial = lab.login(password, keys["ADMIN_TOKEN"])
        pre_policy = lab.login(password)
        assert initial != pre_policy
        lab.dashboard(initial)
        lab.dashboard(pre_policy)
        lab.logout(pre_policy)
        assert lab.request("GET", OPTIONS, 200) == {"totp_enabled": False}
        assert lab.request("GET", ENROLL, 200, initial) == {
            "configured": True, "enabled": False, "enrolled": False}
        enrollment = lab.request("POST", ENROLL, 200, initial, {})
        step = int(time.time()) // 30
        secret = enrollment["secret"]
        codes = lab.request("POST", CONFIRM, 200, initial,
                            {"enrollment": enrollment["enrollment"],
                             "code": totp_code(secret, step)})["recovery_codes"]
        assert len(set(codes)) == 8 and all(len(code) == 26 for code in codes)
        assert lab.request("POST", POLICY, 200, initial, {
            "revision": 1, "google_oidc_enabled": False, "totp_enabled": True,
            "password": password}) == {
                "revision": 2, "google_oidc_enabled": False, "totp_enabled": True}
        lab.dashboard(initial, 401)
        lab.request("GET", DASHBOARD, 401, keys["ADMIN_TOKEN"])
        lab.request("POST", LOGIN, 428, payload={"username": "hwadmin", "password": password})
        active = lab.login(password, factor=codes[0])
        revoked = lab.login(password, factor=codes[1])
        assert active != revoked
        lab.dashboard(active)
        lab.dashboard(revoked)
        lab.logout(revoked)
        state = {"password": password, "active": active, "revoked": revoked,
                 "pre_policy": initial, "secret": secret, "enroll_step": step,
                 "used_recovery": codes[0], "copy_recovery": codes[2],
                 "write_recovery": codes[3], "wrong_key_recovery": codes[4]}
        check_active(lab, state)
        with statefile.open("x") as stream:
            json.dump(state, stream)
        assert statefile.stat().st_mode & 0o077 == 0
        print("PASS source local admin, default-off TOTP enrollment, policy enable and two recovery sessions; one revoked")
        return

    state = json.loads(private_read(statefile))
    check_active(lab, state)
    if phase in ("restart", "source-after-copy"):
        print("PASS " + phase + " active session retained and previously revoked session rejected")
    elif phase == "wrong-key":
        # A syntactically valid but different storage key must not allow a
        # six-digit TOTP proof or make password/static-token access possible.
        # Recovery codes are independent one-time proofs by design.
        primary = {"username": "hwadmin", "password": state["password"]}
        lab.request("POST", LOGIN, 428, payload=primary)
        code = totp_code(state["secret"], int(time.time()) // 30)
        lab.request("POST", LOGIN, 503, payload=dict(primary, second_factor=code))
        lab.request("POST", LOGIN, 401, payload=dict(primary, second_factor=state["used_recovery"]))
        emergency = lab.login(state["password"], factor=state["wrong_key_recovery"])
        assert emergency not in (state["active"], state["revoked"], state["pre_policy"])
        lab.dashboard(emergency)
        lab.logout(emergency)
        lab.request("POST", LOGIN, 401, payload=dict(primary, second_factor=state["wrong_key_recovery"]))
        check_active(lab, state)
        print("PASS wrong TOTP storage key returns 503; password-only/used recovery rejected; one-time recovery still usable")
    elif phase == "restore":
        # The archived enabled policy must require MFA, and previously used
        # recovery proofs must remain consumed in the independent database.
        primary = {"username": "hwadmin", "password": state["password"]}
        lab.request("POST", LOGIN, 401, payload={
            "username": "hwadmin", "password": "incorrect-" + secrets.token_urlsafe(32)
        })
        lab.request("POST", LOGIN, 428, payload=primary)
        lab.request("POST", LOGIN, 401, payload=dict(primary, second_factor=state["used_recovery"]))
        lab.request("POST", LOGIN, 401, payload=dict(primary, second_factor=state["wrong_key_recovery"]))
        lab.logout(state["active"])

        # A real TOTP code proves decryption of the archived factor with the
        # archived storage key; avoid the already consumed enrollment step.
        deadline = time.monotonic() + 35
        while int(time.time()) // 30 <= state["enroll_step"]:
            assert time.monotonic() < deadline, "lab TOTP clock did not advance"
            time.sleep(.2)
        current = totp_code(state["secret"], int(time.time()) // 30)
        factor_session = lab.login(state["password"], factor=current)
        lab.dashboard(factor_session)
        lab.logout(factor_session)
        lab.request("POST", LOGIN, 401, payload=dict(primary, second_factor=current))

        new = lab.login(state["password"], factor=state["copy_recovery"])
        assert len({state["active"], state["revoked"], factor_session, new}) == 4
        lab.dashboard(new)
        lab.logout(new)
        lab.request("POST", LOGIN, 401, payload=dict(primary, second_factor=state["copy_recovery"]))
        for old in (state["active"], state["revoked"], state["pre_policy"], factor_session, new):
            lab.dashboard(old, 401)
        print("PASS restored enabled TOTP, archived key decrypts factor, password-only and used proofs rejected; all tested sessions revoked")
    else:
        raise AssertionError("unknown fixture phase")


if __name__ == "__main__":
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    os.umask(0o077)
    phase, ca, env, statefile = sys.argv[1:]
    assert phase in ("seed", "restart", "wrong-key", "restore", "source-after-copy")
    # Every phase uses the same archived loopback CA, never system trust.
    run(phase, Lab(ca), Path(env), Path(statefile))
