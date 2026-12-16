"""Unit tests for the log parser using artificial records only."""
import datetime as dt
import json
from pathlib import Path
import runpy
import tempfile
import unittest

verify = runpy.run_path("scripts/verify-endurance.py")["verify"]


def stamp(t):
    return dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat()


class Evidence(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "parser-fixture"
        self.rows = [dict(event="start", mode="24h", utc=stamp(0), hosts=10000,
                          interval=120, rounds=720)]
        self.rows.extend(dict(event="round", mode="24h", number=i, utc=stamp(i*120-1),
                              accepted=10000*i, elapsed=i*120-1, p95_ms=1, max_ms=2,
                              database_bytes=10) for i in range(1, 721))
        self.rows.append(dict(event="passed", mode="24h", hosts=10000, rounds=720,
                              utc=stamp(86401), seconds=86400, accepted=7200000))

    def check(self):
        self.path.write_text("".join(json.dumps(row)+"\n" for row in self.rows))
        return verify(self.path)

    def test_parser(self):
        self.assertEqual(self.check()["reports"], 7200000)

    def add_identity(self):
        for i, row in enumerate(self.rows):
            row["run_id"] = "a" * 32
            if i:
                row["verified_samples"] = min(i, 720) * 30000

    def test_mixed_runs_and_missing_measurements(self):
        self.add_identity()
        self.assertEqual(self.check()["verified_samples"], 21600000)
        for i, key, invalid in [(300, "run_id", "b"*32), (1, "verified_samples", 29999),
                                (-1, "verified_samples", 21600001), (0, "run_id", None)]:
            old = self.rows[i][key]
            self.rows[i][key] = invalid
            with self.assertRaises(ValueError):
                self.check()
            self.rows[i][key] = old
        del self.rows[719]["verified_samples"]
        with self.assertRaises(ValueError):
            self.check()

    def test_resource_evidence(self):
        import hashlib
        binary = self.path.with_name("fixture.bin")
        binary.write_bytes(b"synthetic-test")
        self.rows[0].update(server_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
                            metrics_per_host=3, batch=100)
        for row in self.rows[1:-1]:
            row.update(server_peak_kib=128, free_bytes=2**31)
        self.assertEqual(self.check()["server_peak_kib"], 128)
        with self.assertRaises(ValueError):
            verify(self.path, binary)
        self.add_identity()
        self.check()
        self.assertTrue(verify(self.path, binary)["binary_checked"])
        binary.write_bytes(b"other")
        with self.assertRaises(ValueError):
            verify(self.path, binary)
        self.rows[5]["free_bytes"] = 10
        with self.assertRaises(ValueError):
            self.check()
        self.rows[5]["free_bytes"] = 2**31
        self.rows[5]["server_peak_kib"] = 64
        with self.assertRaises(ValueError):
            self.check()

    def test_rejections(self):
        for index, changes in [(0, dict(mode="smoke")), (5, dict(number=4)),
                               (8, dict(p95_ms=True)), (9, dict(database_bytes=float("inf"))),
                               (-2, dict(elapsed=86402, utc=stamp(86402))),
                               (10, dict(elapsed=0)), (50, dict(accepted=1)),
                               (-1, dict(seconds=86399)), (-1, dict(event="start"))]:
            original = self.rows[index]
            self.rows[index] = dict(original, **changes)
            with self.assertRaises(ValueError):
                self.check()
            self.rows[index] = original
        self.rows.pop()
        with self.assertRaises(ValueError):
            self.check()


if __name__ == "__main__":
    unittest.main()
