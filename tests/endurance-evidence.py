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
        result = self.check()
        self.assertEqual(result["reports"], 7200000)
        self.assertEqual(result["mode"], "24h")
        self.assertTrue(result["endurance_24h"])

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

    def test_running_binary_evidence(self):
        import hashlib
        binary = self.path.with_name("fixture.bin")
        binary.write_bytes(b"parser fixture only")
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        self.add_identity()
        self.rows[0].update(server_sha256=digest, metrics_per_host=3, batch=100)
        for row in self.rows[1:-1]:
            row.update(server_peak_kib=128, free_bytes=2**31)
        # Older logs remain readable, but do not assert a live executable identity.
        self.assertFalse(self.check()["runtime_identity_recorded"])
        self.rows[0].update(binary_identity="proc-exe-v1", running_server_sha256=digest)
        self.rows[-1]["running_server_sha256"] = digest
        self.assertTrue(self.check()["runtime_identity_recorded"])
        self.assertTrue(verify(self.path, binary)["binary_checked"])
        for index, key in ((0, "binary_identity"), (0, "running_server_sha256"),
                           (-1, "running_server_sha256")):
            with self.subTest(index=index, key=key):
                valid = self.rows[index].pop(key)
                with self.assertRaises(ValueError):
                    self.check()
                self.rows[index][key] = "wrong"
                with self.assertRaises(ValueError):
                    self.check()
                self.rows[index][key] = valid

    @unittest.skipUnless(Path("/proc/self/exe").exists(), "Linux process executable required")
    def test_running_binary_identity(self):
        import hashlib
        import sys
        sys.path.insert(0, str(Path("scripts").resolve()))
        try:
            from endurance import binary_signature, check_binary_identity, running_digest
        finally:
            sys.path.pop(0)
        expected = Path(sys.executable).resolve()
        running = Path("/proc/self/exe")
        signature = binary_signature(expected)
        self.assertEqual(running_digest(expected, running, signature),
                         hashlib.sha256(expected.read_bytes()).hexdigest())
        other = self.path.with_name("different")
        other.write_bytes(b"not the running executable")
        with self.assertRaises(RuntimeError):
            check_binary_identity(other, running, signature)
        # Replacing even an identical file at the original path changes the inode.
        copy = self.path.with_name("copy")
        copy.write_bytes(expected.read_bytes())
        with self.assertRaises(RuntimeError):
            running_digest(copy, running, binary_signature(copy))

    def add_probes(self):
        self.add_identity()
        self.rows[0].update(visibility_probe="cpu-v1", server_sha256="f"*64, metrics_per_host=3, batch=100)
        for i, row in enumerate(self.rows[1:-1], 1):
            read = i if i < 720 else 30000
            row.update(server_peak_kib=128, free_bytes=2**31,
                       probe=dict(host=10000-i, ingest_ms=1, search_ms=read, visible_ms=read+1))

    def test_tail_latency_and_resident_memory(self):
        self.add_probes()
        self.assertIsNone(self.check()["worst_round_p99_ms"])
        self.rows[0]["telemetry"] = "p99-rss-v1"
        for i, row in enumerate(self.rows[1:-1], 1):
            row.update(p99_ms=1.5 if i <= 684 else 2, server_rss_kib=100 if i == 1 else 80)
        result = self.check()
        self.assertEqual(result["round_p99_percentile95_ms"], 1.5)
        self.assertEqual(result["worst_round_p99_ms"], 2)
        self.assertEqual(result["server_rss_first_kib"], 100)
        self.assertEqual(result["server_rss_last_kib"], 80)
        self.assertEqual(result["server_rss_max_sample_kib"], 100)
        for key, value in [("p99_ms", True), ("p99_ms", .9), ("p99_ms", 3),
                           ("p99_ms", float("nan")), ("server_rss_kib", 129),
                           ("server_rss_kib", False), ("server_rss_kib", 0)]:
            with self.subTest(key=key, value=value):
                original = self.rows[400][key]
                self.rows[400][key] = value
                with self.assertRaises(ValueError):
                    self.check()
                self.rows[400][key] = original
        del self.rows[400]["p99_ms"]
        with self.assertRaises(ValueError):
            self.check()
        del self.rows[0]["telemetry"]
        with self.assertRaises(ValueError):
            self.check()

    def test_observed_peak_preserves_raw_hwm_regression(self):
        self.add_probes()
        self.rows[0].update(telemetry="p99-rss-v1", memory_telemetry="observed-peak-v1")
        for row in self.rows[1:-1]:
            row.update(p99_ms=1.5, server_kernel_hwm_kib=120, server_rss_kib=115, server_peak_kib=120)
        # HWM and RSS can both decrease slightly in actual procfs reads.
        self.rows[2].update(server_kernel_hwm_kib=119, server_rss_kib=119)
        # RSS can exceed raw HWM because the values are approximate.
        self.rows[3].update(server_kernel_hwm_kib=119, server_rss_kib=120)
        result = self.check()
        self.assertTrue(result["server_observed_peak_checked"])
        self.assertEqual(result["server_peak_kib"], 120)
        self.assertEqual(result["server_kernel_hwm_decrease_rounds"], 1)
        for index, key, bad in [(2, "server_peak_kib", 119), (2, "server_peak_kib", 121),
                                (2, "server_kernel_hwm_kib", True), (2, "server_kernel_hwm_kib", None),
                                (2, "server_rss_kib", 121), (0, "memory_telemetry", "wrong")]:
            old = self.rows[index][key]
            self.rows[index][key] = bad
            with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                self.check()
            self.rows[index][key] = old

    def test_observed_peak_producer(self):
        import sys
        sys.path.insert(0, str(Path("scripts").resolve()))
        try:
            from endurance import server_memory
        finally:
            sys.path.pop(0)
        status = self.path.with_name("status")
        status.write_text("VmHWM: 9972 kB\nVmRSS: 9972 kB\n")
        first = server_memory(status, 0)
        status.write_text("VmHWM: 9960 kB\nVmRSS: 9960 kB\n")
        second = server_memory(status, first["server_peak_kib"])
        self.assertEqual(second, dict(server_kernel_hwm_kib=9960, server_rss_kib=9960,
                                     server_peak_kib=9972))
        status.write_text("VmHWM: 9960 kB\nVmRSS: 9980 kB\n")
        self.assertEqual(server_memory(status, 9972)["server_peak_kib"], 9980)
        status.write_text("VmHWM: 0 kB\nVmRSS: 9960 kB\n")
        with self.assertRaises(RuntimeError):
            server_memory(status, 9972)

    def test_lab_resource_evidence(self):
        self.add_probes()
        self.rows[0]["telemetry"] = "p99-rss-v1"
        for row in self.rows[1:-1]:
            row.update(p99_ms=1.5, server_rss_kib=80)
        self.assertFalse(self.check()["lab_telemetry_recorded"])
        self.rows[0].update(lab_telemetry="postgres-rss-v1", runner_logical_cpus=4)
        for i, row in enumerate(self.rows[1:-1], 1):
            row.update(postgres_backend_rss_kib_sum=1000+i, postgres_backends_sampled=3,
                       postgres_backends_observed=4 if i == 1 else 3,
                       runner_ram_kib=8192, runner_available_kib=4096-i)
        result = self.check()
        self.assertTrue(result["lab_telemetry_recorded"])
        self.assertEqual(result["runner_logical_cpus"], 4)
        self.assertEqual(result["runner_available_min_kib"], 3376)
        self.assertEqual(result["postgres_backend_rss_max_sample_kib_sum"], 1720)
        self.assertEqual(result["postgres_partial_sample_rounds"], 1)
        for key, value in [("postgres_backends_sampled", 0), ("postgres_backends_sampled", 5),
                           ("postgres_backend_rss_kib_sum", -1), ("runner_ram_kib", True),
                           ("runner_available_kib", 8193), ("runner_available_kib", -1)]:
            with self.subTest(key=key):
                old = self.rows[10][key]
                self.rows[10][key] = value
                with self.assertRaises(ValueError):
                    self.check()
                self.rows[10][key] = old
        del self.rows[10]["postgres_backends_observed"]
        with self.assertRaises(ValueError):
            self.check()
        del self.rows[0]["lab_telemetry"]
        with self.assertRaises(ValueError):
            self.check()

    def test_smoke_is_explicit_and_not_endurance(self):
        import hashlib
        binary = self.path.with_name("smoke-binary")
        binary.write_bytes(b"synthetic parser fixture")
        digest = hashlib.sha256(binary.read_bytes()).hexdigest()
        # Current smoke fixtures have exactly three rounds and both binary digests.
        self.rows = self.rows[:4] + [self.rows[-1]]
        self.rows[0].update(mode="smoke", hosts=100, interval=4, rounds=3,
                            run_id="a"*32, server_sha256=digest, metrics_per_host=3,
                            batch=100, binary_identity="proc-exe-v1", running_server_sha256=digest,
                            visibility_probe="cpu-v1", telemetry="p99-rss-v1",
                            lab_telemetry="postgres-rss-v1", runner_logical_cpus=4,
                            cpu_telemetry="proc-cpu-v1", cpu_ticks_per_second=100,
                            final_inventory="retained-series-v2")
        for i, row in enumerate(self.rows[1:-1], 1):
            elapsed = (i-1)*4 + .5
            row.update(mode="smoke", run_id="a"*32, verified_samples=300*i,
                       accepted=100*i, elapsed=elapsed, utc=stamp(elapsed),
                       probe=dict(host=100-i, ingest_ms=1, search_ms=i, visible_ms=i+1),
                       p95_ms=1, p99_ms=1.5, server_peak_kib=128, server_rss_kib=80,
                       free_bytes=2**31, postgres_backend_rss_kib_sum=1500,
                       postgres_backends_sampled=3, postgres_backends_observed=3,
                       runner_ram_kib=8192, runner_available_kib=4096)
        self.rows[-1].update(mode="smoke", hosts=100, rounds=3, run_id="a"*32,
                             accepted=300, verified_samples=900, seconds=12, utc=stamp(12.1),
                             running_server_sha256=digest, audit_seconds=0.01,
                             final_inventory=dict(checks=300, hosts=100, active_checks=300,
                                                  samples=900, min_samples_per_check=3,
                                                  max_samples_per_check=3, raw_samples=900,
                                                  rollup_observations=0))
        for i, row in enumerate(self.rows):
            row.update(runner_cpu_total_ticks=1000+100*i, runner_cpu_busy_ticks=200+25*i,
                       server_cpu_ticks=10+i, server_start_ticks=42)

        def smoke_check():
            self.path.write_text("".join(json.dumps(row)+"\n" for row in self.rows))
            return verify(self.path, binary, smoke=True)

        result = smoke_check()
        self.assertEqual(result["mode"], "smoke")
        self.assertFalse(result["endurance_24h"])
        self.assertEqual((result["hosts"], result["rounds"], result["reports"],
                          result["verified_samples"]), (100, 3, 300, 900))
        self.assertTrue(result["binary_checked"])
        self.assertTrue(result["cpu_telemetry_recorded"])
        self.assertTrue(result["final_inventory_checked"])
        self.assertTrue(result["retention_accounted"])
        self.assertEqual(result["probe_to_dashboard_p95_ms"], 4)
        with self.assertRaises(ValueError):
            verify(self.path, binary)
        with self.assertRaises(ValueError):
            verify(self.path, smoke=True)
        for index, key, bad in [(1, "mode", "24h"), (2, "accepted", 100),
                                (2, "elapsed", 1), (2, "utc", stamp(.4)), (2, "verified_samples", 601),
                                (-1, "seconds", 11), (-1, "running_server_sha256", "x"*64)]:
            old = self.rows[index][key]
            self.rows[index][key] = bad
            with self.subTest(key=key), self.assertRaises(ValueError):
                smoke_check()
            self.rows[index][key] = old
        binary.write_bytes(b"wrong binary")
        with self.assertRaises(ValueError):
            smoke_check()
        binary.write_bytes(b"synthetic parser fixture")
        del self.rows[0]["cpu_telemetry"]
        with self.assertRaises(ValueError):
            smoke_check()

    def test_final_inventory_evidence(self):
        self.assertFalse(self.check()["final_inventory_checked"])
        self.rows[0]["final_inventory"] = "raw-series-v1"
        expected = dict(checks=30000, hosts=10000, active_checks=30000, samples=21600000,
                        min_samples_per_check=720, max_samples_per_check=720)
        self.rows[-1].update(final_inventory=dict(expected), audit_seconds=109, utc=stamp(86510))
        result = self.check()
        self.assertTrue(result["final_inventory_checked"])
        self.assertFalse(result["retention_accounted"])
        self.assertEqual(result["final_inventory"]["samples"], 21600000)
        self.assertEqual(result["audit_seconds"], 109)
        for key, invalid in [("checks", 30001), ("hosts", True), ("active_checks", 29999),
                             ("samples", 21599999), ("min_samples_per_check", 719),
                             ("max_samples_per_check", 721)]:
            with self.subTest(key=key):
                self.rows[-1]["final_inventory"][key] = invalid
                with self.assertRaises(ValueError):
                    self.check()
                self.rows[-1]["final_inventory"][key] = expected[key]
        for bad in [-1, 126, True, float("nan"), 0]:
            self.rows[-1]["audit_seconds"] = bad
            with self.assertRaises(ValueError):
                self.check()
        self.rows[-1]["audit_seconds"] = 109
        self.rows[1]["final_inventory"] = expected
        with self.assertRaises(ValueError):
            self.check()
        del self.rows[1]["final_inventory"]
        del self.rows[-1]["final_inventory"]
        with self.assertRaises(ValueError):
            self.check()

    def test_retention_aware_inventory(self):
        self.rows[0]["final_inventory"] = "retained-series-v2"
        inventory = dict(checks=30000, hosts=10000, active_checks=30000, samples=21600000,
                         min_samples_per_check=720, max_samples_per_check=720,
                         raw_samples=21570000, rollup_observations=30000)
        self.rows[-1].update(final_inventory=inventory, audit_seconds=1, utc=stamp(86402))
        self.assertTrue(self.check()["retention_accounted"])
        for key, bad in [("raw_samples", 21570001), ("raw_samples", -1),
                         ("rollup_observations", False), ("rollup_observations", 29999)]:
            with self.subTest(key=key):
                old = inventory[key]
                inventory[key] = bad
                with self.assertRaises(ValueError):
                    self.check()
                inventory[key] = old
        del inventory["raw_samples"]
        with self.assertRaises(ValueError):
            self.check()

    def test_final_inventory_sampler(self):
        import sys
        sys.path.insert(0, str(Path("scripts").resolve()))
        try:
            from endurance import final_inventory
        finally:
            sys.path.pop(0)
        def sql(query):
            self.assertIn("SET statement_timeout = '120s'", query)
            self.assertIn("FULL JOIN per_check", query)
            self.assertIn("sum(observations)", query)
            return "300|100|300|900|3|3|600|300"

        self.assertEqual(final_inventory(sql, 100, 3)["samples"], 900)
        for invalid in ["300|100|300|899|2|3|599|300", "300|100|299|900|3|3|600|300",
                        "300|100|300|900|2|4|600|300", "300|100|300|900|3|3|600|301",
                        "300|100|300|900|3|3", "bad", ""]:
            with self.subTest(invalid=invalid), self.assertRaises(RuntimeError):
                final_inventory(lambda _: invalid, 100, 3)

    def test_cpu_telemetry(self):
        self.add_probes()
        self.rows[0].update(telemetry="p99-rss-v1", lab_telemetry="postgres-rss-v1",
                            runner_logical_cpus=4)
        for row in self.rows[1:-1]:
            row.update(p99_ms=1.5, server_rss_kib=80,
                       postgres_backend_rss_kib_sum=1500, postgres_backends_sampled=3,
                       postgres_backends_observed=3, runner_ram_kib=8192, runner_available_kib=4096)
        self.assertFalse(self.check()["cpu_telemetry_recorded"])
        self.rows[0].update(cpu_telemetry="proc-cpu-v1", cpu_ticks_per_second=100)
        for i, row in enumerate(self.rows):
            # Artificial cumulative counters, not an actual endurance run.
            row.update(runner_cpu_total_ticks=1000+48000*i, runner_cpu_busy_ticks=200+12000*i,
                       server_cpu_ticks=100+2400*i, server_start_ticks=123)
        result = self.check()
        self.assertTrue(result["cpu_telemetry_recorded"])
        self.assertEqual(result["runner_cpu_busy_pct"], 25)
        self.assertEqual(result["runner_cpu_max_interval_busy_pct"], 25)
        self.assertAlmostEqual(result["server_cpu_seconds"], 17304)
        self.assertEqual(result["server_cpu_average_cores"], .2)
        for index, key, bad in [(0, "cpu_ticks_per_second", True),
                                (0, "cpu_telemetry", "unknown"),
                                (10, "runner_cpu_total_ticks", 0),
                                (10, "runner_cpu_busy_ticks", 999999999),
                                (10, "runner_cpu_busy_ticks", 0),
                                (10, "server_cpu_ticks", 0),
                                (10, "server_start_ticks", 456),
                                (-1, "server_cpu_ticks", False)]:
            with self.subTest(key=key, bad=bad):
                old = self.rows[index][key]
                self.rows[index][key] = bad
                with self.assertRaises(ValueError):
                    self.check()
                self.rows[index][key] = old
        self.rows[-1].update({key: self.rows[-2][key] for key in
                              ("runner_cpu_total_ticks", "runner_cpu_busy_ticks", "server_cpu_ticks")})
        self.assertTrue(self.check()["cpu_telemetry_recorded"])
        del self.rows[-1]["runner_cpu_total_ticks"]
        with self.assertRaises(ValueError):
            self.check()

    def test_cpu_sampler(self):
        import sys
        sys.path.insert(0, str(Path("scripts").resolve()))
        try:
            from endurance import cpu_counters, check_cpu_progress
        finally:
            sys.path.pop(0)
        proc = self.path.parent / "proc"
        proc.mkdir()
        (proc / "123").mkdir()
        # guest and guest_nice must not be counted a second time.
        (proc / "stat").write_text("cpu 100 20 30 200 10 3 4 5 60 7\n")
        tail = ["S"] + ["0"] * 19
        tail[11], tail[12], tail[19] = "11", "7", "42"
        (proc / "123" / "stat").write_text("123 (name (with) space)) " + " ".join(tail))
        self.assertEqual(cpu_counters(123, proc),
                         dict(runner_cpu_total_ticks=372, runner_cpu_busy_ticks=162,
                              server_cpu_ticks=18, server_start_ticks=42))
        before = cpu_counters(123, proc)
        after = dict(before, runner_cpu_total_ticks=472, runner_cpu_busy_ticks=200)
        check_cpu_progress(before, after)
        check_cpu_progress(after, after, final=True)
        for changed in [dict(after, server_start_ticks=43), dict(after, server_cpu_ticks=0),
                        dict(after, runner_cpu_busy_ticks=300), before]:
            with self.assertRaises(RuntimeError):
                check_cpu_progress(before, changed)
        (proc / "stat").write_text("cpu 1 2 3 4\n")
        with self.assertRaises(RuntimeError):
            cpu_counters(123, proc)

    def test_lab_resource_sampler(self):
        import sys
        sys.path.insert(0, str(Path("scripts").resolve()))
        try:
            from endurance import lab_resources
        finally:
            sys.path.pop(0)
        proc = self.path.parent / "proc"
        proc.mkdir()
        (proc / "123").mkdir()
        (proc / "123" / "status").write_text("VmRSS: 100 kB\n")
        (proc / "meminfo").write_text("MemTotal: 8192 kB\nMemAvailable: 4096 kB\n")

        def sql(query):
            self.assertEqual(query, "SELECT pid FROM pg_stat_activity WHERE pid<>pg_backend_pid()")
            return "123\n456"

        result = lab_resources(sql, self.path.parent, proc)
        self.assertEqual(result["postgres_backend_rss_kib_sum"], 100)
        self.assertEqual(result["postgres_backends_sampled"], 1)
        self.assertEqual(result["postgres_backends_observed"], 2)
        self.assertGreater(result["free_bytes"], 0)
        with self.assertRaises(RuntimeError):
            lab_resources(lambda _: "456", self.path.parent, proc)

    def test_visibility(self):
        self.assertIsNone(self.check()["probe_to_dashboard_p95_ms"])
        self.add_probes()
        result = self.check()
        self.assertEqual(result["probe_count"], 720)
        self.assertEqual(result["probe_search_p95_ms"], 684)
        self.assertEqual(result["probe_to_dashboard_p95_ms"], 685)
        self.assertEqual(result["probe_over_30s"], 1)
        original = self.rows[1]["probe"]
        for change in [dict(host=9998), dict(visible_ms=4), dict(search_ms=float("nan")),
                       dict(ingest_ms=True), dict(ingest_ms=3, visible_ms=4)]:
            self.rows[1]["probe"] = dict(original, **change)
            with self.assertRaises(ValueError):
                self.check()
        del self.rows[1]["probe"]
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
