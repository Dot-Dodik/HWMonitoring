"""Run the Google callback against a TLS provider in a disposable, networkless lab."""
import base64
from contextlib import contextmanager
import hashlib
import hmac
import http.client
import http.server
import json
import os
from pathlib import Path
import secrets
import socket
import ssl
import struct
import subprocess as sp
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit

ISSUER = "https://accounts.google.com"
ORIGIN = "https://monitor.test"
REDIRECT = ORIGIN + "/api/auth/google/callback"
CLIENT = "fixture-client"
SECRET = "fixture-client-secret"
SUBJECT = "isolated-oidc-subject"
OTHER_SUBJECT = SUBJECT.upper()


def encoded(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def openssl(*args, data=None):
    return sp.run(["openssl", *args], input=data, check=True,
                  stdout=sp.PIPE, stderr=sp.PIPE).stdout


class Provider(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        return

    def json_response(self, body):
        payload = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        path = urlsplit(self.path)
        self.server.requests.append(("GET", path.path))
        if path.path == "/oauth2/v3/certs":
            self.json_response({"keys": [self.server.jwk]})
            return
        assert path.path == "/o/oauth2/v2/auth"
        query = parse_qs(path.query, strict_parsing=True)
        assert query["redirect_uri"] == [REDIRECT] and query["client_id"] == [CLIENT]
        assert query["scope"] == ["openid"] and query["response_type"] == ["code"]
        assert query["code_challenge_method"] == ["S256"]
        code = secrets.token_urlsafe(32)
        self.server.codes[code] = (query["code_challenge"][0], query["nonce"][0], self.server.subject)
        self.send_response(303)
        self.send_header("Location", REDIRECT + "?" + urlencode({"code": code, "state": query["state"][0]}))
        self.send_header("Content-Length", "0")
        self.send_header("Connection", "close")
        self.end_headers()

    def do_POST(self):
        self.server.requests.append(("POST", urlsplit(self.path).path))
        assert self.path == "/token"
        data = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode(), strict_parsing=True)
        assert data["client_id"] == [CLIENT] and data["client_secret"] == [SECRET]
        assert data["grant_type"] == ["authorization_code"] and data["redirect_uri"] == [REDIRECT]
        challenge, nonce, subject = self.server.codes.pop(data["code"][0])
        assert encoded(hashlib.sha256(data["code_verifier"][0].encode()).digest()) == challenge
        if self.server.wrong_nonce:
            nonce = encoded(secrets.token_bytes(32))
        now = int(time.time())
        header = {"alg": "RS256", "typ": "JWT", "kid": self.server.jwk["kid"]}
        claims = {"iss": ISSUER, "sub": subject, "aud": CLIENT, "exp": now + 120, "iat": now, "nonce": nonce}
        token = ".".join(encoded(json.dumps(part, separators=(",", ":")).encode()) for part in (header, claims))
        sig = openssl("dgst", "-sha256", "-sign", str(self.server.signer), data=token.encode())
        self.json_response({"id_token": token + "." + encoded(sig)})


def request(connection, path, expected=200, body=None, headers=None):
    headers = dict(headers or {})
    if body is not None:
        headers["Content-Type"] = "application/json"
    try:
        connection.request("GET" if body is None else "POST", path,
                           json.dumps(body) if body is not None else None, headers)
        response = connection.getresponse()
        data = response.read()
        assert response.status == expected, (path.split("?")[0], response.status, expected)
        content_type = response.getheader("Content-Type", "")
        return response.headers, json.loads(data) if data and content_type.startswith("application/json") else None
    finally:
        connection.close()


def app(port, path, expected=200, payload=None, token=None, headers=None):
    headers = dict(headers or {})
    if token:
        headers["Authorization"] = "Bearer " + token
    return request(http.client.HTTPConnection("127.0.0.1", port, timeout=12),
                   path, expected, payload, headers)


def otp(secret):
    key = base64.b32decode(secret + "=" * (-len(secret) % 8))
    tag = hmac.digest(key, struct.pack(">Q", int(time.time()) // 30), "sha1")
    at = tag[-1] & 15
    value = int.from_bytes(tag[at:at + 4], "big") & 0x7fffffff
    return f"{value % 1000000:06d}"


def verify_layout_acl(api, admin, google, other_google):
    site = "oidc-layout-lab"
    actor = "google/" + SUBJECT
    other_actor = "google/" + OTHER_SUBJECT
    layout = {"order": [2, 0, 1, 3], "wide": [2]}
    draft = {**layout, "site": site, "revision": 0,
             "readers": [other_actor]}
    _, saved = api("layouts", token=admin, payload=draft)
    listing = "layouts?" + urlencode({"site": site})
    detail = listing + "&" + urlencode({"id": saved["id"]})
    api(detail, 401)
    assert api(listing, token=google)[1] == []
    api(detail, 404, token=google)
    other, = api(detail, token=other_google)[1]
    assert other["layout"] == layout

    draft.update(saved, readers=[actor, other_actor])
    _, granted = api("layouts", token=admin, payload=draft)
    headers, rows = api(listing, token=google)
    assert headers["Cache-Control"] == "private, no-store"
    entry, = rows
    assert entry["id"] == saved["id"] and not entry["mine"]
    assert entry["readers"] is None and entry["reader"] is None and entry["layout"] is None
    headers, rows = api(detail, token=google)
    assert headers["Cache-Control"] == "private, no-store"
    entry, = rows
    assert entry["layout"] == layout and entry["revision"] == granted["revision"]
    assert entry["readers"] is None and entry["reader"] is None
    api("layouts?" + urlencode({"site": "other-site", "id": saved["id"]}), 404, token=google)
    api("layouts", 403, token=google, payload=dict(draft, revision=granted["revision"]))

    draft.update(granted, readers=[other_actor])
    api("layouts", token=admin, payload=draft)
    assert api(listing, token=google)[1] == []
    api(detail, 404, token=google)
    assert api("dashboard", token=google)[1]["actor"] == actor
    assert api("dashboard", token=other_google)[1]["actor"] == other_actor
    other, = api(detail, token=other_google)[1]
    assert other["layout"] == layout and other["readers"] is None
    print("PASS dashboard layout ACL with live Google + TOTP session and selective revocation")


def test(port, provider, tls_context, admin):
    def api(path, expected=200, payload=None, token=None, headers=None):
        return app(port, "/api/" + path, expected, payload, token, headers)

    def enroll(token):
        _, attempt = api("auth/totp/enroll", payload={}, token=token)
        _, result = api("auth/totp/confirm", token=token,
                        payload={"enrollment": attempt["enrollment"], "code": otp(attempt["secret"])})
        return result["recovery_codes"]

    def oidc(expected=303, wrong_browser=False, subject=SUBJECT):
        provider.subject = subject
        headers, _ = api("auth/google/start", 303)
        link = urlsplit(headers["Location"])
        assert link.scheme == "https" and link.hostname == "localhost" and link.port == provider.server_port
        state_cookie = headers["Set-Cookie"].split(";", 1)[0]
        upstream = http.client.HTTPSConnection("localhost", provider.server_port, context=tls_context, timeout=12)
        redirect, _ = request(upstream, link.path + "?" + link.query, 303)
        returned = urlsplit(redirect["Location"])
        assert returned.path == "/api/auth/google/callback" and returned.hostname == "monitor.test"
        path = returned.path + "?" + returned.query
        if wrong_browser:
            app(port, path, 401, headers={"Cookie": "__Host-hwmon-oidc=" + encoded(secrets.token_bytes(32))})
        done, _ = app(port, path, expected, headers={"Cookie": state_cookie})
        if expected != 303:
            assert not done.get_all("Set-Cookie")
            return None
        assert done["Location"] == "/#google-login"
        cookies = "; ".join(value.split(";", 1)[0] for value in done.get_all("Set-Cookie"))
        assert "__Host-hwmon-oidc=" in cookies and "__Host-hwmon-grant=" in cookies
        app(port, path, 401, headers={"Cookie": state_cookie})
        return {"Cookie": cookies, "Origin": ORIGIN}

    password = secrets.token_hex(24)
    primary = {"username": "hwadmin", "password": password}

    def switch(token, revision, google, totp, code=None):
        data = {"revision": revision, "google_oidc_enabled": google, "totp_enabled": totp, "password": password}
        if code:
            data["second_factor"] = code
        _, policy = api("auth-policy", payload=data, token=token)
        assert policy == {"revision": revision + 1, "google_oidc_enabled": google, "totp_enabled": totp}

    assert api("auth-policy", token=admin)[1] == {"revision": 1, "google_oidc_enabled": False, "totp_enabled": False}
    api("auth/google/start", 404)
    _, setup = api("local-admin", payload={**primary, "confirmation": password}, token=admin)
    local = setup["token"]
    local_codes = enroll(local)
    for subject in (SUBJECT, OTHER_SUBJECT):
        api("auth/google/identities", token=local,
            payload={"subject": subject, "role": "viewer", "enabled": True, "password": password})

    switch(local, 1, True, False)
    headers = oidc(wrong_browser=True)
    _, result = api("auth/google/finish", payload={}, headers=headers)
    google = result["token"]
    assert api("dashboard", token=google)[1]["actor"] == "google/" + SUBJECT
    google_codes = enroll(google)
    _, other = api("auth/google/finish", payload={}, headers=oidc(subject=OTHER_SUBJECT))
    other_codes = enroll(other["token"])
    provider.wrong_nonce = True
    oidc(401)
    provider.wrong_nonce = False

    _, refreshed = api("local-admin", payload=primary)
    switch(refreshed["token"], 2, False, True)
    api("dashboard", 401, token=google)
    api("auth/google/start", 404)
    api("local-admin", 428, payload=primary)
    _, verified = api("local-admin", payload={**primary, "second_factor": local_codes[0]})
    switch(verified["token"], 3, True, True, local_codes[1])

    headers = oidc()
    api("auth/google/finish", 428, payload={}, headers=headers)
    _, result = api("auth/google/finish", payload={"second_factor": google_codes[0]}, headers=headers)
    google_session = result["token"]
    assert api("dashboard", token=google_session)[1]["actor"] == "google/" + SUBJECT
    _, other = api("auth/google/finish", payload={"second_factor": other_codes[0]},
                   headers=oidc(subject=OTHER_SUBJECT))
    api("layouts?site=oidc-layout-lab", 401, token=admin)
    # Keep codes 2 and 3 unspent for the subsequent restore acceptance.
    _, owner = api("local-admin", payload={**primary, "second_factor": local_codes[4]})
    verify_layout_acl(api, owner["token"], google_session, other["token"])
    headers = oidc()
    api("auth/google/finish", 401, payload={"second_factor": google_codes[0]}, headers=headers)
    api("auth/google/finish", payload={"second_factor": google_codes[1]}, headers=headers)
    print("PASS networkless Google callback, PKCE, TLS token/JWKS, browser binding, replay and four toggle combinations")
    return primary, local_codes, google_session



@contextmanager
def running_server(binary, environment, port):
    with sp.Popen([binary], env=environment) as child:
        try:
            for _ in range(120):
                try:
                    app(port, "/healthz")
                    break
                except ConnectionRefusedError:
                    assert child.poll() is None, "acceptance server exited"
                    time.sleep(.1)
            else:
                raise RuntimeError("acceptance server did not become ready")
            yield
        finally:
            child.terminate()


def restore_authentication(binary, environment, port, root, primary, recovery, old_google):
    source = environment["DATABASE_URL"]
    restored = source.rsplit("/", 1)[0] + "/oidc_restore"
    dump = root / "auth.dump"

    def sql(database, statement):
        return sp.check_output(["psql", database, "-XAtq", "-v", "ON_ERROR_STOP=1", "-c", statement],
                               text=True).strip()

    policy = "SELECT revision, google_oidc_enabled, totp_enabled FROM authentication_policy"
    expected = "4|t|t"
    assert sql(source, policy) == expected
    sp.run(["pg_dump", "-Fc", "-f", dump, source], check=True)
    sql(source, "CREATE DATABASE oidc_restore")
    sp.run(["pg_restore", "--exit-on-error", "--single-transaction", "-d", restored, dump], check=True)
    assert sql(restored, policy) == expected
    for table in ("totp_factors", "totp_recovery_codes"):
        manifest = f"SELECT md5(string_agg(to_jsonb(r)::text, '' ORDER BY to_jsonb(r)::text)) FROM {table} r"
        assert sql(source, manifest) == sql(restored, manifest)
    assert int(sql(restored, "SELECT count(*) FROM google_oidc_sessions")) > 0
    sql(restored, """DELETE FROM directory_sessions; DELETE FROM google_oidc_sessions;
        DELETE FROM oidc_login_attempts; DELETE FROM google_oidc_grants; DELETE FROM totp_enrollment_requests""")

    changed = dict(environment, DATABASE_URL=restored)
    changed.pop("TOTP_STORAGE_KEY")
    with running_server(binary, changed, port):
        app(port, "/api/dashboard", 401, token=old_google)
        assert app(port, "/api/auth/options")[1] == {"totp_enabled": True}
        assert app(port, "/api/auth/google")[1] == {"enabled": False}
        app(port, "/api/local-admin", 401, payload={**primary, "second_factor": recovery[0]})
        _, login = app(port, "/api/local-admin", payload={**primary, "second_factor": recovery[2]})
        _, state = app(port, "/api/auth-policy", token=login["token"], payload={
            "revision": 4, "google_oidc_enabled": False, "totp_enabled": False,
            "password": primary["password"], "second_factor": recovery[3],
        })
        assert state == {"revision": 5, "google_oidc_enabled": False, "totp_enabled": False}
        app(port, "/api/dashboard", 401, token=login["token"])
        _, login = app(port, "/api/local-admin", payload=primary)
        assert app(port, "/api/dashboard", token=login["token"])[1]["actor"] == "local/hwadmin"
    assert sql(source, policy) == expected
    print("PASS isolated PostgreSQL restore, old-session cleanup, spent-code rejection and Admin recovery without the vault key")


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def main(binary):
    assert os.geteuid() != 0
    assert [line.split(":")[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:]] == ["lo"]
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        ca, ca_key, cert, key, csr, extensions, signer = (
            root / name for name in ("ca.crt", "ca.key", "tls.crt", "tls.key", "tls.csr", "tls.ext", "sign.key")
        )
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                "-subj", "/CN=HWMonitoring loopback test CA",
                "-addext", "basicConstraints=critical,CA:TRUE,pathlen:0",
                "-addext", "keyUsage=critical,keyCertSign,cRLSign",
                "-out", str(ca), "-keyout", str(ca_key))
        openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost",
                "-out", str(csr), "-keyout", str(key))
        extensions.write_text("basicConstraints=critical,CA:FALSE\n"
                              "keyUsage=critical,digitalSignature,keyEncipherment\n"
                              "extendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost\n")
        openssl("x509", "-req", "-in", str(csr), "-CA", str(ca), "-CAkey", str(ca_key),
                "-CAcreateserial", "-days", "1", "-extfile", str(extensions), "-out", str(cert))
        openssl("verify", "-CAfile", str(ca), "-verify_hostname", "localhost", str(cert))
        openssl("genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", str(signer))
        modulus = openssl("rsa", "-in", str(signer), "-noout", "-modulus").decode().strip().split("=")[1]
        with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Provider) as provider:
            provider.signer, provider.codes, provider.wrong_nonce = signer, {}, False
            provider.requests = []
            provider.jwk = {"kid": "synthetic-key", "kty": "RSA", "use": "sig", "alg": "RS256",
                            "n": encoded(bytes.fromhex(modulus)), "e": "AQAB"}
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.load_cert_chain(cert, key)
            provider.socket = tls.wrap_socket(provider.socket, server_side=True)
            threading.Thread(target=provider.serve_forever, daemon=True).start()
            db_port = free_port()
            app_port = free_port()
            while app_port == db_port:
                app_port = free_port()
            db = root / "db"
            sp.run(["initdb", "-D", db, "-A", "trust", "-U", "postgres"], check=True, stdout=sp.DEVNULL)
            ctl = ["pg_ctl", "-D", db, "-w", "-s"]
            sp.run(ctl + ["-l", root / "pg.log", "-o", f"-p {db_port} -k '' -h 127.0.0.1", "start"], check=True)
            try:
                admin = secrets.token_hex(24)
                env = dict(PATH=os.environ["PATH"], HOME=folder, POLL_ROLE="central",
                           ADMIN_TOKEN=admin, AGENT_TOKEN=secrets.token_hex(24),
                           BIND_ADDR=f"127.0.0.1:{app_port}",
                           DATABASE_URL=f"postgresql://postgres@127.0.0.1:{db_port}/postgres",
                           GOOGLE_OIDC_CLIENT_ID=CLIENT, GOOGLE_OIDC_CLIENT_SECRET=SECRET,
                           GOOGLE_OIDC_REDIRECT_URI=REDIRECT, SSL_CERT_FILE=str(ca),
                           GOOGLE_OIDC_STATE_KEY=encoded(secrets.token_bytes(32)),
                           TOTP_STORAGE_KEY=encoded(secrets.token_bytes(32)),
                           HWM_GOOGLE_OIDC_LOOPBACK_LAB=str(provider.server_port))
                with running_server(binary, env, app_port):
                    try:
                        client_tls = ssl.create_default_context(cafile=str(ca))
                        primary, codes, old_google = test(app_port, provider, client_tls, admin)
                    except Exception:
                        print("Synthetic provider requests:", provider.requests, flush=True)
                        raise
                restore_authentication(binary, env, app_port, root, primary, codes, old_google)
            finally:
                sp.run(ctl + ["-m", "fast", "stop"], check=True)
                provider.shutdown()


if __name__ == "__main__":
    main(sys.argv[1])
