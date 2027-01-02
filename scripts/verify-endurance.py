"""Validate continuous 24h logs; smoke verification is explicit and separate."""
import argparse
from datetime import datetime
import hashlib
import json
import re
import math
from pathlib import Path


def require(condition, field):
    if not condition:
        raise ValueError(f"invalid endurance evidence: {field}")


def unique_fields(pairs):
    fields = {}
    for name, value in pairs:
        require(name not in fields, f"duplicate field {name}")
        fields[name] = value
    return fields


def summarize_cpu(rows, seconds, lab):
    fields = ("runner_cpu_total_ticks", "runner_cpu_busy_ticks",
              "server_cpu_ticks", "server_start_ticks")
    first = rows[0]
    enabled = any("cpu_telemetry" in row or "cpu_ticks_per_second" in row
                  or any(field in row for field in fields) for row in rows)
    result = dict(cpu_telemetry_recorded=enabled, runner_cpu_busy_pct=None,
                  runner_cpu_max_interval_busy_pct=None, server_cpu_seconds=None,
                  server_cpu_average_cores=None)
    if not enabled:
        return result
    hz = first.get("cpu_ticks_per_second")
    require(lab and first.get("cpu_telemetry") == "proc-cpu-v1"
            and type(hz) is int and hz > 0, "CPU telemetry identity")
    previous, intervals, initial = None, [], None
    for i, row in enumerate(rows):
        values = [row.get(field) for field in fields]
        require(all(type(value) is int for value in values), f"CPU counter types {i}")
        total, busy, server, started = values
        require(total > 0 and 0 <= busy <= total and server >= 0 and started > 0,
                f"CPU counters {i}")
        if previous is None:
            initial = values
        else:
            dt, db, ds = (values[k] - previous[k] for k in range(3))
            # Final snapshot can be close enough to the last round to share a tick.
            require(started == initial[3] and (dt > 0 or i == len(rows)-1 and dt == 0)
                    and 0 <= db <= dt and ds >= 0, f"CPU counter continuity {i}")
            if dt:
                intervals.append(100 * db / dt)
        previous = values
    elapsed_ticks = total - initial[0]
    seconds_cpu = (server - initial[2]) / hz
    result.update(runner_cpu_busy_pct=round(100 * (busy-initial[1]) / elapsed_ticks, 3),
                  runner_cpu_max_interval_busy_pct=round(max(intervals), 3),
                  server_cpu_seconds=round(seconds_cpu, 3),
                  server_cpu_average_cores=round(seconds_cpu / seconds, 3))
    return result


def verify_final_inventory(rows, hosts, rounds):
    first, last = rows[0], rows[-1]
    enabled = any("final_inventory" in row or "audit_seconds" in row for row in rows)
    if not enabled:
        return dict(final_inventory_checked=False, retention_accounted=False,
                    final_inventory=None, audit_seconds=None)
    version = first.get("final_inventory")
    require(version in ("raw-series-v1", "retained-series-v2")
            and "audit_seconds" not in first
            and all("final_inventory" not in row and "audit_seconds" not in row for row in rows[1:-1]),
            "final inventory identity")
    inventory, audit_seconds = last.get("final_inventory"), last.get("audit_seconds")
    expected = dict(checks=hosts*3, hosts=hosts, active_checks=hosts*3, samples=hosts*3*rounds,
                    min_samples_per_check=rounds, max_samples_per_check=rounds)
    retention = version == "retained-series-v2"
    fields = set(expected) | ({"raw_samples", "rollup_observations"} if retention else set())
    require(isinstance(inventory, dict) and set(inventory) == fields
            and all(type(inventory[key]) is int and inventory[key] == value
                    for key, value in expected.items()), "final retained samples per series")
    if retention:
        counts = [inventory[key] for key in ("raw_samples", "rollup_observations")]
        require(all(type(value) is int and value >= 0 for value in counts)
                and sum(counts) == expected["samples"], "raw and archived observation split")
    require(type(audit_seconds) in (int, float) and math.isfinite(audit_seconds)
            and 0 <= audit_seconds <= 125, "final inventory audit duration")
    return dict(final_inventory_checked=True, retention_accounted=retention,
                final_inventory=inventory, audit_seconds=audit_seconds)


def verify(path, server=None, *, smoke=False):
    mode, hosts, interval, rounds = ("smoke", 100, 4, 3) if smoke else ("24h", 10000, 120, 720)
    require(not smoke or server is not None, "smoke requires server binary")
    rows = []
    for line_number, line in enumerate(path.read_text().splitlines(), 1):
        try:
            row = json.loads(line, object_pairs_hook=unique_fields)
        except ValueError as error:
            raise ValueError(f"line {line_number}: {error}") from error
        require(isinstance(row, dict), f"object on line {line_number}")
        rows.append(row)
    require(len(rows) == rounds + 2, f"expected start, {rounds} rounds and final result")
    first, last = rows[0], rows[-1]
    require(all(row.get("mode") == mode for row in rows), "mode")
    require(first["event"] == "start" and first["hosts"] == hosts
            and first["interval"] == interval and first["rounds"] == rounds, "start")
    run_id = first.get("run_id")
    if any("run_id" in row or "verified_samples" in row for row in rows):
        require(isinstance(run_id, str) and re.fullmatch("[0-9a-f]{32}", run_id)
                and all(row.get("run_id") == run_id for row in rows), "run identity")
        for i, row in enumerate(rows[1:], 1):
            samples = row.get("verified_samples")
            require(type(samples) is int and samples == min(i, rounds)*hosts*3, f"samples {i}")
    digest = first.get("server_sha256")
    if server is not None:
        require(run_id is not None, "missing run identity or sample evidence")
        require(hashlib.sha256(server.read_bytes()).hexdigest() == digest, "server binary")
    if digest is not None:
        require(isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest)
                and first.get("metrics_per_host") == 3 and first.get("batch") == 100, "workload")
    runtime_identity = "binary_identity" in first or any("running_server_sha256" in row for row in rows)
    if runtime_identity:
        require(first.get("binary_identity") == "proc-exe-v1" and run_id and digest,
                "runtime binary identity")
        require(first.get("running_server_sha256") == digest
                and last.get("running_server_sha256") == digest, "runtime binary digest")
    peak, minimum_free, peak_db = 0, None, 0
    origin = datetime.fromisoformat(first["utc"])
    require(origin.utcoffset() is not None, "timestamp")
    has_probes = "visibility_probe" in first or any("probe" in r for r in rows)
    if has_probes:
        require(first.get("visibility_probe") == "cpu-v1" and run_id and digest, "probe identity")
    telemetry = "telemetry" in first or any("p99_ms" in r or "server_rss_kib" in r for r in rows)
    if telemetry:
        require(first.get("telemetry") == "p99-rss-v1" and has_probes, "telemetry identity")
    observed_peak = "memory_telemetry" in first or any("server_kernel_hwm_kib" in r for r in rows)
    if observed_peak:
        require(first.get("memory_telemetry") == "observed-peak-v1" and telemetry and digest
                and "server_kernel_hwm_kib" not in first and "server_kernel_hwm_kib" not in last
                and all("memory_telemetry" not in r for r in rows[1:]), "observed peak identity")
    kernel_hwm = []
    lab_fields = ("postgres_backend_rss_kib_sum", "postgres_backends_sampled",
                  "postgres_backends_observed", "runner_ram_kib", "runner_available_kib")
    lab = "lab_telemetry" in first or "runner_logical_cpus" in first or any(
        any(field in row for field in lab_fields) for row in rows)
    if lab:
        require(first.get("lab_telemetry") == "postgres-rss-v1" and telemetry
                and type(first.get("runner_logical_cpus")) is int
                and first["runner_logical_cpus"] > 0, "lab resource identity")
    postgres_rss, available, missing, ram = [], [], [], []
    p99, rss = [], []
    p95, visible, search = [], [], []
    previous_elapsed = previous_wall = -1
    for i, row in enumerate(rows[1:-1], 1):
        require(row["event"] == "round" and type(row["number"]) is int and row["number"] == i, f"round {i}")
        require(type(row["accepted"]) is int and row["accepted"] == hosts * i, f"accepted {i}")
        elapsed = row["elapsed"]
        wall = (datetime.fromisoformat(row["utc"]) - origin).total_seconds()
        # Smoke sends one batch at the start of each round. The full run
        # sends 100 batches, with the last due 1.2 seconds before round end.
        earliest = (i-1)*interval if smoke else interval*i - 1.3
        latest = interval*i + min(15, interval)
        require(type(elapsed) in (int, float) and earliest <= elapsed <= latest
                and elapsed > previous_elapsed and wall > previous_wall and abs(wall - elapsed) < 5, f"timing {i}")
        previous_elapsed, previous_wall = elapsed, wall
        require(type(row["p95_ms"]) in (int, float) and type(row["max_ms"]) in (int, float)
                and type(row["database_bytes"]) is int and 0 <= row["p95_ms"] <= row["max_ms"] and math.isfinite(row["max_ms"])
                and row["database_bytes"] > 0, f"metrics {i}")
        if digest is not None:
            memory, free = row.get("server_peak_kib"), row.get("free_bytes")
            require(type(memory) is int and memory > 0 and memory >= peak and
                    type(free) is int and free >= 1024 ** 3, f"resources {i}")
            if observed_peak:
                raw, resident = row.get("server_kernel_hwm_kib"), row.get("server_rss_kib")
                require(type(raw) is int and raw > 0 and type(resident) is int and resident > 0
                        and memory == max(peak, raw, resident), f"observed peak {i}")
                kernel_hwm.append(raw)
            peak = memory
            minimum_free = free if minimum_free is None else min(minimum_free, free)
        if telemetry:
            tail, resident = row.get("p99_ms"), row.get("server_rss_kib")
            require(type(tail) in (int, float) and row["p95_ms"] <= tail <= row["max_ms"],
                    f"p99 {i}")
            require(type(resident) is int and 0 < resident <= peak, f"rss {i}")
            p99.append(tail)
            rss.append(resident)
        if lab:
            values = [row.get(field) for field in lab_fields]
            require(all(type(value) is int for value in values), f"lab resource types {i}")
            pg, sampled, observed, total, avail = values
            require(pg > 0 and 0 < sampled <= observed and total > 0
                    and 0 <= avail <= total, f"lab resource values {i}")
            postgres_rss.append(pg)
            available.append(avail)
            missing.append(observed - sampled)
            ram.append(total)
        peak_db = max(peak_db, row["database_bytes"])
        p95.append(row["p95_ms"])
        if has_probes:
            probe = row.get("probe")
            require(isinstance(probe, dict) and type(probe.get("host")) is int
                    and probe["host"] == hosts - i, f"probe host {i}")
            values = [probe.get(k) for k in ("ingest_ms", "search_ms", "visible_ms")]
            require(all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in values),
                    f"probe timings {i}")
            ingest, read, total = values
            require(ingest <= row["max_ms"] + .006 and abs(total - ingest - read) <= .002,
                    f"probe consistency {i}")
            visible.append(total)
            search.append(read)
    inventory = verify_final_inventory(rows, hosts, rounds)
    audit_seconds = inventory["audit_seconds"] or 0
    duration = (datetime.fromisoformat(last["utc"]) - origin).total_seconds()
    require(last["event"] == "passed" and last["hosts"] == hosts
            and last["rounds"] == rounds and type(last["accepted"]) is int
            and last["accepted"] == hosts * rounds
            and duration >= wall and last["seconds"] >= elapsed
            and interval*rounds <= last["seconds"] <= interval*rounds + min(15, interval) and abs(duration-last["seconds"]-audit_seconds) < 10,
            "completion")
    cpu = summarize_cpu(rows, last["seconds"], lab)
    if smoke:
        require(runtime_identity and telemetry and lab and cpu["cpu_telemetry_recorded"]
                and inventory["final_inventory_checked"] and inventory["retention_accounted"],
                "smoke requires current telemetry and runtime binary identity")
    rank95 = math.ceil(rounds * .95) - 1
    return dict(**cpu, **inventory, mode=mode, endurance_24h=not smoke, hosts=hosts, rounds=rounds,
                start=first["utc"], end=last["utc"], seconds=last["seconds"],
                run_id=run_id, verified_samples=last.get("verified_samples"),
                server_sha256=digest, binary_checked=server is not None,
                runtime_identity_recorded=runtime_identity,
                lab_telemetry_recorded=lab,
                runner_logical_cpus=first.get("runner_logical_cpus") if lab else None,
                runner_ram_min_kib=min(ram) if lab else None,
                runner_ram_max_kib=max(ram) if lab else None,
                runner_available_min_kib=min(available) if lab else None,
                postgres_backend_rss_max_sample_kib_sum=max(postgres_rss) if lab else None,
                postgres_partial_sample_rounds=sum(n > 0 for n in missing) if lab else None,
                server_peak_kib=peak or None, server_observed_peak_checked=observed_peak,
                server_kernel_hwm_decrease_rounds=sum(b < a for a, b in zip(kernel_hwm,kernel_hwm[1:]))
                    if observed_peak else None, minimum_free_bytes=minimum_free,
                peak_database_bytes=peak_db, reports=last["accepted"], round_p95_percentile95_ms=sorted(p95)[rank95],
                worst_round_p99_ms=max(p99) if p99 else None,
                round_p99_percentile95_ms=sorted(p99)[rank95] if p99 else None,
                server_rss_first_kib=rss[0] if rss else None,
                server_rss_last_kib=rss[-1] if rss else None,
                server_rss_max_sample_kib=max(rss) if rss else None,
                worst_round_p95_ms=max(p95), probe_count=len(visible),
                probe_to_dashboard_p95_ms=sorted(visible)[rank95] if visible else None,
                probe_search_p95_ms=sorted(search)[rank95] if search else None,
                probe_over_30s=sum(t > 30000 for t in visible) if visible else None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("server_binary", type=Path, nargs="?")
    parser.add_argument("--smoke", action="store_true",
                        help="verify current 100-host smoke only, never 24h evidence")
    args = parser.parse_args()
    print(json.dumps(verify(args.log, args.server_binary, smoke=args.smoke)))
