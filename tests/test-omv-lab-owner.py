#!/usr/bin/env python3
"""Unit tests for Docker metadata classification, no daemon required."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch
import json
import tempfile
import os

spec = importlib.util.spec_from_file_location(
    "guard", Path(__file__).resolve().parents[1] / "scripts/omv-lab-owner.py"
)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)


class Ownership(unittest.TestCase):
    def verify(self, identity, objects=(), host="unix:///var/run/docker.sock"):
        handles = []
        def docker(*args):
            if args[:2] == ("context", "inspect"):
                return host
            kind, verb = args[:2]
            rows = [row for row in objects if row[0] == kind]
            if verb == "ls":
                if "--filter" in args:
                    rows = [row for row in rows
                            if row[3].get(guard.PROJECT_LABEL) == guard.PROJECT]
                return "\n".join(f"{row[1]}\t{row[2]}" for row in rows)
            self.assertEqual(verb, "inspect")
            handles.append(args[-1])
            return json.dumps(next(row[3] for row in rows if row[1] == args[-1]))
        with patch.object(guard, "docker", docker), patch.dict("os.environ", {}, clear=True):
            guard.guard(identity)
        return handles

    def labels(self, owner="ours"):
        return {guard.PROJECT_LABEL: guard.PROJECT, guard.LABEL: owner}

    def test_empty_or_unrelated(self):
        self.assertEqual(self.verify(None, [("volume", "unrelated", "unrelated", {})]), [])

    def test_own_detached_volume_and_container(self):
        p = guard.PROJECT
        self.assertEqual(self.verify("ours", [
            ("container", "abc", f"{p}-server-1", self.labels()),
            ("volume", f"{p}_pgdata", f"{p}_pgdata", self.labels()),
        ]), ["abc", f"{p}_pgdata"])

    def test_foreign_exact_name(self):
        p = guard.PROJECT
        for labels in ({}, self.labels("other"), {guard.LABEL: "ours"}):
            with self.subTest(labels=labels), self.assertRaises(SystemExit):
                self.verify("ours", [("volume", f"{p}_pgdata", f"{p}_pgdata", labels)])

    def test_init_never_adopts(self):
        with self.assertRaises(SystemExit):
            self.verify(None, [("network", "abc", f"{guard.PROJECT}_backend", self.labels())])

    def test_extra_project_container(self):
        with self.assertRaises(SystemExit):
            self.verify("ours", [("container", "abc", "unexpected", self.labels())])

    def test_duplicate_network_name(self):
        name = f"{guard.PROJECT}_backend"
        with self.assertRaises(SystemExit):
            self.verify("ours", [
                ("network", "abc", name, self.labels()),
                ("network", "def", name, self.labels())
            ])

    def test_override_rejected_before_docker(self):
        with patch.dict("os.environ", {"DOCKER_HOST": "tcp://127.0.0.1:2375"}, clear=True), \
                patch.object(guard, "docker") as call, self.assertRaises(SystemExit):
            guard.guard(None)
        call.assert_not_called()

    def test_owner_file_rejects_legacy_duplicate_and_public(self):
        original = Path.cwd()
        with tempfile.TemporaryDirectory() as folder:
            try:
                os.chdir(folder)
                env = Path(".env")
                marker = "a" * 32
                for content, mode in (("LAB_REV=abc\n", 0o600),
                        ("LAB_OWNER=" + marker + "\n", 0o644),
                        (("LAB_OWNER=" + marker + "\n") * 2, 0o600)):
                    env.write_text(content)
                    env.chmod(mode)
                    with self.assertRaises(SystemExit):
                        guard.owner()
                env.write_text("LAB_OWNER=" + marker + "\n")
                env.chmod(0o600)
                self.assertEqual(guard.owner(), marker)
            finally:
                os.chdir(original)

    def test_remote_daemon(self):
        with self.assertRaises(SystemExit):
            self.verify(None, host="tcp://127.0.0.1:2375")

if __name__ == "__main__":
    unittest.main()
