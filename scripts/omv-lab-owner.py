#!/usr/bin/env python3
"""Fail closed before touching a fixed-name, disposable Compose lab."""
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys

PROJECT = "hwmon-v20-lab"
LABEL = "org.hwmonitoring.lab.owner"
PROJECT_LABEL = "com.docker.compose.project"


def docker(*args):
    # Do not print raw daemon output or environment on a failure.
    try:
        return subprocess.run(
            ["docker", *args], check=True, capture_output=True, text=True, timeout=30
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise SystemExit("Tidak dapat memeriksa Docker lab; operasi dibatalkan.") from exc


def local_ip(value):
    try:
        ip = ipaddress.IPv4Address(value)
    except ipaddress.AddressValueError:
        raise SystemExit("IPv4 lab tidak valid.") from None
    if str(ip) != value or not any(ip in ipaddress.ip_network(net) for net in
           ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise SystemExit("Gunakan IPv4 privat atau loopback milik mesin lab.")
    # Bind without listening or sending traffic. Reject a remote private IP
    # before any Compose command or request to the gateway.
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind((value, 0))
    except OSError:
        raise SystemExit("IPv4 tidak dapat di-bind pada mesin lab.") from None


def owner(revision):
    env = Path(".env")
    if (env.is_symlink() or not env.is_file() or env.stat().st_mode & 0o077
            or env.stat().st_size > 4096):
        raise SystemExit("Gunakan .env lab privat yang dibuat oleh init.")
    patterns = {
        "LAB_IP": r"[0-9.]{7,15}",
        "LAB_REV": r"[0-9a-f]{12}",
        "LAB_OWNER": r"[0-9a-f]{32}",
        "ADMIN_TOKEN": r"[0-9a-f]{64}",
        "AGENT_TOKEN": r"[0-9a-f]{64}",
        "DB_PASSWORD": r"[0-9a-f]{64}",
        "TOTP_STORAGE_KEY": r"[A-Za-z0-9_-]{43}",
    }
    values = {}
    for line in env.read_text().splitlines():
        key, sep, value = line.partition("=")
        if (not sep or key not in patterns or key in values
                or not re.fullmatch(patterns[key], value)):
            raise SystemExit("Format .env lab tidak valid; operasi dibatalkan.")
        values[key] = value
    if (values.keys() != patterns.keys() or values["LAB_REV"] != revision
            or len({values[key] for key in ("ADMIN_TOKEN", "AGENT_TOKEN", "DB_PASSWORD")}) != 3):
        raise SystemExit("Identitas, revisi, atau konfigurasi lab tidak valid.")
    local_ip(values["LAB_IP"])
    return values["LAB_OWNER"]


def guard(identity, *, pull_lan=False):
    if os.environ.get("DOCKER_HOST") or os.environ.get("DOCKER_CONTEXT"):
        raise SystemExit("Override Docker daemon tidak diizinkan untuk lab.")
    if not docker("context", "inspect", "--format",
                  "{{.Endpoints.docker.Host}}").startswith("unix:///"):
        raise SystemExit("Docker lab harus memakai socket Unix lokal.")

    # Reserve the exact network name even when Docker has no project label.
    pull_name = f"{PROJECT}_pull_lan"
    kinds = {
        "container": (["-a"], "{{.ID}}\t{{.Names}}", "{{json .Config.Labels}}",
                      {f"{PROJECT}-{s}-1" for s in ("db", "server", "gateway")}),
        "network": ([], "{{.ID}}\t{{.Name}}", "{{json .Labels}}",
                    {f"{PROJECT}_backend", f"{PROJECT}_frontend", pull_name}),
        "volume": ([], "{{.Name}}\t{{.Name}}", "{{json .Labels}}",
                   {f"{PROJECT}_{s}" for s in ("pgdata", "tlsdata", "tlsconfig")}),
    }
    for kind, (options, fmt, label_fmt, names) in kinds.items():
        args = [kind, "ls", *options, "--format", fmt]
        all_rows = docker(*args).splitlines()
        project_rows = docker(
            *args, "--filter", f"label={PROJECT_LABEL}={PROJECT}"
        ).splitlines()
        candidates = {tuple(row.split("\t")) for row in all_rows
                      if row.split("\t")[-1] in names}
        candidates.update(tuple(row.split("\t")) for row in project_rows)
        seen = set()
        for object_id, name in sorted(candidates):
            if kind == "network" and name == pull_name and not pull_lan:
                raise SystemExit("Jaringan Pull LAN memerlukan pemeriksaan existing-pull.")
            if not object_id or name not in names or name in seen or identity is None:
                raise SystemExit(f"Konflik resource Docker lab ({kind}); operasi dibatalkan.")
            seen.add(name)
            labels = json.loads(docker(kind, "inspect", "--format", label_fmt, object_id)) or {}
            if labels.get(PROJECT_LABEL) != PROJECT or labels.get(LABEL) != identity:
                raise SystemExit(f"Resource Docker lab bukan milik checkout ini ({kind}).")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("new", "existing", "existing-pull"):
        raise SystemExit("usage: omv-lab-owner.py new IP|existing REV|existing-pull REV")
    if sys.argv[1] == "new":
        local_ip(sys.argv[2])
        guard(None)
    else:
        guard(owner(sys.argv[2]), pull_lan=sys.argv[1] == "existing-pull")
