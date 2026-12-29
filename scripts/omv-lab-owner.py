#!/usr/bin/env python3
"""Fail closed before touching a fixed-name, disposable Compose lab."""
import json
import os
from pathlib import Path
import re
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


def owner():
    env = Path(".env")
    if env.is_symlink() or not env.is_file() or env.stat().st_mode & 0o077:
        raise SystemExit("Gunakan .env lab privat yang dibuat oleh init.")
    matches = [line.partition("=")[2] for line in env.read_text().splitlines()
               if line.partition("=")[0] == "LAB_OWNER"]
    if len(matches) != 1 or not re.fullmatch(r"[0-9a-f]{32}", matches[0]):
        raise SystemExit("Identitas lab tidak valid; jangan adopsi volume lab lama.")
    return matches[0]


def guard(identity):
    if os.environ.get("DOCKER_HOST") or os.environ.get("DOCKER_CONTEXT"):
        raise SystemExit("Override Docker daemon tidak diizinkan untuk lab.")
    if not docker("context", "inspect", "--format",
                  "{{.Endpoints.docker.Host}}").startswith("unix:///"):
        raise SystemExit("Docker lab harus memakai socket Unix lokal.")

    kinds = {
        "container": (["-a"], "{{.ID}}\t{{.Names}}", "{{json .Config.Labels}}",
                      {f"{PROJECT}-{s}-1" for s in ("db", "server", "gateway")}),
        "network": ([], "{{.ID}}\t{{.Name}}", "{{json .Labels}}",
                    {f"{PROJECT}_{s}" for s in ("backend", "frontend")}),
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
            if not object_id or name not in names or name in seen or identity is None:
                raise SystemExit(f"Konflik resource Docker lab ({kind}); operasi dibatalkan.")
            seen.add(name)
            labels = json.loads(docker(kind, "inspect", "--format", label_fmt, object_id)) or {}
            if labels.get(PROJECT_LABEL) != PROJECT or labels.get(LABEL) != identity:
                raise SystemExit(f"Resource Docker lab bukan milik checkout ini ({kind}).")


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("new", "existing"):
        raise SystemExit("usage: omv-lab-owner.py new|existing")
    guard(None if sys.argv[1] == "new" else owner())
