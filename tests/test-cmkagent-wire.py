#!/usr/bin/env python3
"""Synthetic cmkagent wire contract, no network or production credentials."""
import concurrent.futures
import socket
import ssl
import subprocess
import tempfile
import zlib
from pathlib import Path

UUID = "00000000-0000-4000-8000-000000000001"
OTHER_UUID = "00000000-0000-4000-8000-000000000002"
BODY = b'<<<check_mk>>>\nHostname: lab-node\n<<<local:sep(0)>>>\n0 "CPU" - OK\n'


def openssl(directory, *args):
    subprocess.run(
        ["openssl", *args], cwd=directory, check=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=20,
    )


def make_ca(directory, name):
    openssl(directory, "req", "-x509", "-newkey", "ec",
            "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
            "-subj", f"/CN={name}", "-days", "1",
            "-addext", "basicConstraints=critical,CA:TRUE",
            "-keyout", name + ".key", "-out", name + ".crt")


def make_leaf(directory, name, ca, cn, usage, san=""):
    openssl(directory, "req", "-new", "-newkey", "ec",
            "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
            "-subj", f"/CN={cn}", "-keyout", name + ".key",
            "-out", name + ".csr")
    ext = Path(directory, name + ".ext")
    ext.write_text("basicConstraints=critical,CA:FALSE\n"
                   "keyUsage=critical,digitalSignature\n"
                   f"extendedKeyUsage={usage}\n"
                   "authorityKeyIdentifier=keyid\n" + san, encoding="ascii")
    openssl(directory, "x509", "-req", "-in", name + ".csr",
            "-CA", ca + ".crt", "-CAkey", ca + ".key", "-CAcreateserial",
            "-days", "1", "-extfile", ext.name, "-out", name + ".crt")


def context(directory, role, leaf=None, ca="lab"):
    ctx = ssl.SSLContext(role)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.load_verify_locations(cafile=str(Path(directory, ca + ".crt")))
    if leaf:
        ctx.load_cert_chain(str(Path(directory, leaf + ".crt")),
                            str(Path(directory, leaf + ".key")))
    return ctx


def recv_exact(sock, size):
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise EOFError("truncated wire prefix")
        data.extend(chunk)
    return bytes(data)


def exchange(server_ctx, client_ctx, sni):
    # A local socket pair cannot reach an actual endpoint. TLS operates on the
    # same byte stream as a TCP connection without opening a listener.
    left, right = socket.socketpair()
    with left, right, concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        left.settimeout(3)
        right.settimeout(3)

        def agent():
            with left:
                left.sendall(b"1")
                left.sendall(b"6")
                with server_ctx.wrap_socket(left, server_side=True) as channel:
                    channel.sendall(b"\x00\x00\x01" + zlib.compress(BODY))
                    channel.unwrap().close()

        future = pool.submit(agent)
        try:
            assert recv_exact(right, 2) == b"16"
            with client_ctx.wrap_socket(right, server_hostname=sni) as channel:
                received = bytearray()
                while chunk := channel.recv(4096):
                    received.extend(chunk)
                channel.unwrap().close()
            future.result(timeout=5)
            return bytes(received)
        finally:
            right.close()


def main():
    with tempfile.TemporaryDirectory(prefix="cmkagent-wire-") as directory:
        make_ca(directory, "lab")
        make_ca(directory, "foreign")
        make_leaf(directory, "agent", "lab", UUID, "serverAuth",
                  f"subjectAltName=DNS:{UUID}\n")
        make_leaf(directory, "poller", "lab", "lab-poller", "clientAuth")
        make_leaf(directory, "wrong-poller", "foreign", "lab-poller", "clientAuth")
        server = context(directory, ssl.PROTOCOL_TLS_SERVER, "agent")
        client = context(directory, ssl.PROTOCOL_TLS_CLIENT, "poller")

        def select_uuid(_connection, name, _context):
            if name != UUID:
                return ssl.ALERT_DESCRIPTION_UNRECOGNIZED_NAME
            return None

        server.set_servername_callback(select_uuid)
        frame = exchange(server, client, UUID)
        assert frame[:3] == b"\x00\x00\x01"
        decoder = zlib.decompressobj()
        decoded = decoder.decompress(frame[3:], 2 * 1024 * 1024 + 1)
        assert decoded == BODY and decoder.eof and not decoder.unused_data
        print("PASS: prefix, UUID SNI, mutual TLS and zlib frame")

        cases = [
            ("wrong SNI", client, OTHER_UUID),
            ("missing client certificate", context(directory, ssl.PROTOCOL_TLS_CLIENT), UUID),
            ("foreign client CA", context(directory, ssl.PROTOCOL_TLS_CLIENT, "wrong-poller"), UUID),
            ("foreign server CA", context(directory, ssl.PROTOCOL_TLS_CLIENT, "poller", "foreign"), UUID),
        ]
        for label, ctx, sni in cases:
            try:
                exchange(server, ctx, sni)
            except ssl.SSLError:
                print("PASS: rejected", label)
            else:
                raise AssertionError(f"accepted {label}")


if __name__ == "__main__":
    main()
