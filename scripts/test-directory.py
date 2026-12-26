"""Local-only LDAPS simple bind fixture and role/session/audit integration."""
import base64
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import secrets
import socketserver
import ssl
import struct
import subprocess as sp
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlparse

PASSWORD = secrets.token_hex(16)
ADMIN = secrets.token_hex(24)


def tlv(tag, data):
    assert len(data) < 128
    return bytes([tag, len(data)]) + data


class Bind(socketserver.StreamRequestHandler):
    def handle(self):
        tag, size = self.rfile.read(2)
        packet = self.rfile.read(size)
        assert tag == 48 and packet[0] == 2
        mid = packet[:2 + packet[1]]
        dn = b"uid=localtest,dc=lab"
        bind = tlv(96, b"\x02\x01\x03" + tlv(4, dn) + tlv(128, PASSWORD.encode()))
        code = 0 if packet == mid + bind else 49
        self.wfile.write(tlv(48, mid + tlv(97, bytes([10, 1, code, 4, 0, 4, 0]))))


def api(path, token=None, payload=None, expected=200):
    conn = http.client.HTTPConnection("127.0.0.1", 18084, timeout=10)
    try:
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        conn.request("GET" if payload is None else "POST", "/api/" + path,
                     None if payload is None else json.dumps(payload), headers)
        res = conn.getresponse()
        assert res.status == expected, (path, res.status, expected)
        body = res.read()
        json_response = res.getheader("Content-Type", "").startswith("application/json")
        return json.loads(body) if body and (json_response or res.status < 400) else None
    finally:
        conn.close()


def test():
    info = dict(username="localtest", password=PASSWORD)
    for _ in range(100):
        try:
            api("dashboard", ADMIN)
            break
        except ConnectionRefusedError:
            time.sleep(.1)
    api("login", payload=dict(info, password=""), expected=401)
    api("login", payload=dict(info, password=secrets.token_hex(16)), expected=401)
    login = api("login", payload=info)
    key = login["token"]
    assert login["role"] == "operator"
    assert api("dashboard", key)["actor"] == "ldap/localtest"
    api("audit", key, expected=403)
    api("hosts", key, dict(site="lab", host="sample", alias="Node",
                            mode="push", status="enabled"), 403)
    api("logout", key, {}, 204)
    api("dashboard", key, expected=401)
    rows = api("audit", ADMIN)
    assert [(r["actor"], r["action"], r["status"]) for r in rows] == [
        ("ldap/localtest", "/api/logout", 204), ("ldap/localtest", "/api/hosts", 403)]
    assert all(s not in json.dumps(rows) for s in (PASSWORD, key, ADMIN))
    print("PASS local LDAPS bind, role, logout, audit access and redaction")


def google_request(method, path, expected, headers=None, payload=None):
    conn = http.client.HTTPConnection("127.0.0.1", 18084, timeout=10)
    try:
        headers = dict(headers or {})
        if method == "POST":
            headers["Content-Type"] = "application/json"
        body = json.dumps(payload or {}) if method == "POST" else None
        conn.request(method, "/api/auth/google/" + path, body, headers)
        res = conn.getresponse()
        assert res.status == expected, (path, res.status, expected)
        output = res.read()
        return res.headers, json.loads(output) if output else None
    finally:
        conn.close()


def totp_code(secret, offset=0):
    raw = base64.b32decode(secret + "=" * (-len(secret) % 8))
    step = int(time.time()) // 30 + offset
    signed = hmac.digest(raw, struct.pack(">Q", step), "sha1")
    start = signed[-1] & 15
    value = int.from_bytes(signed[start:start + 4], "big") & 0x7FFFFFFF
    return f"{value % 1000000:06d}"


def test_google(database):
    def sql(statement):
        return sp.check_output(["psql", database, "-XAtq", "-v", "ON_ERROR_STOP=1", "-c", statement],
                               text=True).strip()

    assert api("auth/google") == {"enabled": False}
    google_request("GET", "start", 404)
    sql("""INSERT INTO google_oidc_identities(issuer,subject,role)
           VALUES ('https://accounts.google.com','loopback-subject','viewer');
           UPDATE authentication_policy SET google_oidc_enabled=true""")
    assert api("auth/google") == {"enabled": True}
    headers, _ = google_request("GET", "start", 303)
    url = urlparse(headers["Location"])
    assert url.scheme == "https" and url.hostname == "accounts.google.com"
    params = parse_qs(url.query)
    assert params["code_challenge_method"] == ["S256"]
    assert params["scope"] == ["openid"]
    assert "client_secret" not in params and "code_verifier" not in params
    assert headers["Cache-Control"] == "no-store" and headers["Referrer-Policy"] == "no-referrer"
    browser_cookie = headers["Set-Cookie"]
    assert all(flag in browser_cookie for flag in ("Secure", "HttpOnly", "SameSite=Lax", "Path=/"))
    def handoff(browser_cookie, revision):
        browser_pair = browser_cookie.split(";", 1)[0]
        browser = browser_pair.split("=", 1)[1]
        grant = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
        grant_digest = hashlib.sha256(grant.encode()).hexdigest()
        browser_digest = hashlib.sha256(browser.encode()).hexdigest()
        assert sql(f"""SELECT stage_google_grant(decode('{grant_digest}','hex'),
            decode('{browser_digest}','hex'),'https://accounts.google.com','loopback-subject',{revision})""") == "t"
        cookies = browser_pair + "; __Host-hwmon-grant=" + grant
        return browser_pair, {"Cookie": cookies, "Origin": "https://monitor.test"}

    browser_pair, trusted = handoff(browser_cookie, 1)
    cookies = trusted["Cookie"]
    google_request("POST", "finish", 403, dict(trusted, Origin="https://other.test"))
    google_request("POST", "finish", 401, dict(trusted, Cookie=cookies + "; " + browser_pair))
    headers, response = google_request("POST", "finish", 200, trusted)
    key = response["token"]
    assert key.startswith("g.")
    assert len(headers.get_all("Set-Cookie")) == 2
    assert all("Max-Age=0" in value for value in headers.get_all("Set-Cookie"))
    google_request("POST", "finish", 401, trusted)
    assert api("dashboard", key)["actor"] == "google/loopback-subject"
    api("audit", key, expected=403)
    logout_token = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
    logout_digest = hashlib.sha256(logout_token.encode()).hexdigest()
    sql(f"""INSERT INTO google_oidc_sessions(digest,issuer,subject,policy_revision)
           VALUES(decode('{logout_digest}','hex'),'https://accounts.google.com','loopback-subject',1)""")
    api("logout", "g." + logout_token, {}, 204)
    api("dashboard", "g." + logout_token, expected=401)
    enrollment = api("auth/totp/enroll", key, {})
    codes = api("auth/totp/confirm", key, dict(enrollment=enrollment["enrollment"],
                                               code=totp_code(enrollment["secret"])))["recovery_codes"]
    sql("UPDATE authentication_policy SET totp_enabled=true,revision=revision+1")
    assert api("auth/google") == {"enabled": True}
    assert api("auth/options") == {"totp_enabled": True}
    api("dashboard", key, expected=401)
    headers, _ = google_request("GET", "start", 303)
    _, mfa = handoff(headers["Set-Cookie"], 2)
    google_request("POST", "finish", 428, mfa)
    _, response = google_request("POST", "finish", 200, mfa, {"second_factor": codes[0]})
    verified = response["token"]
    assert api("dashboard", verified)["actor"] == "google/loopback-subject"
    assert sql("SELECT count(*) FROM google_oidc_sessions WHERE totp_verified") == "1"
    headers, _ = google_request("GET", "start", 303)
    _, retry = handoff(headers["Set-Cookie"], 2)
    google_request("POST", "finish", 401, retry, {"second_factor": codes[0]})
    google_request("POST", "finish", 200, retry, {"second_factor": codes[1]})

    sql("UPDATE authentication_policy SET google_oidc_enabled=false,revision=revision+1")
    assert api("auth/google") == {"enabled": False}
    assert api("auth/options") == {"totp_enabled": True}
    api("dashboard", verified, expected=401)
    print("PASS Google browser start, same-origin handoff, cookie clearing and bearer policy")
    print("PASS Google plus TOTP handoff, policy independence and replay rejection")


def test_totp_enrollment(database):
    def sql(statement):
        return sp.check_output(["psql", database, "-XAtq", "-v", "ON_ERROR_STOP=1", "-c", statement],
                               text=True).strip()

    api("auth/totp/enroll", ADMIN, expected=403)
    api("auth/totp/enroll", ADMIN, {}, 403)
    local_password = secrets.token_hex(16)
    local = api("local-admin", ADMIN,
                dict(username="hwadmin", password=local_password, confirmation=local_password))["token"]
    assert api("auth/totp/enroll", local) == dict(configured=True, enabled=False, enrolled=False)
    initial = api("auth/totp/enroll", local, {})
    other = api("local-admin", payload=dict(username="hwadmin", password=local_password))["token"]
    valid = dict(enrollment=initial["enrollment"], code=totp_code(initial["secret"]))
    api("auth/totp/confirm", other, valid, 401)
    wrong = str((int(valid["code"]) + 1) % 1000000).zfill(6)
    recent = {totp_code(initial["secret"]), totp_code(initial["secret"], -1), totp_code(initial["secret"], 1)}
    while wrong in recent:
        wrong = str((int(wrong) + 1) % 1000000).zfill(6)
    api("auth/totp/confirm", local, dict(valid, code=wrong), 401)
    valid["code"] = totp_code(initial["secret"])
    codes = api("auth/totp/confirm", local, valid)["recovery_codes"]
    assert len(set(codes)) == 8 and all(len(code) == 26 for code in codes)
    assert api("auth/totp/enroll", local) == dict(configured=True, enabled=False, enrolled=True)
    api("auth/totp/confirm", local, valid, 401)
    api("auth/totp/enroll", local, {}, 409)
    assert sql("SELECT provider,subject,octet_length(sealed) FROM totp_factors") == "local|hwadmin|48"
    digests = set(sql("SELECT encode(digest,'hex') FROM totp_recovery_codes").splitlines())
    for code in codes:
        unpadded = code + "=" * (-len(code) % 8)
        assert hashlib.sha256(base64.b32decode(unpadded)).hexdigest() in digests
    sql("UPDATE directory_sessions SET expires=now()+interval '20 minutes'")
    api("auth/totp/enroll", other, {}, 403)

    ldap = api("login", payload=dict(username="localtest", password=PASSWORD))["token"]
    ldap_enrollment = api("auth/totp/enroll", ldap, {})
    api("auth/totp/confirm", ldap, dict(enrollment=ldap_enrollment["enrollment"],
                                       code=totp_code(ldap_enrollment["secret"])))
    sql("""UPDATE authentication_policy SET totp_enabled=true,revision=revision+1;
           UPDATE totp_factors SET last_step=NULL WHERE provider='ldap'""")
    api("dashboard", local, expected=401)
    api("dashboard", ADMIN, expected=401)
    assert api("auth/options") == {"totp_enabled": True}
    primary = dict(username="hwadmin", password=local_password)
    api("local-admin", payload=primary, expected=428)
    local_mfa = api("local-admin", payload=dict(primary, second_factor=codes[0]))["token"]
    assert api("dashboard", local_mfa)["actor"] == "local/hwadmin"
    api("local-admin", payload=dict(primary, second_factor=codes[0]), expected=401)

    directory = dict(username="localtest", password=PASSWORD)
    api("login", payload=directory, expected=428)
    current = totp_code(ldap_enrollment["secret"])
    ldap_mfa = api("login", payload=dict(directory, second_factor=current))["token"]
    assert api("dashboard", ldap_mfa)["actor"] == "ldap/localtest"
    api("login", payload=dict(directory, second_factor=current), expected=401)
    for _ in range(4):
        api("login", payload=dict(directory, second_factor="invalid-recovery-code"), expected=401)
    api("login", payload=dict(directory, second_factor="invalid-recovery-code"), expected=429)

    sql("UPDATE authentication_policy SET totp_enabled=false,revision=revision+1")
    api("dashboard", ldap_mfa, expected=401)
    sql("DELETE FROM directory_sessions; UPDATE authentication_policy SET revision=1")
    print("PASS TOTP enrollment proof, session binding, encrypted storage and recovery digests")
    print("PASS local and LDAP TOTP, recovery replay, attempt limits and static token rejection")
    return local_password, codes[1:]


def test_authentication_policy(database, password, codes):
    def sql(statement):
        return sp.check_output(["psql", database, "-XAtq", "-v", "ON_ERROR_STOP=1", "-c", statement],
                               text=True).strip()

    def login(code=None):
        payload = dict(username="hwadmin", password=password)
        if code:
            payload["second_factor"] = code
        return api("local-admin", payload=payload)["token"]

    def policy(token, revision, google, totp, expected=200, current_password=password, code=None):
        payload = dict(revision=revision, google_oidc_enabled=google, totp_enabled=totp,
                       password=current_password)
        if code:
            payload["second_factor"] = code
        return api("auth-policy", token, payload, expected)

    key = login()
    policy(ADMIN, 1, True, False, expected=403)
    policy(key, 1, True, False, expected=401, current_password="fixture-wrong-password")
    policy(key, 40, True, False, expected=409)
    assert policy(key, 1, True, False) == dict(revision=2, google_oidc_enabled=True, totp_enabled=False)
    api("dashboard", key, expected=401)
    key = login()
    assert policy(key, 2, True, True) == dict(revision=3, google_oidc_enabled=True, totp_enabled=True)
    api("dashboard", key, expected=401)
    key = login(codes[0])
    policy(key, 3, False, True, expected=428)
    policy(key, 3, False, True, expected=409, code=codes[0])
    assert policy(key, 3, False, True, code=codes[1]) == dict(
        revision=4, google_oidc_enabled=False, totp_enabled=True)
    api("dashboard", key, expected=401)
    key = login(codes[2])
    assert policy(key, 4, False, False, code=codes[3]) == dict(
        revision=5, google_oidc_enabled=False, totp_enabled=False)
    api("dashboard", key, expected=401)
    audit = api("audit", login())
    entries = [row for row in audit if row["action"] == "/api/auth-policy"]
    assert sum(row["status"] == 200 and row["actor"] == "local/hwadmin" for row in entries) == 4
    assert all(secret not in json.dumps(entries) for secret in [password, *codes])
    print("PASS independent Admin toggles, reauthentication, session revocation and audit redaction")
    sql("DELETE FROM directory_sessions; UPDATE authentication_policy SET revision=1")


def test_google_identity_admin(database, password):
    def sql(statement):
        return sp.check_output(["psql", database, "-XAtq", "-v", "ON_ERROR_STOP=1", "-c", statement],
                               text=True).strip()

    credentials = dict(username="hwadmin", password=password)
    key = api("local-admin", payload=credentials)["token"]
    path = "auth/google/identities"
    lookup = path + "?subject=managed-fixture"
    change = dict(subject="managed-fixture", revision=None, role="viewer", enabled=True, password=password)
    api(lookup, key, expected=404)
    api(path, ADMIN, change, 403)
    api(path, key, dict(change, role="admin"), 422)
    assert api(path, key, change)["revision"] == 1
    api(path, key, change, 409)
    assert api(lookup, key) == dict(subject="managed-fixture",role="viewer",enabled=True,revision=1)
    sql("UPDATE authentication_policy SET google_oidc_enabled=true")

    def grant(marker):
        browser = "decode(repeat('ab',32),'hex')"
        token = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
        digest = hashlib.sha256(token.encode()).hexdigest()
        stored = f"decode('{marker * 64}','hex')"
        assert sql(f"""SELECT stage_google_grant({stored},{browser},
            'https://accounts.google.com','managed-fixture',1)""") == "t"
        return "g." + token, f"SELECT consume_google_grant({stored},{browser},decode('{digest}','hex'))"

    old, issued = grant("a")
    assert sql(issued) == "t"
    assert api("dashboard", old)["role"] == "viewer"
    _, pending = grant("b")
    assert api(path, key, dict(change, revision=1, role="operator"))["revision"] == 2
    api("dashboard", old, expected=401)
    assert sql(pending) == "f"
    api(path, key, dict(change, revision=1, enabled=False), 409)
    token, issued = grant("c")
    assert sql(issued) == "t"
    assert api("dashboard", token)["role"] == "operator"
    assert api(path, key, dict(change, revision=2, role="operator", enabled=False))["revision"] == 3
    assert api(path, key, dict(change, revision=3, role="operator"))["revision"] == 4
    api("dashboard", token, expected=401)
    assert api("dashboard", key)["role"] == "admin"
    sql("DELETE FROM google_oidc_identities WHERE subject='managed-fixture'; "
        "DELETE FROM directory_sessions; UPDATE authentication_policy SET google_oidc_enabled=false")
    print("PASS Admin Google allowlist edits, stale revision rejection and identity-scoped revocation")


with tempfile.TemporaryDirectory() as td, socketserver.TCPServer(("127.0.0.1", 0), Bind) as fixture:
    cert, key, data = [Path(td) / name for name in ("cert", "key", "db")]
    sp.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
            "-addext", "basicConstraints=critical,CA:FALSE",
            "-out", cert, "-keyout", key], check=True, stderr=sp.DEVNULL)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    fixture.socket = ctx.wrap_socket(fixture.socket, server_side=True)
    threading.Thread(target=fixture.serve_forever, daemon=True).start()
    sp.run(["initdb", "-D", data, "-A", "trust", "-U", "postgres"], check=True, stdout=sp.DEVNULL)
    ctl = ["pg_ctl", "-D", data, "-w", "-s"]
    sp.run(ctl + ["-l", Path(td) / "log", "-o", "-p 55646 -k '' -h 127.0.0.1", "start"], check=True)
    try:
        env = dict(PATH=os.environ["PATH"], SSL_CERT_FILE=str(cert),
                   LDAP_URL=f"ldaps://localhost:{fixture.server_address[1]}",
                   LDAP_ROLES="localtest=operator", LDAP_BASE_DN="dc=lab",
                   ADMIN_TOKEN=ADMIN, AGENT_TOKEN=secrets.token_hex(24),
                   DATABASE_URL="postgresql://postgres@127.0.0.1:55646/postgres",
                   GOOGLE_OIDC_CLIENT_ID="fixture-client", GOOGLE_OIDC_CLIENT_SECRET="fixture-secret",
                   GOOGLE_OIDC_REDIRECT_URI="https://monitor.test/api/auth/google/callback",
                   GOOGLE_OIDC_STATE_KEY=base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("="),
                   TOTP_STORAGE_KEY=base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("="),
                   BIND_ADDR="127.0.0.1:18084", POLL_ROLE="central")
        with sp.Popen(["target/debug/server"], env=env) as proc:
            try:
                test()
                password, codes = test_totp_enrollment(env["DATABASE_URL"])
                test_authentication_policy(env["DATABASE_URL"], password, codes)
                test_google_identity_admin(env["DATABASE_URL"], password)
                test_google(env["DATABASE_URL"])
            finally:
                proc.terminate()
    finally:
        sp.run(ctl + ["-m", "fast", "stop"], check=True)
        fixture.shutdown()
