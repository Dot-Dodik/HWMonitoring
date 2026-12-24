#!/usr/bin/env python3
"""Opt-in desktop agent wire probe for a disposable offline Linux container."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import zlib

WIRE = runpy.run_path(str(Path(__file__).with_name("test-cmkagent-wire.py")))
UUID = WIRE["UUID"]
OTHER_UUID = WIRE["OTHER_UUID"]
UNREGISTERED_UUID = "00000000-0000-4000-8000-000000000003"
MAX_BYTES = 2 * 1024 * 1024


def require_isolation():
    message = "Refusing to launch: require non-root, loopback-only, read-only container"
    if (sys.platform != "linux" or os.geteuid() == 0
            or not (os.statvfs("/").f_flag & os.ST_RDONLY)):
        raise SystemExit(message)
    try:
        interfaces = {name for _, name in socket.if_nameindex()}
    except OSError as error:
        raise SystemExit(message) from error
    if interfaces != {"lo"}:
        raise SystemExit(message)


def config(directory, port):
    # Enable only the synthetic host's agent status. Never import existing
    # registration, enable external push, ping, update or renewal.
    sections = (
        "uptime cpu_load cpu_util memory win_license hw_sw_inventory "
        "transport_status cpu_info fan_health battery_health ram_usage "
        "ram_health storage_usage storage_health network_info os_office_info remote_support"
    )
    return (
        f'[agent]\nhostname = "lab-node"\nport = {port}\n'
        '[network]\nallowed_servers = "127.0.0.1"\nallow_all_private = false\n'
        '[ping]\nenabled = false\n[push]\nenabled = false\n'
        '[update]\nenabled = false\nallow_restart = false\n'
        '[tls]\nmode = "required"\nauto_import_legacy = false\nauto_renew = false\n'
        f'[paths]\ndata_dir = "{directory}"\n[sections]\nagent_status = true\n'
        + "".join(f"{section} = false\n" for section in sections.split())
    )


def decode(frame):
    if frame[:3] != b"\x00\x00\x01" or len(frame) > MAX_BYTES:
        raise ValueError("unexpected wire frame")
    decoder = zlib.decompressobj()
    body = decoder.decompress(frame[3:], MAX_BYTES + 1)
    if len(body) > MAX_BYTES or not decoder.eof or decoder.unused_data:
        raise ValueError("invalid or oversized zlib frame")
    text = body.decode("utf-8")
    if (not text.startswith("<<<check_mk>>>\n")
            or "Hostname: lab-node" not in text.splitlines()
            or "<<<local:sep(0)>>>" not in text.splitlines()
            or not text.endswith("\n")):
        raise ValueError("unexpected host or local check payload")
    return text


def connect(port):
    raw = socket.create_connection(("127.0.0.1", port), timeout=3)
    try:
        if WIRE["recv_exact"](raw, 2) != b"16":
            raise ValueError("agent did not require TLS")
        return raw
    except BaseException:
        raw.close()
        raise


def receive(raw, ctx, sni):
    with ctx.wrap_socket(raw, server_hostname=sni, suppress_ragged_eofs=False) as tls:
        frame = bytearray()
        deadline = time.monotonic() + 8
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("payload deadline exceeded")
            tls.settimeout(min(remaining, 3))
            chunk = tls.recv(4096)
            if not chunk:
                return bytes(frame)
            frame.extend(chunk)
            if len(frame) > MAX_BYTES:
                raise ValueError("oversized compressed payload")


def self_test():
    sample = WIRE["BODY"]
    assert decode(b"\x00\x00\x01" + zlib.compress(sample)).encode() == sample
    bad = (
        b"\x00\x00\x02" + zlib.compress(sample),
        b"\x00\x00\x01" + zlib.compress(sample.replace(b"lab-node", b"other-node")),
        b"\x00\x00\x01" + zlib.compress(sample)[:-1],
        b"\x00\x00\x01" + zlib.compress(sample) + b"junk",
        b"\x00\x00\x01" + zlib.compress(b"x" * (MAX_BYTES + 1)),
    )
    for frame in bad:
        try:
            decode(frame)
        except ValueError:
            pass
        else:
            raise AssertionError("accepted invalid frame")
    assert 'auto_import_legacy = false' in config("/tmp/lab", 6556)
    print("PASS: binary probe self-test (synthetic only)")


def main():
    if sys.argv[1:] == ["--self-test"]:
        self_test()
        return
    require_isolation()
    if len(sys.argv) != 3:
        raise SystemExit("usage: test-cmkagent-binary.py BINARY EXPECTED_SHA256")
    binary = Path(sys.argv[1]).resolve(strict=True)
    with binary.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != sys.argv[2].lower():
        raise SystemExit("binary SHA-256 mismatch")
    os.umask(0o077)

    with tempfile.TemporaryDirectory(prefix="cmkagent-binary-") as temp:
        directory = Path(temp)
        WIRE["make_ca"](temp, "lab")
        WIRE["make_ca"](temp, "foreign")
        WIRE["make_ca"](temp, "second")
        WIRE["make_leaf"](temp, "agent", "lab", UUID, "serverAuth",
                          f"subjectAltName=DNS:{UUID}\n")
        WIRE["make_leaf"](temp, "poller", "lab", "lab-poller", "clientAuth")
        WIRE["make_leaf"](temp, "agent-second", "second", OTHER_UUID, "serverAuth",
                          f"subjectAltName=DNS:{OTHER_UUID}\n")
        WIRE["make_leaf"](temp, "poller-second", "second", "second-poller", "clientAuth")
        WIRE["make_leaf"](temp, "foreign-poller", "foreign", "lab-poller", "clientAuth")
        WIRE["make_leaf"](temp, "uuid-poller", "lab", OTHER_UUID, "clientAuth")
        def registration(uuid, leaf, ca):
            return {
                "uuid": uuid, "private_key": (directory / (leaf + ".key")).read_text(),
                "certificate": (directory / (leaf + ".crt")).read_text(),
                "root_cert": (directory / (ca + ".crt")).read_text(), "receiver_port": 8001,
            }

        registry = {"pull": {
            "127.0.0.1/lab": registration(UUID, "agent", "lab"),
            "127.0.0.1/second": registration(OTHER_UUID, "agent-second", "second"),
        }}
        (directory / "registered_connections.json").write_text(json.dumps(registry))
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        cfg = directory / "agent.toml"
        cfg.write_text(config(temp, port))
        context = WIRE["context"]
        good = context(temp, ssl.PROTOCOL_TLS_CLIENT, "poller")
        second = context(temp, ssl.PROTOCOL_TLS_CLIENT, "poller-second", "second")
        with (directory / "agent.log").open("wb") as log:
            process = subprocess.Popen(
                [str(binary), "run", "--config", str(cfg)], cwd=temp,
                stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                env={"PATH": "/usr/bin:/bin", "HOME": temp, "TMPDIR": temp},
            )
            try:
                deadline = time.monotonic() + 15
                while True:
                    if process.poll() is not None or time.monotonic() >= deadline:
                        raise RuntimeError("agent did not start")
                    try:
                        raw = connect(port)
                        break
                    except ConnectionRefusedError:
                        time.sleep(0.1)
                with raw:
                    decode(receive(raw, good, UUID))
                print("PASS: actual binary, UUID SNI, valid client, bounded zlib payload")

                cases = [
                    ("wrong SNI", good, UNREGISTERED_UUID),
                    ("wrong server CA", good, OTHER_UUID),
                    ("missing client certificate", context(temp, ssl.PROTOCOL_TLS_CLIENT), UUID),
                    ("foreign client CA", context(temp, ssl.PROTOCOL_TLS_CLIENT, "foreign-poller"), UUID),
                    ("UUID client CN", context(temp, ssl.PROTOCOL_TLS_CLIENT, "uuid-poller"), UUID),
                ]
                for label, ctx, sni in cases:
                    with connect(port) as raw:
                        try:
                            receive(raw, ctx, sni)
                        except ssl.SSLError:
                            print("PASS: rejected", label)
                        else:
                            raise AssertionError(f"accepted {label}")
                with connect(port) as raw:
                    decode(receive(raw, second, OTHER_UUID))
                print("PASS: second site, distinct UUID and CA")

                # The upstream trust store aggregates registered CAs. Record the
                # actual behavior, but never treat cross-site acceptance as a
                # security success or evidence of site isolation in HWMonitoring.
                cross_cases = [
                    ("second client -> first agent", "poller-second", "lab", UUID),
                    ("first client -> second agent", "poller", "second", OTHER_UUID),
                ]
                for label, leaf, ca, sni in cross_cases:
                    cross = context(temp, ssl.PROTOCOL_TLS_CLIENT, leaf, ca)
                    with connect(port) as raw:
                        try:
                            decode(receive(raw, cross, sni))
                        except ssl.SSLError:
                            print("OBSERVED: cross-site rejected:", label)
                        else:
                            print("OBSERVED: cross-site accepted:", label)
                for ctx, sni in ((good, UUID), (second, OTHER_UUID)):
                    with connect(port) as raw:
                        decode(receive(raw, ctx, sni))
                print("PASS: both authorized pulls after rejections; SHA256=" + digest)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=3)


if __name__ == "__main__":
    main()
